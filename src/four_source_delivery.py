"""Architecture-D worker boundary: external trigger -> durable execution -> Work.

No cron, timer, background loop, scheduler deployment or Production state path.
The existing Slot/StartEvidence/Calendar contract defines timing. Provider-neutral
signed events and a shared execution journal are bindings for an external reliable
trigger; SQLite is the local reference store, not a new distributed scheduler.
"""
from datetime import date, timezone
import json
from typing import Protocol

from src.four_source_csv import report_factory_input, require, timestamp
from src.four_source_runtime import Grant, acquire_handoff, encoded, request_bytes, sha, utc_now, verify_signed
from src.report_first_candidate import Calendar, Slot, StartEvidence, assess_start


BINDING_FIELDS=('schedule_job_id','nominal_schedule_time','trading_date','cadence','contract_version')


def occurrence_binding(event, *, expected_schedule_job_id):
    require(event.get('schedule_job_id')==expected_schedule_job_id and bool(expected_schedule_job_id), 'SCHEDULE_JOB_MISMATCH')
    require(event.get('cadence')=='19:30' and event.get('contract_version')=='1.0.0', 'OCCURRENCE_CONTRACT_MISMATCH')
    slot=Slot(date.fromisoformat(event['trading_date']),'19:30')
    require(event['trading_date']==slot.day.isoformat(), 'OCCURRENCE_DATE_FORMAT')
    nominal=timestamp(event['nominal_schedule_time']).astimezone(timezone.utc)
    require(nominal==slot.nominal, 'OCCURRENCE_NOMINAL_MISMATCH')
    binding={k:event[k] for k in BINDING_FIELDS}
    binding['nominal_schedule_time']=nominal.isoformat()
    return binding,sha(encoded(binding)),slot


class TriggerAuthenticator(Protocol):
    """Adapter must verify Google OIDC signature/issuer/expiry, not decode only.
    No provider token verifier or Cloud Resource is enabled by this module.
    """
    def verified_claims(self, headers: dict) -> dict: ...


class TriggerReceiver:
    """Private Admission Service input adapter; no dispatch or new scheduler.

    Authentication is supplied by the future private Cloud Run IAM/OIDC binding.
    Cloud Run Jobs invokes process_trigger with the admitted occurrence plus
    separately authenticated runtime-start evidence. No header alone is trusted.
    """
    def __init__(self, *, authenticator, audience, principal, schedule_job_id):
        self.authenticator,self.audience,self.principal=authenticator,audience,principal
        self.schedule_job_id=schedule_job_id

    def receive(self, body, headers, now):
        require(type(body) is bytes and len(body)<=65536, 'TRIGGER_BODY_LIMIT')
        require(self.authenticator is not None, 'TRIGGER_AUTHENTICATOR_REQUIRED')
        claims=self.authenticator.verified_claims(headers)
        require(claims.get('iss') in ('https://accounts.google.com','accounts.google.com')
                and claims.get('aud')==self.audience and claims.get('email')==self.principal
                and claims.get('email_verified') is True, 'TRIGGER_PRINCIPAL_MISMATCH')
        require(type(claims.get('exp')) in (int,float) and claims['exp']>now.timestamp(), 'TRIGGER_IDENTITY_EXPIRED')
        event=json.loads(body)
        binding,key,_=occurrence_binding(event,expected_schedule_job_id=self.schedule_job_id)
        require(headers.get('X-CloudScheduler-JobName')==binding['schedule_job_id'], 'TRIGGER_HEADER_BINDING_MISMATCH')
        require(timestamp(headers['X-CloudScheduler-ScheduleTime'])==timestamp(binding['nominal_schedule_time']), 'TRIGGER_HEADER_BINDING_MISMATCH')
        return {'occurrence_binding':binding,'occurrence_key':key,'trigger_received_at':now.isoformat(),
                'dispatch_authorized':False,'architecture':'D','durable_store_provider':None}


def verify_independent_delivery(proof, *, key, package, receiver_receipt, now):
    """Read-only verifier proof is separate from the receiver's own ACK."""
    value=verify_signed(proof,key)
    require(value.get('delivery_verified') is True and value.get('read_only') is True, 'INDEPENDENT_DELIVERY_NOT_VERIFIED')
    require(value.get('occurrence_key')==package['idempotency_key']
            and value.get('package_sha256')==sha(encoded(package))
            and value.get('report_sha256')==receiver_receipt['report_sha256']
            and value.get('delivery_id')==receiver_receipt['delivery_id'], 'INDEPENDENT_PROOF_BINDING_MISMATCH')
    require(value.get('mode')==receiver_receipt['mode'], 'INDEPENDENT_PROOF_MODE_MISMATCH')
    require(value.get('verifier_id') and value['verifier_id']!=receiver_receipt['receiver_id']
            and value.get('evidence_ref'), 'INDEPENDENT_VERIFIER_REQUIRED')
    require(timestamp(value['delivered_at'])==timestamp(receiver_receipt['delivered_at']), 'INDEPENDENT_DELIVERY_TIME_MISMATCH')
    require(timestamp(value['delivered_at'])<=timestamp(value['delivery_observed_at'])
            <=timestamp(value['verified_at'])<=now, 'INDEPENDENT_PROOF_TIME_INVALID')
    deadline=Slot(date.fromisoformat(package['target_date']),'19:30').deadline
    return {**value,'status':'TEST_PROOF_ONLY' if value['mode']=='OFFLINE_TEST' else 'VERIFIED',
            'on_time':timestamp(value['delivered_at'])<=deadline}


