"""Four-source report-only CSV boundary. No HTTP, scheduler or Production writers.

Real local input and generated test fixtures carry distinct provenance. Byte pins
bind local captures, not exchange authenticity. Never infer publication time.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from src.report_first_bridge import section_registry

AUTHORIZATION = 'AUTHORIZE_RATE_V11_FOUR_SOURCE_AUTOMATION_OFFLINE_INTEGRATION'
MAX_BYTES = 20_000_000
MAX_RETENTION_DAYS = 90
DEFAULT_PRIVATE_ROOT = r'D:\RATE-P0-V2\T1-Evidence'


@dataclass(frozen=True)
class SourceSpec:
    url: str
    fields: tuple[str, ...]
    sample: str | None = None


SOURCES = MappingProxyType({
    '11549': SourceSpec('https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data',
        tuple('日期 證券代號 證券名稱 成交股數 成交金額 開盤價 最高價 最低價 收盤價 漲跌價差 成交筆數'.split()), '2330'),
    '11370': SourceSpec('https://www.tpex.org.tw/web/stock/aftertrading/DAILY_CLOSE_quotes/stk_quote_result.php?l=zh-tw&o=data',
        tuple('資料日期 代號 名稱 收盤 漲跌 開盤 最高 最低 均價 成交股數 成交金額 成交筆數 最後買價 最後賣價 發行股數 次日參考價 次日漲停價 次日跌停價'.split()), '6488'),
    '11672': SourceSpec('https://www.twse.com.tw/exchangeReport/FMTQIK?response=open_data',
        tuple('日期 成交股數 成交金額 成交筆數 發行量加權股價指數 漲跌點數'.split())),
    '11369': SourceSpec('https://www.tpex.org.tw/web/stock/aftertrading/market_highlight/highlight_result.php?l=zh-tw&o=data',
        tuple('資料日期 上櫃家數 總資本額 總市值 本日總成交值 本日總成交股數 收市指數 指數漲跌 上漲家數 漲停家數 下跌家數 跌停家數 平盤家數 未成交含暫停交易家數'.split())),
})


class ValidationError(ValueError):
    """Stable, non-private reason code safe for a derivative handoff."""


def require(condition, code):
    if not condition:
        raise ValidationError(code)


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo is not None, 'TIMESTAMP_TIMEZONE_REQUIRED')
    return result


def canonical_url(value):
    parts = urlsplit(value)
    require(not parts.fragment and not parts.username and not parts.password, 'SOURCE_URL_INVALID')
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != 'utm_source']
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(sorted(query)), ''))


@dataclass(frozen=True)
class Capture:
    body: bytes
    filename: str
    source_url: str
    expected_sha256: str
    acquired_at: str | None = None
    source_url_evidence: str = 'caller_supplied_unverified'


def decimal(value):
    value = value.strip()
    if value in ('', '---', '--', '除息', '除權', '除權息'):
        return None
    require(bool(re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', value)), 'INVALID_NUMERIC_TOKEN')
    try:
        result = Decimal(value.replace(',', ''))
    except InvalidOperation as exc:
        raise ValidationError('INVALID_NUMBER') from exc
    require(result.is_finite() and abs(result) < Decimal('1e18'), 'INVALID_NUMBER')
    return result


def numeric_value(value):
    return None if value is None else int(value) if value == int(value) else float(value)


def roc_date(value):
    require(bool(re.fullmatch(r'\d{7}', value)), 'INVALID_SOURCE_DATE')
    try:
        return date(int(value[:3]) + 1911, int(value[3:5]), int(value[5:7])).isoformat()
    except ValueError as exc:
        raise ValidationError('INVALID_SOURCE_DATE') from exc


def validate_capture(source_id, capture, target, evaluated_at, *, data_kind):
    """No I/O. Return only evidence and bounded projections, never raw rows."""
    require(source_id in SOURCES, 'SOURCE_NOT_ALLOWED')
    require(data_kind in ('REAL_LOCAL', 'TEST_FIXTURE'), 'DATA_KIND_REQUIRED')
    date.fromisoformat(target)
    now = timestamp(evaluated_at)
    spec = SOURCES[source_id]
    require(type(capture.body) is bytes and 0 < len(capture.body) <= MAX_BYTES, 'INVALID_BYTE_SIZE')
    sha = hashlib.sha256(capture.body).hexdigest()
    require(sha == capture.expected_sha256, 'SHA256_MISMATCH')
    require(canonical_url(capture.source_url) == canonical_url(spec.url), 'SOURCE_IDENTITY_MISMATCH')
    require(capture.filename and '/' not in capture.filename and '\\' not in capture.filename,
            'INVALID_FILENAME')
    if capture.acquired_at is not None:
        require(timestamp(capture.acquired_at) <= now, 'ACQUISITION_IN_FUTURE')
    try:
        rows = list(csv.reader(io.StringIO(capture.body.decode('utf-8-sig')), strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise ValidationError('CSV_ENCODING_OR_SYNTAX') from exc
    require(len(rows) > 1 and tuple(rows[0]) == spec.fields, 'SCHEMA_MISMATCH_OR_EMPTY')
    require(all(len(r) == len(spec.fields) for r in rows[1:]), 'ROW_WIDTH_MISMATCH')
    fields = list(spec.fields)
    records = [dict(zip(fields, row)) for row in rows[1:]]
    dates = Counter(roc_date(r[fields[0]]) for r in records)
    require(max(dates) <= target, 'FUTURE_SOURCE_DATE')
    keys = [(r[fields[0]], r[fields[1]]) if spec.sample else (r[fields[0]],) for r in records]
    require(len(keys) == len(set(keys)), 'DUPLICATE_KEY')
    if spec.sample:
        require(all(re.fullmatch(r'[A-Za-z0-9]+', r[fields[1]]) and r[fields[2]].strip() for r in records), 'INVALID_SECURITY_ID')
    numeric_fields = fields[3:] if spec.sample else fields[1:]
    missing = Counter()
    parsed = []
    complete_ohlc = 0
    for record_no, row in enumerate(records, 2):
        values = {f: decimal(row[f]) for f in numeric_fields}
        for field, value in values.items():
            require(row[field].strip() not in ('除息','除權','除權息') or field in ('漲跌','漲跌價差'), 'SPECIAL_VALUE_IN_WRONG_FIELD')
            if value is None:
                missing[field] += 1
            elif field not in ('漲跌', '漲跌價差', '漲跌點數', '指數漲跌'):
                require(value >= 0, 'NEGATIVE_UNSIGNED_VALUE')
            if value is not None and (field.endswith('家數') or field in ('成交股數', '成交筆數', '發行股數')):
                require(value == int(value), 'NON_INTEGER_COUNT')
        if spec.sample:
            names = ('開盤價','最高價','最低價','收盤價') if source_id == '11549' else ('開盤','最高','最低','收盤')
            o, h, l, c = [values[f] for f in names]
            if all(x is not None for x in (o, h, l, c)):
                require(0 < l <= min(o, c) <= max(o, c) <= h, 'OHLC_INVALID')
                complete_ohlc += 1
        else:
            require(all(v is not None for v in values.values()), 'INDEX_OR_SUMMARY_VALUE_MISSING')
            require(values['發行量加權股價指數' if source_id == '11672' else '收市指數'] > 0, 'INDEX_INVALID')
        parsed.append((record_no, row, values))
    checks = {}
    if source_id == '11672':
        ordered = sorted(parsed, key=lambda item: item[1][fields[0]])
        for prev, curr in zip(ordered, ordered[1:]):
            require(curr[2]['發行量加權股價指數'] - prev[2]['發行量加權股價指數'] == curr[2]['漲跌點數'], 'INDEX_CHANGE_MISMATCH')
        checks['adjacent_index_change'] = 'PASS' if len(ordered) > 1 else 'UNVERIFIABLE_NO_PREVIOUS_ROW'
    if source_id == '11369':
        for _, _, v in parsed:
            require(sum(v[f] for f in ('上漲家數','下跌家數','平盤家數','未成交含暫停交易家數')) == v['上櫃家數'], 'BREADTH_MISMATCH')
            require(v['漲停家數'] <= v['上漲家數'] and v['跌停家數'] <= v['下跌家數'], 'BREADTH_SUBSET_INVALID')
        checks['breadth'] = 'PASS'
    observations = []
    unit_excluded = ('總資本額','總市值','本日總成交值','本日總成交股數') if source_id == '11369' else ()
    for number, row, values in parsed:
        if roc_date(row[fields[0]]) != target or (spec.sample and row[fields[1]] != spec.sample):
            continue
        close_field = '收盤價' if source_id == '11549' else '收盤'
        if spec.sample and values[close_field] is None:
            continue
        observation = {'date': target, 'csv_record': number,
                       'values': {k:numeric_value(v) for k,v in values.items() if k not in unit_excluded}}
        if spec.sample:
            observation.update(code=row[fields[1]], name=row[fields[2]])
        observations.append(observation)
    return {'dataset_id': source_id, 'filename': capture.filename, 'bytes': len(capture.body),
            'sha256': sha, 'source_url': capture.source_url, 'source_url_evidence': capture.source_url_evidence,
            'acquired_at': capture.acquired_at, 'published_at': None, 'official_authority': 'UNVERIFIED',
            'encoding': 'UTF-8', 'bom': capture.body.startswith(b'\xef\xbb\xbf'),
            'fields': fields, 'field_count': len(fields), 'data_rows': len(records),
            'date_counts': dict(dates), 'raw_date_counts': dict(Counter(r[fields[0]] for r in records)),
            'status': 'VALID_CURRENT_WITH_LIMITATIONS' if target in dates else 'STALE_FOR_TARGET',
            'data_kind': data_kind, 'duplicate_key_extra_rows': 0, 'malformed_width_rows': 0,
            'missing_numeric_counts': dict(missing), 'complete_ohlc_rows': complete_ohlc,
            'checks': checks, 'unit_unverified_fields_excluded': list(unit_excluded),
            'current_observations': observations,
            'limitations': ['Local hash and URL evidence do not certify official authenticity.',
                'No publication time inferred; acquisition time may be unknown.',
                'No complete eligible universe or ranking authority.',
                'Missing/special values are null, never zero-filled.',
                'TPEx summary monetary/volume scales are unverified and excluded.']}


def _collect(loader, target, evaluated_at, data_kind):
    date.fromisoformat(target)
    timestamp(evaluated_at)
    sources = []
    categories = {'valid_current': [], 'stale': [], 'missing': [], 'unverifiable_sources': []}
    for source_id in SOURCES:
        capture = None
        try:
            capture = loader(source_id)
            row = validate_capture(source_id, capture, target, evaluated_at, data_kind=data_kind)
            category = 'valid_current' if row['status'] == 'VALID_CURRENT_WITH_LIMITATIONS' else 'stale'
        except FileNotFoundError:
            row = {'dataset_id':source_id, 'status':'MISSING', 'reason':'INPUT_NOT_AVAILABLE'}
            category = 'missing'
        except Exception as exc:
            row = {'dataset_id':source_id, 'status':'UNVERIFIABLE',
                   'reason':str(exc) if isinstance(exc, ValidationError) else 'INPUT_READ_OR_VALIDATION_FAILED'}
            category = 'unverifiable_sources'
        if isinstance(capture, Capture) and type(capture.body) is bytes:
            row.setdefault('bytes', len(capture.body))
            row.setdefault('sha256', hashlib.sha256(capture.body).hexdigest())
        categories[category].append(source_id)
        sources.append(row)
    observations = [{'dataset_id':s['dataset_id'], 'source_sha256':s['sha256'], **o}
                    for s in sources for o in s.get('current_observations', [])]
    return {'schema_version':'RATE_FOUR_SOURCE_WORK_HANDOFF_V1', 'authorization':AUTHORIZATION,
            'target_date':target, 'target_cadence':'19:30 Asia/Taipei', 'validated_at':evaluated_at,
            'data_kind':data_kind, 'synthetic':False if data_kind == 'REAL_LOCAL' else True,
            'status':'CURRENT_LOCAL_VALIDATION_PASS_WITH_LIMITATIONS' if len(categories['valid_current']) == 4
                     else 'PARTIAL' if categories['valid_current'] else 'DATA_UNAVAILABLE',
            'classification':categories, 'sources':sources, 'current_observations':observations,
            'RAW_CSV_UPLOAD':False, 'PRODUCTION_STATE_MUTATION':False,
            'PRODUCTION_CREDIT':0, 'CER081_CREDIT':0, 'NO_AUTO_NEXT':True,
            'formal_publication_authorized':False, 'work_delivery_performed':False}


def _private_root(root):
    root = Path(root).resolve(strict=True)
    require(root.is_dir(), 'PRIVATE_ROOT_REQUIRED')
    require(not any((p / '.git').exists() for p in (root, *root.parents)), 'PRIVATE_ROOT_IN_REPOSITORY')
    return root


def collect_local(*, source_root, files, target_date, evaluated_at):
    """Explicit source-id -> filename map; no filename-date trust or network.

    Root must be outside any repository. Read originals only, never copy them.
    The caller is responsible for the existing retention authorization.
    """
    root = _private_root(source_root)
    require(set(files) <= set(SOURCES), 'SOURCE_NOT_ALLOWED')
    def load(source_id):
        if source_id not in files:
            raise FileNotFoundError()
        name = files[source_id]
        require(isinstance(name, str) and '/' not in name and '\\' not in name and ':' not in name,
                'PATH_OUTSIDE_PRIVATE_ROOT')
        path = root / name
        require(not path.is_symlink() and path.resolve().parent == root, 'PATH_OUTSIDE_PRIVATE_ROOT')
        before = path.stat()
        require(before.st_size <= MAX_BYTES, 'INVALID_BYTE_SIZE')
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        sidecar = Path(str(path) + ':Zone.Identifier')
        require(sidecar.exists(), 'SOURCE_URL_EVIDENCE_MISSING')
        match = re.search(r'^HostUrl=(.+)$', sidecar.read_text(encoding='utf-8'), re.MULTILINE)
        require(match is not None, 'SOURCE_URL_EVIDENCE_MISSING')
        after = path.stat()
        require(before.st_mtime_ns == after.st_mtime_ns and before.st_size == after.st_size,
                'SOURCE_CHANGED_DURING_READ')
        return Capture(raw, name, match.group(1).strip(), hashlib.sha256(raw).hexdigest(),
                       source_url_evidence='local Zone.Identifier HostUrl')
    return _collect(load, target_date, evaluated_at, 'REAL_LOCAL')


class MockTransport:
    """In-memory acquisition contract only. No injectable HTTP callable."""
    def __init__(self, responses):
        require(set(responses) <= set(SOURCES), 'SOURCE_NOT_ALLOWED')
        self.responses = dict(responses)
        self.calls = []

    def fetch(self, source_id):
        self.calls.append({'dataset_id':source_id, 'url':SOURCES[source_id].url,
                           'max_bytes':MAX_BYTES, 'redirects_allowed':False})
        if source_id not in self.responses:
            raise FileNotFoundError()
        response = self.responses[source_id]
        if isinstance(response, Exception):
            raise response
        return response


def collect_mock(*, transport, target_date, evaluated_at):
    require(type(transport) is MockTransport, 'MOCK_TRANSPORT_ONLY')
    return _collect(transport.fetch, target_date, evaluated_at, 'TEST_FIXTURE')


def acquisition_plan(target_date, *, retention_days=90):
    date.fromisoformat(target_date)
    require(type(retention_days) is int and 0 < retention_days <= MAX_RETENTION_DAYS, 'RETENTION_BOUNDARY')
    return {'target_date':target_date, 'requests':[{'dataset_id':k, 'url':v.url} for k,v in SOURCES.items()],
            'private_root':DEFAULT_PRIVATE_ROOT, 'max_bytes_per_source':MAX_BYTES,
            'max_retention_days':retention_days, 'shorter_source_terms_take_precedence':True,
            'overwrite_allowed':False, 'raw_repository_storage_allowed':False,
            'http_enabled':False, 'raw_persistence_enabled':False,
            'runtime_required':['authorized HTTP transport', 'private no-overwrite storage and retention enforcement']}


def report_factory_input(handoff):
    """Existing ten-chapter registry, report-only observations, no report render."""
    sections = [{'id':s.section_id, 'title':s.title, 'status':'UNAVAILABLE'}
                for s in section_registry('19:30')]
    if handoff['current_observations']:
        sections[0].update(status='LOCAL_OBSERVATION_ONLY' if handoff['data_kind']=='REAL_LOCAL'
                           else 'TEST_FIXTURE_ONLY', observations=handoff['current_observations'])
    return {'report_contract':'1.0.0', 'sections':sections,
            'section_registry_status':'CANDIDATE_CONTRACT_GROUPING_NOT_GOLDEN_TEMPLATE',
            'section_completeness':{'expected':10, 'rendered':0, 'prepared':len(sections)},
            'report_status':'DEGRADED' if handoff['current_observations'] else 'DATA_UNAVAILABLE',
            'report_delivery_time':None, 'state_write_authorized':False,
            'formal_publication_authorized':False}


def write_local_handoff(*, source_root, files, target_date, evaluated_at, outbox):
    """Automatic local consumer interface; no remote send or receipt assertion.

    Rebuild from originals instead of accepting caller-crafted PASS dictionaries.
    Exclusive create prevents silently replacing an already accepted report.
    """
    destination = _private_root(outbox)
    require(destination != Path(source_root).resolve(), 'OUTBOX_EQUALS_RAW_ROOT')
    handoff = collect_local(source_root=source_root, files=files, target_date=target_date,
                            evaluated_at=evaluated_at)
    handoff['report_factory_input'] = report_factory_input(handoff)
    encoded = json.dumps(handoff, ensure_ascii=False, indent=2, allow_nan=False)
    path = destination / ('work_handoff_' + target_date.replace('-', '') + '.json')
    # Publish a complete file without replacing a prior result. A hard link is
    # same-filesystem and fails if the destination already exists.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=destination,
                                         prefix='.handoff-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink()
    return path
