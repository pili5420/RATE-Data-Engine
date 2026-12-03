"""Permit-gated transport/private receipt store; no implicit live execution.

Existing four_source_csv owns parsing and projection. This module supplies
acquisition evidence, immutable storage and a durable *execution journal*, not
a scheduler. Real grants/keys must come from an external authorization authority.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from typing import Protocol

from src.four_source_csv import (
    SOURCES, MAX_BYTES, Capture, _collect, _private_root, require, timestamp,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def utc_now():
    return datetime.now(timezone.utc)


def verify_signed(envelope, key):
    require(isinstance(key, bytes) and len(key) >= 32, 'AUTHORITY_KEY_REQUIRED')
    require(isinstance(envelope, dict) and set(envelope) == {'payload','signature'}, 'SIGNED_ENVELOPE_REQUIRED')
    require(isinstance(envelope['payload'],dict), 'SIGNED_PAYLOAD_OBJECT_REQUIRED')
    require(isinstance(envelope['signature'], str), 'SIGNATURE_REQUIRED')
    expected = hmac.new(key, encoded(envelope['payload']), hashlib.sha256).hexdigest()
    require(hmac.compare_digest(expected, envelope['signature']), 'SIGNATURE_MISMATCH')
    return json.loads(encoded(envelope['payload']))


class Grant:
    """Externally signed authorization. No issuer, env enable flag or defaults."""
    def __init__(self, envelope=None, authority_key=None):
        self.envelope, self.key = envelope, authority_key

    def check(self, operation, target, now, *, raw_root=None, endpoint=None):
        p = verify_signed(self.envelope, self.key)
        require(p.get('mode') in ('LIVE_SINGLE_USE','OFFLINE_TEST'), 'PERMIT_MODE_INVALID')
        require(isinstance(p.get('permit_id'), str) and bool(p['permit_id']), 'PERMIT_ID_REQUIRED')
        require(p.get('target_date') == target, 'PERMIT_DATE_MISMATCH')
        require(timestamp(p['not_before']) <= now < timestamp(p['expires_at']), 'PERMIT_EXPIRED_OR_NOT_YET_VALID')
        require(operation in p.get('operations', []), 'OPERATION_NOT_AUTHORIZED')
        if operation == 'SOURCE_HTTP':
            require(set(p.get('source_ids', [])) == set(SOURCES), 'PERMIT_SOURCE_SCOPE')
            require(p.get('automatic_access_confirmed') is True and p.get('retention_confirmed') is True,
                    'EXTERNAL_ACCESS_AND_RETENTION_REQUIRED')
            require(bool(p.get('access_evidence_ref')) and bool(p.get('retention_evidence_ref')), 'EXTERNAL_EVIDENCE_REQUIRED')
            require(Path(p['private_root']).resolve() == Path(raw_root).resolve(), 'PERMIT_PRIVATE_ROOT_MISMATCH')
            require(set(p.get('retention_days', {})) == set(SOURCES), 'RETENTION_POLICY_REQUIRED')
            require(all(type(v) is int and 0 < v <= 90 for v in p['retention_days'].values()), 'RETENTION_BOUNDARY')
        if operation == 'WORK_HTTP':
            require(p.get('work_endpoint') == endpoint, 'WORK_ENDPOINT_NOT_AUTHORIZED')
        return p


def request_bytes(url, *, method='GET', body=None, headers=None, max_bytes=MAX_BYTES,
                  timeout=20, total_timeout=60, connection_factory=None,
                  clock=utc_now, monotonic=time.monotonic):
    """Low-level HTTPS primitive. Call only behind Grant checks below.

    No proxy or redirect handling. TLS default verification remains enabled.
    read1 + remaining socket timeout enforce bounded streaming and wall time.
    Injectable connection factory is admitted only in OFFLINE_TEST by callers.
    """
    parts = urlsplit(url)
    require(parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password
            and not parts.fragment and parts.port in (None,443), 'HTTPS_ENDPOINT_REQUIRED')
    require(0 < timeout <= 60 and 0 < total_timeout <= 120 and 0 < max_bytes <= MAX_BYTES, 'HTTP_LIMIT_INVALID')
    factory = connection_factory or http.client.HTTPSConnection
    conn = factory(parts.hostname, timeout=min(timeout,total_timeout))
    started = clock(); began = monotonic()
    timed_out=threading.Event(); active_socket=[None]
    def abort():
        timed_out.set()
        sock=active_socket[0] or conn.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        conn.close()
    # Real transport's total deadline also interrupts slow response headers or
    # slow trickle reads. Offline doubles use the deterministic monotonic clock.
    timer=None
    if connection_factory is None:
        timer=threading.Timer(total_timeout,abort)
        timer.daemon=True;timer.start()
    try:
        path = parts.path or '/'
        if parts.query:
            path += '?' + parts.query
        conn.request(method, path, body=body, headers=headers or {})
        active_socket[0]=conn.sock
        remaining=total_timeout-(monotonic()-began)
        require(remaining>0,'HTTP_TOTAL_TIMEOUT')
        if conn.sock is not None:
            conn.sock.settimeout(min(timeout,remaining))
        response = conn.getresponse()
        require(response.status == 200, 'HTTP_REDIRECT_FORBIDDEN' if 300 <= response.status < 400 else 'HTTP_STATUS_FAILED')
        require(response.getheader('Content-Encoding', 'identity').lower() == 'identity', 'HTTP_ENCODING_UNSUPPORTED')
        declared = response.getheader('Content-Length')
        if declared is not None:
            require(declared.isdecimal() and int(declared) <= max_bytes, 'HTTP_SIZE_LIMIT')
        chunks = []; count = 0
        while True:
            remaining = total_timeout - (monotonic() - began)
            require(remaining > 0, 'HTTP_TOTAL_TIMEOUT')
            if conn.sock is not None:
                conn.sock.settimeout(min(timeout,remaining))
            chunk = response.read1(min(65536,max_bytes-count+1))
            require(not timed_out.is_set() and monotonic() - began <= total_timeout, 'HTTP_TOTAL_TIMEOUT')
            if not chunk:
                break
            count += len(chunk)
            require(count <= max_bytes, 'HTTP_SIZE_LIMIT')
            chunks.append(chunk)
        raw = b''.join(chunks)
        require(bool(raw), 'HTTP_EMPTY_RESPONSE')
        if declared is not None:
            require(len(raw) == int(declared), 'HTTP_LENGTH_MISMATCH')
        finished = clock()
        require(finished >= started, 'CLOCK_MOVED_BACKWARDS')
        receipt = {'requested_url':url, 'final_url':url, 'status':response.status,
            'request_started_at':started.isoformat(), 'acquired_at':finished.isoformat(),
            'http_date_header':response.getheader('Date'), 'published_at':None,
            'content_type':response.getheader('Content-Type'),
            'declared_content_length':int(declared) if declared is not None else None,
            'bytes':len(raw), 'sha256':sha(raw), 'redirects_followed':False}
        return raw, receipt
    finally:
        if timer is not None:
            timer.cancel()
        conn.close()


class EvidenceStore(Protocol):
    """Provider-neutral contract; all create/claim/save operations are atomic.

    A durable provider is deliberately NOT selected. Tests supply an in-memory
    double. Real adapters must survive worker restarts, isolate test/live modes,
    preserve immutable receipt pins and provide linearizable single-use claims.
    claim returns (owner_token, record), or (None, prior_record) for ANY duplicate,
    including failed/crashed occurrences: duplicates never authorize more I/O.
    """
    test_only: bool
    def consume(self, permit: str, source: str, target: str) -> None: ...
    def insert_receipt(self, receipt: dict) -> None: ...
    def mark_receipt(self, receipt_id: str, state: str) -> None: ...
    def find_receipt(self, permit: str, source: str, target: str) -> str | None: ...
    def get_receipt(self, receipt_id: str) -> dict | None: ...
    def retention_records(self) -> list[dict]: ...
    def claim(self, occurrence_key: str, binding: dict, now: datetime) -> tuple: ...
    def save(self, occurrence_key: str, owner: str, field: str, value: dict, now: datetime) -> None: ...
    def finish(self, occurrence_key: str, owner: str, status: str, now: datetime) -> None: ...


class RuntimeStore:
    """Private no-overwrite raw archive bound to an external EvidenceStore.

    This is not a selected cloud metadata provider. Receipt pins are persisted
    separately through the interface before raw bytes become eligible for use.
    Only store-owned UUID paths can be purged; historical originals are untouched.
    """
    def __init__(self, *, raw_root, metadata_store: EvidenceStore):
        self.raw_root = _private_root(raw_root)
        self.metadata = metadata_store

    def consume(self, permit, source, target):
        self.metadata.consume(permit,source,target)

    def _path(self, receipt_id, suffix):
        require(len(receipt_id) == 32 and all(c in '0123456789abcdef' for c in receipt_id), 'RECEIPT_ID_INVALID')
        path = self.raw_root / (receipt_id + suffix)
        require(not path.is_symlink() and path.resolve().parent == self.raw_root, 'RAW_PATH_ESCAPE')
        return path

    def persist(self, source, target, raw, receipt, *, permit, retention_days, mode):
        require(source in SOURCES and receipt['requested_url'] == SOURCES[source].url
                and receipt['final_url'] == SOURCES[source].url, 'RECEIPT_SOURCE_MISMATCH')
        require(receipt['bytes'] == len(raw) <= MAX_BYTES and receipt['sha256'] == sha(raw), 'RECEIPT_BYTES_MISMATCH')
        require(type(retention_days) is int and 0 < retention_days <= 90, 'RETENTION_BOUNDARY')
        expires = timestamp(receipt['acquired_at']) + timedelta(days=retention_days)
        rid = uuid.uuid4().hex
        receipt = {**receipt, 'receipt_id':rid, 'dataset_id':source, 'target_date':target,
                   'permit_id':permit, 'mode':mode, 'expires_at':expires.isoformat()}
        part = self._path(rid,'.part'); destination = self._path(rid,'.csv')
        require(not part.exists() and not destination.exists(), 'RAW_FILE_EXISTS')
        # Commit intent first: even a crash mid-write leaves a retention record.
        self.metadata.insert_receipt(receipt)
        try:
            with os.fdopen(os.open(part,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),'wb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            os.link(part,destination)
            self.metadata.mark_receipt(rid,'READY')
        finally:
            if part.exists():
                part.unlink()
        return rid

    def find(self, permit, source, target):
        return self.metadata.find_receipt(permit,source,target)

    def load(self, receipt_id, *, source, target, now):
        row = self.metadata.get_receipt(receipt_id)
        require(row is not None and row['state']=='READY', 'RECEIPT_NOT_READY')
        r = row['receipt']
        require(r['dataset_id']==source
                and r['target_date']==target, 'RECEIPT_BINDING_MISMATCH')
        require(now < timestamp(r['expires_at']), 'RAW_RETENTION_EXPIRED')
        path = self._path(receipt_id,'.csv')
        require(path.stat().st_size <= MAX_BYTES, 'HTTP_SIZE_LIMIT')
        with path.open('rb') as stream:
            raw=stream.read(MAX_BYTES+1)
        require(len(raw)==r['bytes'] and sha(raw)==r['sha256'], 'STORED_RAW_TAMPERED')
        require(r['requested_url']==SOURCES[source].url and r['final_url']==SOURCES[source].url,
                'RECEIPT_SOURCE_MISMATCH')
        return Capture(raw,path.name,r['requested_url'],r['sha256'],r['acquired_at'],
                       'persisted HTTP receipt '+receipt_id), r

    def purge_expired(self, now):
        deleted=[]
        for row in self.metadata.retention_records():
            receipt=row['receipt']
            if now < timestamp(receipt['expires_at']):
                continue
            rid=receipt['receipt_id']
            for suffix in ('.csv','.part'):
                self._path(rid,suffix).unlink(missing_ok=True)
            self.metadata.mark_receipt(rid,'PURGED')
            deleted.append(rid)
        return deleted


class SourceHTTPTransport:
    def __init__(self, *, store, grant=None, clock=utc_now, connection_factory=None,
                 timeout=20, total_timeout=60):
        self.store,self.grant,self.clock=store,grant or Grant(),clock
        self.connection_factory=connection_factory
        self.timeout,self.total_timeout=timeout,total_timeout

    def fetch(self, source, target):
        require(source in SOURCES, 'SOURCE_NOT_ALLOWED')
        p=self.grant.check('SOURCE_HTTP',target,self.clock(),raw_root=self.store.raw_root)
        require((p['mode']=='OFFLINE_TEST') == (self.connection_factory is not None), 'TRANSPORT_MODE_MISMATCH')
        require((p['mode']=='OFFLINE_TEST') == self.store.metadata.test_only, 'EVIDENCE_STORE_MODE_MISMATCH')
        self.store.purge_expired(self.clock())
        existing=self.store.find(p['permit_id'],source,target)
        if existing:
            return self.store.load(existing,source=source,target=target,now=self.clock())
        # A timeout/ambiguous request consumes this source's single-use budget.
        self.store.consume(p['permit_id'],source,target)
        raw,receipt=request_bytes(SOURCES[source].url,timeout=self.timeout,total_timeout=self.total_timeout,
            connection_factory=self.connection_factory,clock=self.clock,
            headers={'Accept':'text/csv','Accept-Encoding':'identity','User-Agent':'RATE-Four-Source/1'})
        receipt_id=self.store.persist(source,target,raw,receipt,permit=p['permit_id'],
            retention_days=p['retention_days'][source],mode=p['mode'])
        return self.store.load(receipt_id,source=source,target=target,now=self.clock())


def acquire_handoff(transport, *, target_date, evaluated_at):
    """Reuse accepted parser/projection; isolate acquisition/validation per source."""
    receipts={}
    # Validation instant is taken after acquisition, not before the HTTP receipts.
    def load(source):
        capture,receipt=transport.fetch(source,target_date)
        receipts[source]=receipt
        return capture
    captures={}; failures={}
    for source in SOURCES:
        try:
            captures[source]=load(source)
        except Exception as exc:
            failures[source]=exc
    now=transport.clock().isoformat()
    def captured(source):
        if source in failures:
            raise failures[source]
        return captures[source]
    modes={r['mode'] for r in receipts.values()}
    require(len(modes)<=1, 'MIXED_TRANSPORT_MODES')
    kind='TEST_FIXTURE' if transport.connection_factory is not None else 'REAL_LOCAL'
    handoff=_collect(captured,target_date,now,kind)
    handoff['transport_mode']='OFFLINE_TEST' if kind=='TEST_FIXTURE' else 'REAL_HTTP'
    for row in handoff['sources']:
        receipt=receipts.get(row['dataset_id'])
        if receipt:
            row['http_receipt']=receipt
    handoff['acquisition_started_evaluation_at']=evaluated_at
    return handoff