class WorkHTTPClient:
    """Three-stage authenticated receiver contract; raw CSV never crosses it.

    Receiver must persist stage-specific idempotency keys and replay the original
    signed receipt after ambiguous failures. A 200 response alone is not delivery.
    No real endpoint/credential is embedded. Default authorization denies HTTP.
    """
    def __init__(self, *, endpoint, receiver_id, receipt_key, grant=None,
                 bearer_token=None, connection_factory=None, clock=utc_now):
        self.endpoint,self.receiver_id,self.receipt_key=endpoint,receiver_id,receipt_key
        self.grant,self.token=grant or Grant(),bearer_token
        self.connection_factory,self.clock=connection_factory,clock

    def exchange(self, stage, package, *, generated=None):
        require(stage in ('accepted','generated','delivered'), 'WORK_STAGE_INVALID')
        # Outbound defense in depth: this interface accepts derivative packages,
        # not arbitrary attachments, raw captures or caller-added CSV payloads.
        allowed={'target_date','cadence','slot_key','idempotency_key','occurrence_binding','prepared_at',
                 'data_kind','source_head','scheduler_status','trigger_received_at','runtime_started_at',
                 'worker_started_at','handoff','report_factory_input','PRODUCTION_STATE_MUTATION',
                 'PRODUCTION_CREDIT','CER081_CREDIT'}
        require(set(package)<=allowed and package['handoff']['RAW_CSV_UPLOAD'] is False,
                'DERIVATIVE_PACKAGE_ONLY')
        def inspect(value):
            if isinstance(value,dict):
                require(not any(str(k).lower() in ('body','raw','raw_bytes','raw_csv','csv','attachments','raw_response') for k in value),
                        'RAW_PAYLOAD_FORBIDDEN')
                for item in value.values():inspect(item)
            elif isinstance(value,list):
                for item in value:inspect(item)
        inspect(package)
        require(len(encoded(package))<=2_000_000,'HANDOFF_SIZE_LIMIT')
        p=self.grant.check('WORK_HTTP',package['target_date'],self.clock(),endpoint=self.endpoint)
        require((p['mode']=='OFFLINE_TEST') == (self.connection_factory is not None), 'TRANSPORT_MODE_MISMATCH')
        require((p['mode']=='OFFLINE_TEST') == (package['data_kind']=='TEST_FIXTURE'), 'WORK_DATA_KIND_MISMATCH')
        require(isinstance(self.token,str) and self.token and '\n' not in self.token and '\r' not in self.token,
                'WORK_CREDENTIAL_REQUIRED')
        request={'stage':stage,'idempotency_key':package['idempotency_key'],
                 'package_sha256':sha(encoded(package)), 'package':package}
        if stage=='delivered':
            require(generated is not None, 'GENERATION_RECEIPT_REQUIRED')
            request['report_sha256']=generated['report_sha256']
        raw,_=request_bytes(self.endpoint,method='POST',body=encoded(request),max_bytes=1_000_000,
            headers={'Content-Type':'application/json','Accept':'application/json','Accept-Encoding':'identity',
                     'Authorization':'Bearer '+self.token,
                     'Idempotency-Key':package['idempotency_key']+'/'+stage},
            connection_factory=self.connection_factory,clock=self.clock)
        envelope=json.loads(raw)
        receipt=verify_signed(envelope,self.receipt_key)
        require(receipt.get('outcome')=='SUCCESS','WORK_RECEIPT_NOT_SUCCESSFUL')
        require(receipt.get('receiver_id')==self.receiver_id and receipt.get('stage')==stage,
                'WORK_RECEIPT_IDENTITY_MISMATCH')
        require(receipt.get('idempotency_key')==package['idempotency_key']
                and receipt.get('package_sha256')==sha(encoded(package)), 'WORK_RECEIPT_BINDING_MISMATCH')
        require(receipt.get('mode')==p['mode'], 'WORK_RECEIPT_MODE_MISMATCH')
        observed=timestamp(receipt[stage+'_at'])
        require(timestamp(package['prepared_at']) <= observed <= self.clock(), 'WORK_RECEIPT_TIME_INVALID')
        if stage in ('generated','delivered'):
            digest=receipt.get('report_sha256')
            require(isinstance(digest,str) and len(digest)==64 and all(c in '0123456789abcdef' for c in digest),
                    'REPORT_HASH_REQUIRED')
        if stage=='generated':
            require(receipt.get('chapter_ids')==[s['id'] for s in package['report_factory_input']['sections']],
                    'REPORT_CHAPTERS_MISMATCH')
        if stage=='delivered':
            require(receipt.get('report_sha256')==generated['report_sha256'], 'DELIVERY_REPORT_MISMATCH')
            require(timestamp(generated['generated_at']) <= observed, 'DELIVERY_BEFORE_GENERATION')
            require(isinstance(receipt.get('delivery_id'),str) and receipt['delivery_id'], 'DELIVERY_ID_REQUIRED')
        # Preserve the original signed envelope for later read-only verification.
        return {**receipt,'signed_receipt':envelope}


def process_trigger(event, *, event_key, expected_head, expected_schedule_job_id, calendar: Calendar, store,
                    source_transport, work_client, clock=utc_now):
    """One externally triggered worker attempt. Caller controls any future retry.

    Atomic claim of the Architecture-D five-field key precedes any I/O. Every
    duplicate, including a crashed/ambiguous attempt, returns existing evidence
    without acquisition, generation or publication. Reconciliation is read-only;
    an operational retry would require a separately authorized recovery contract.
    """
    trigger=verify_signed(event,event_key)
    require(trigger.get('head_sha')==expected_head and len(expected_head)==40, 'TRIGGER_HEAD_MISMATCH')
    binding,occurrence_key,slot=occurrence_binding(trigger,expected_schedule_job_id=expected_schedule_job_id)
    day=slot.day;now=clock()
    received=timestamp(trigger['trigger_received_at']);runtime=timestamp(trigger['runtime_started_at'])
    require(slot.nominal<=received<=runtime<=now, 'TRIGGER_RUNTIME_TIME_ORDER')
    start=StartEvidence(occurrence_key,slot.key,slot.nominal,trigger['run_id'],runtime,now)
    timing=assess_start(slot,start,now)
    require(timing in ('ON_TIME','SCHEDULER_START_LATE'), 'TRIGGER_TIMING_INVALID')
    require(trigger.get('mode') in ('OFFLINE_TEST','LIVE_SINGLE_USE'), 'TRIGGER_MODE_INVALID')
    require((trigger['mode']=='OFFLINE_TEST') == (source_transport.connection_factory is not None), 'TRIGGER_MODE_MISMATCH')
    if not calendar.trading(day):
        return {'status':'SKIP_NON_TRADING_DAY','PRODUCTION_CREDIT':0,'CER081_CREDIT':0}
    require((trigger['mode']=='OFFLINE_TEST')==store.test_only, 'EVIDENCE_STORE_MODE_MISMATCH')
    owner,record=store.claim(occurrence_key,binding,now)
    if owner is None:
        return {'status':'DUPLICATE_OCCURRENCE','prior_status':record['status'],
                'receipt':record.get('delivered'), 'independent_delivery_proof':'UNKNOWN',
                'PRODUCTION_CREDIT':0,'CER081_CREDIT':0}
    try:
        handoff=acquire_handoff(source_transport,target_date=day.isoformat(),evaluated_at=now.isoformat())
        package={'target_date':day.isoformat(),'cadence':'19:30','slot_key':slot.key,
                     'idempotency_key':occurrence_key,'occurrence_binding':binding,
                     'prepared_at':clock().isoformat(),'data_kind':handoff['data_kind'],
                     'source_head':expected_head,'scheduler_status':timing,
                     'trigger_received_at':trigger['trigger_received_at'],
                     'runtime_started_at':trigger['runtime_started_at'],
                     'worker_started_at':now.isoformat(), 'handoff':handoff,
                     'report_factory_input':report_factory_input(handoff),
                     'PRODUCTION_STATE_MUTATION':False,'PRODUCTION_CREDIT':0,'CER081_CREDIT':0}
        store.save(occurrence_key,owner,'payload',package,clock())
        receipts={}
        for stage in ('accepted','generated','delivered'):
            receipt=work_client.exchange(
                stage,package,generated=receipts.get('generated'))
            if stage=='generated':
                require(timestamp(receipts['accepted']['accepted_at']) <= timestamp(receipt['generated_at']),
                        'GENERATION_BEFORE_ACCEPTANCE')
            store.save(occurrence_key,owner,stage,receipt,clock())
            receipts[stage]=receipt
        delivered=timestamp(receipts['delivered']['delivered_at'])
        store.finish(occurrence_key,owner,'RECEIVER_ACKNOWLEDGED',clock())
        return {'status':'RECEIVER_ACK_TEST_ONLY' if trigger['mode']=='OFFLINE_TEST' else 'RECEIVER_ACKNOWLEDGED',
                'receiver_reported_on_time':delivered <= slot.deadline, 'deadline':slot.deadline.isoformat(),
                'independent_delivery_proof':'UNKNOWN',
                'scheduler_status':timing,'receipt':receipts['delivered'],
                'PRODUCTION_CREDIT':0,'CER081_CREDIT':0,'NO_AUTO_NEXT':True}
    except Exception:
        store.finish(occurrence_key,owner,'FAILED_OR_OUTCOME_UNKNOWN',clock())
        raise
