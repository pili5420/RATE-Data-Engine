"""Controlled offline transport/store/worker tests; generated CSV fixtures only."""
import copy
from datetime import datetime, timedelta, date
import hashlib
import hmac
import io
import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from src.four_source_csv import SOURCES
from src.four_source_runtime import Grant, RuntimeStore, SourceHTTPTransport, acquire_handoff, encoded, sha, request_bytes
from src.four_source_delivery import (WorkHTTPClient, process_trigger, occurrence_binding,
    TriggerReceiver, verify_independent_delivery)
from tests.four_source_runtime_doubles import MemoryEvidenceStore
from src.report_first_candidate import Calendar
from tests.test_four_source_csv import capture, DAY

NOW=datetime.fromisoformat('2026-12-04T11:31:00+00:00')
KEY=b'generated offline authority key!!'*2
WORK_KEY=b'generated offline receiver key!!'*2
HEAD='9e191a271459734ba79ca83e08827e19d64c8b07'
WORK_URL='https://work.example.invalid/receive'
SCHEDULE_JOB='projects/test/locations/test/jobs/rate-1930'


def signed(payload,key=KEY):
    return {'payload':payload,'signature':hmac.new(key,encoded(payload),hashlib.sha256).hexdigest()}


class Response:
    def __init__(self, body, status=200, headers=None):
        self.body=io.BytesIO(body);self.status=status
        self.headers={'Content-Length':str(len(body)),'Content-Type':'text/csv',**(headers or {})}
    def getheader(self,name,default=None):return self.headers.get(name,default)
    def read1(self,size):return self.body.read(size)


class Factory:
    def __init__(self, handler):self.handler=handler;self.calls=[];self.closed=0
    def __call__(self,host,timeout):
        outer=self
        class Connection:
            sock=None
            def request(self,method,path,body=None,headers=None):
                outer.calls.append((host,method,path))
                self.response=outer.handler(host,method,path,body,headers)
            def getresponse(self):return self.response
            def close(self):outer.closed+=1
        return Connection()


class Receiver:
    """Fixture Work service with atomic idempotency semantics, not real Work."""
    def __init__(self):
        self.seen={};self.created={};self.fail_after=None;self.corrupt=None
    def handle(self,host,method,path,body,headers):
        request=json.loads(body);stage=request['stage'];key=headers['Idempotency-Key']
        assert request['package']['handoff']['RAW_CSV_UPLOAD'] is False
        assert all('body' not in s for s in request['package']['handoff']['sources'])
        if key not in self.seen:
            receipt={'receiver_id':'offline-work','mode':'OFFLINE_TEST','stage':stage,
                     'outcome':'SUCCESS',
                     'idempotency_key':request['idempotency_key'],'package_sha256':request['package_sha256'],
                     stage+'_at':NOW.isoformat()}
            if stage in ('generated','delivered'):receipt['report_sha256']=sha(b'generated test report')
            if stage=='generated':receipt['chapter_ids']=[f'{n:02}' for n in range(1,11)]
            if stage=='delivered':receipt['delivery_id']='offline-receipt'
            self.seen[key]=(sha(body),signed(receipt,WORK_KEY));self.created[stage]=self.created.get(stage,0)+1
        assert self.seen[key][0]==sha(body), 'Idempotency conflict'
        if self.fail_after==stage:
            self.fail_after=None
            raise TimeoutError('ambiguous response after receiver persisted result')
        result=copy.deepcopy(self.seen[key][1])
        if self.corrupt:result=self.corrupt(result)
        return Response(encoded(result),headers={'Content-Type':'application/json'})


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.raw=root/'raw';self.raw.mkdir();self.meta=root/'meta';self.meta.mkdir()
        self.state=MemoryEvidenceStore()
        self.store=RuntimeStore(raw_root=self.raw,metadata_store=self.state)
        self.grant_data={'permit_id':'offline-test','mode':'OFFLINE_TEST','target_date':DAY,
            'not_before':(NOW-timedelta(hours=1)).isoformat(),'expires_at':(NOW+timedelta(hours=1)).isoformat(),
            'operations':['SOURCE_HTTP','WORK_HTTP'],'source_ids':list(SOURCES),
            'private_root':str(self.raw),'automatic_access_confirmed':True,'retention_confirmed':True,
            'access_evidence_ref':'TEST_ONLY','retention_evidence_ref':'TEST_ONLY',
            'retention_days':{k:90 for k in SOURCES},'work_endpoint':WORK_URL}
        self.factory=Factory(self.source_handler)
        self.receiver=Receiver();self.work_factory=Factory(self.receiver.handle)
        self.event_data={'head_sha':HEAD,'mode':'OFFLINE_TEST','cadence':'19:30','trading_date':DAY,
            'schedule_job_id':SCHEDULE_JOB,'contract_version':'1.0.0','run_id':'offline-run',
            'nominal_schedule_time':'2026-12-04T11:30:00Z',
            'trigger_received_at':'2026-12-04T11:30:01Z','runtime_started_at':'2026-12-04T11:30:02Z'}

    def source_handler(self,host,method,path,body,headers):
        url='https://'+host+path
        key=next(k for k,s in SOURCES.items() if s.url==url)
        return Response(capture(key).body)

    def grant(self):return Grant(signed(self.grant_data),KEY)
    def transport(self,**kwargs):
        return SourceHTTPTransport(store=self.store,grant=self.grant(),connection_factory=self.factory,clock=lambda:NOW,**kwargs)
    def work(self):
        return WorkHTTPClient(endpoint=WORK_URL,receiver_id='offline-work',receipt_key=WORK_KEY,
            grant=self.grant(),bearer_token='OFFLINE_TEST_TOKEN',connection_factory=self.work_factory,clock=lambda:NOW)
    def run_worker(self):
        with patch('socket.socket',side_effect=AssertionError('LIVE_HTTP_FORBIDDEN')):
            return process_trigger(signed(self.event_data),event_key=KEY,expected_head=HEAD,
                expected_schedule_job_id=SCHEDULE_JOB,
                calendar=Calendar('offline-fixture',{date.fromisoformat(DAY):True}),store=self.state,
                source_transport=self.transport(),work_client=self.work(),clock=lambda:NOW)

    def test_default_denies_before_connection(self):
        transport=SourceHTTPTransport(store=self.store,connection_factory=self.factory,clock=lambda:NOW)
        with self.assertRaisesRegex(ValueError,'AUTHORITY_KEY_REQUIRED'):transport.fetch('11549',DAY)
        self.assertEqual(self.factory.calls,[])

    def test_permit_signature_expiry_and_external_boundaries(self):
        for field,value,reason in [('automatic_access_confirmed',False,'EXTERNAL_ACCESS'),
            ('retention_confirmed',False,'EXTERNAL_ACCESS'),('access_evidence_ref','','EXTERNAL_EVIDENCE'),
            ('expires_at',(NOW-timedelta(seconds=1)).isoformat(),'PERMIT_EXPIRED'),
            ('target_date','2026-12-05','PERMIT_DATE'),('private_root',str(self.meta),'PERMIT_PRIVATE_ROOT')]:
            with self.subTest(field=field):
                original=self.grant_data[field];self.grant_data[field]=value
                with self.assertRaisesRegex(ValueError,reason):self.transport().fetch('11549',DAY)
                self.grant_data[field]=original
        broken=signed(self.grant_data);broken['payload']['permit_id']='tampered'
        with self.assertRaisesRegex(ValueError,'SIGNATURE_MISMATCH'):Grant(broken,KEY).check('SOURCE_HTTP',DAY,NOW,raw_root=self.raw)
        self.assertEqual(self.factory.calls,[])

    def test_real_mode_cannot_use_test_connection(self):
        self.grant_data['mode']='LIVE_SINGLE_USE'
        with self.assertRaisesRegex(ValueError,'TRANSPORT_MODE_MISMATCH'):self.transport().fetch('11549',DAY)

    def test_test_grant_cannot_open_real_connection(self):
        with self.assertRaisesRegex(ValueError,'TRANSPORT_MODE_MISMATCH'):
            SourceHTTPTransport(store=self.store,grant=self.grant(),clock=lambda:NOW).fetch('11549',DAY)

    def test_receipt_binds_exact_original_and_real_acquisition_time(self):
        c,r=self.transport().fetch('11549',DAY)
        self.assertEqual(c.body,capture('11549').body)
        self.assertEqual(r['sha256'],sha(c.body));self.assertEqual(r['bytes'],len(c.body))
        self.assertEqual(r['acquired_at'],NOW.isoformat());self.assertIsNone(r['published_at'])
        self.assertFalse(r['redirects_followed']);self.assertEqual(r['mode'],'OFFLINE_TEST')
        self.assertEqual(self.factory.closed,1)
        self.transport().fetch('11549',DAY)
        self.assertEqual(len(self.factory.calls),1)

    def test_tampered_stored_original_not_self_rehashed_into_pass(self):
        _,r=self.transport().fetch('11549',DAY)
        (self.raw/(r['receipt_id']+'.csv')).write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError,'STORED_RAW_TAMPERED'):self.transport().fetch('11549',DAY)
        self.assertEqual(len(self.factory.calls),1)

    def test_receipt_source_and_target_binding(self):
        _,r=self.transport().fetch('11549',DAY)
        with self.assertRaisesRegex(ValueError,'RECEIPT_BINDING_MISMATCH'):
            self.store.load(r['receipt_id'],source='11370',target=DAY,now=NOW)

    def test_timeout_consumes_single_use_without_retry(self):
        def timeout(*args):raise TimeoutError('fixture timeout')
        self.factory.handler=timeout
        with self.assertRaises(TimeoutError):self.transport().fetch('11549',DAY)
        with self.assertRaisesRegex(ValueError,'SINGLE_USE_ALREADY_CONSUMED'):self.transport().fetch('11549',DAY)
        self.assertEqual(len(self.factory.calls),1)

    def test_redirect_is_not_followed(self):
        self.factory.handler=lambda *args:Response(b'no',302,{'Location':'https://evil.invalid/'})
        with self.assertRaisesRegex(ValueError,'HTTP_REDIRECT_FORBIDDEN'):self.transport().fetch('11549',DAY)
        self.assertEqual(len(self.factory.calls),1);self.assertEqual(self.factory.closed,1)

    def test_status_length_encoding_and_stream_size_fail(self):
        for response,reason in [(Response(b'x',500),'HTTP_STATUS_FAILED'),
            (Response(b'x',headers={'Content-Length':'999999999'}),'HTTP_SIZE_LIMIT'),
            (Response(b'x',headers={'Content-Length':'2'}),'HTTP_LENGTH_MISMATCH'),
            (Response(b'x',headers={'Content-Encoding':'gzip'}),'HTTP_ENCODING_UNSUPPORTED'),
            (Response(b''),'HTTP_EMPTY_RESPONSE')]:
            factory=Factory(lambda *args:response)
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
                request_bytes(SOURCES['11549'].url,connection_factory=factory,clock=lambda:NOW)
            self.assertEqual(factory.closed,1)
        response=Response(b'12345');response.headers.pop('Content-Length')
        with self.assertRaisesRegex(ValueError,'HTTP_SIZE_LIMIT'):
            request_bytes(SOURCES['11549'].url,connection_factory=Factory(lambda *args:response),max_bytes=3,clock=lambda:NOW)

    def test_total_timeout(self):
        ticks=iter([0,61])
        with self.assertRaisesRegex(ValueError,'HTTP_TOTAL_TIMEOUT'):
            request_bytes(SOURCES['11549'].url,connection_factory=self.factory,clock=lambda:NOW,monotonic=lambda:next(ticks))

    def test_retention_deadline_and_only_owned_files_purged(self):
        self.grant_data['retention_days']['11549']=1
        _,r=self.transport().fetch('11549',DAY)
        old=self.raw/'owner_historical.csv';old.write_bytes(b'untouched fixture')
        self.assertEqual(timestamp_local(r['expires_at']),NOW+timedelta(days=1))
        with self.assertRaisesRegex(ValueError,'RAW_RETENTION_EXPIRED'):
            self.store.load(r['receipt_id'],source='11549',target=DAY,now=NOW+timedelta(days=1))
        self.assertEqual(self.store.purge_expired(NOW+timedelta(days=1)),[r['receipt_id']])
        self.assertTrue(old.exists());self.assertFalse((self.raw/(r['receipt_id']+'.csv')).exists())
        self.assertEqual(self.store.purge_expired(NOW+timedelta(days=2)),[])

    def test_retention_over_90_rejected(self):
        self.grant_data['retention_days']['11549']=91
        with self.assertRaisesRegex(ValueError,'RETENTION_BOUNDARY'):self.transport().fetch('11549',DAY)

    def test_uncommitted_write_has_retention_record(self):
        with patch('src.four_source_runtime.os.link',side_effect=OSError('fixture disk error')):
            with self.assertRaises(OSError):self.transport().fetch('11549',DAY)
        row=next(iter(self.state.receipts.values()))
        self.assertEqual(row['state'],'WRITING')
        self.assertEqual(len(self.store.purge_expired(NOW+timedelta(days=90))),1)

    def test_partial_failure_keeps_three_qualified_sources(self):
        original=self.factory.handler
        self.factory.handler=lambda host,method,path,body,headers: Response(b'failed',503) if 'STOCK_DAY_ALL' in path else original(host,method,path,body,headers)
        result=acquire_handoff(self.transport(),target_date=DAY,evaluated_at=NOW.isoformat())
        self.assertEqual(len(result['classification']['valid_current']),3)
        self.assertEqual(len(result['current_observations']),3)
        self.assertEqual(result['transport_mode'],'OFFLINE_TEST')
        self.assertTrue(result['synthetic'])

    def test_full_worker_three_stages_then_duplicate_no_io(self):
        result=self.run_worker()
        self.assertEqual(result['status'],'RECEIVER_ACK_TEST_ONLY');self.assertTrue(result['receiver_reported_on_time'])
        self.assertEqual(result['independent_delivery_proof'],'UNKNOWN')
        self.assertEqual(self.receiver.created,{'accepted':1,'generated':1,'delivered':1})
        self.assertEqual(len(self.factory.calls),4)
        result=self.run_worker()
        self.assertEqual(result['status'],'DUPLICATE_OCCURRENCE')
        self.assertEqual(len(self.factory.calls),4);self.assertEqual(len(self.work_factory.calls),3)

    def test_ambiguous_generation_duplicate_never_retries_io(self):
        self.receiver.fail_after='generated'
        with self.assertRaises(TimeoutError):self.run_worker()
        self.assertEqual(self.receiver.created,{'accepted':1,'generated':1})
        result=self.run_worker()
        self.assertEqual(result['status'],'DUPLICATE_OCCURRENCE')
        self.assertEqual(result['prior_status'],'FAILED_OR_OUTCOME_UNKNOWN')
        self.assertEqual(len(self.factory.calls),4)
        self.assertEqual(self.receiver.created,{'accepted':1,'generated':1})
        self.assertEqual(len(self.work_factory.calls),2)

    def test_receiver_signature_not_200_is_delivery_evidence(self):
        self.receiver.corrupt=lambda envelope:{**envelope,'signature':'0'*64}
        with self.assertRaisesRegex(ValueError,'SIGNATURE_MISMATCH'):self.run_worker()
        row=next(iter(self.state.executions.values()))
        self.assertTrue(all(row[k] is None for k in ('accepted','generated','delivered')))

    def test_mismatched_receiver_package_chapters_and_future_receipts(self):
        for field,value,reason in [('receiver_id','wrong','WORK_RECEIPT_IDENTITY'),
            ('package_sha256','0'*64,'WORK_RECEIPT_BINDING'),('accepted_at',(NOW+timedelta(seconds=1)).isoformat(),'WORK_RECEIPT_TIME')]:
            # Reset only derivative test execution state between independent cases.
            self.state.executions.clear()
            self.receiver.seen={};self.receiver.created={}
            def corrupt(envelope):
                payload=copy.deepcopy(envelope['payload']);payload[field]=value
                return signed(payload,WORK_KEY)
            self.receiver.corrupt=corrupt
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,reason):self.run_worker()

    def test_receiver_does_not_promote_fixture_to_live(self):
        self.event_data['mode']='LIVE_SINGLE_USE'
        with self.assertRaisesRegex(ValueError,'TRIGGER_MODE_MISMATCH'):self.run_worker()
        self.assertEqual(len(self.factory.calls),0)

    def test_wrong_trigger_head_or_signature_never_acquires(self):
        self.event_data['head_sha']='0'*40
        with self.assertRaisesRegex(ValueError,'TRIGGER_HEAD_MISMATCH'):self.run_worker()
        self.assertEqual(len(self.factory.calls),0)

    def test_unknown_calendar_fail_closed(self):
        with self.assertRaisesRegex(ValueError,'CALENDAR_COVERAGE_UNKNOWN'):
            process_trigger(signed(self.event_data),event_key=KEY,expected_head=HEAD,
                expected_schedule_job_id=SCHEDULE_JOB,
                calendar=Calendar('test',{}),store=self.state,source_transport=self.transport(),
                work_client=self.work(),clock=lambda:NOW)
        self.assertEqual(self.factory.calls,[])

    def test_claim_is_permanent_and_owner_fenced(self):
        binding,key,_=occurrence_binding(self.event_data,expected_schedule_job_id=SCHEDULE_JOB)
        owner,_=self.state.claim(key,binding,NOW)
        duplicate,_=self.state.claim(key,binding,NOW+timedelta(days=1))
        self.assertIsNone(duplicate)
        with self.assertRaisesRegex(ValueError,'EXECUTION_FENCED'):
            self.state.save(key,'wrong-owner','payload',{},NOW)
        self.state.save(key,owner,'payload',{'fixture':True},NOW)
        with self.assertRaisesRegex(ValueError,'EXECUTION_IMMUTABLE_FIELD'):
            self.state.save(key,owner,'payload',{},NOW)

    def test_atomic_concurrent_claim_exactly_one_owner(self):
        binding,key,_=occurrence_binding(self.event_data,expected_schedule_job_id=SCHEDULE_JOB)
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims=list(pool.map(lambda _:self.state.claim(key,binding,NOW),range(32)))
        self.assertEqual(sum(owner is not None for owner,_ in claims),1)

    def test_five_field_key_ignores_run_id_and_normalizes_timezone(self):
        binding,key,_=occurrence_binding(self.event_data,expected_schedule_job_id=SCHEDULE_JOB)
        self.assertEqual(set(binding),{'schedule_job_id','nominal_schedule_time','trading_date','cadence','contract_version'})
        changed={**self.event_data,'nominal_schedule_time':'2026-12-04T19:30:00+08:00','run_id':'another-job'}
        self.assertEqual(key,occurrence_binding(changed,expected_schedule_job_id=SCHEDULE_JOB)[1])
        self.run_worker();self.event_data.update(changed)
        self.assertEqual(self.run_worker()['status'],'DUPLICATE_OCCURRENCE')
        self.assertEqual(len(self.factory.calls),4);self.assertEqual(len(self.work_factory.calls),3)

    def test_wrong_cadence_contract_nominal_or_job_fail_before_io(self):
        for field,value in [('cadence','22:30'),('contract_version','other'),
                            ('nominal_schedule_time','2026-12-04T13:05:00Z'),('schedule_job_id','other-job')]:
            old=self.event_data[field];self.event_data[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):self.run_worker()
            self.event_data[field]=old
        self.assertEqual(self.factory.calls,[])

    def test_trigger_receiver_authentication_and_occurrence_binding(self):
        class Auth:
            def verified_claims(_,headers):
                return {'iss':'https://accounts.google.com','aud':'test-admission','email':'test-scheduler',
                        'email_verified':True,'exp':NOW.timestamp()+60}
        receiver=TriggerReceiver(authenticator=Auth(),audience='test-admission',
                                 principal='test-scheduler',schedule_job_id=SCHEDULE_JOB)
        headers={'X-CloudScheduler-JobName':SCHEDULE_JOB,'X-CloudScheduler-ScheduleTime':self.event_data['nominal_schedule_time']}
        result=receiver.receive(encoded(self.event_data),headers,NOW)
        self.assertEqual(result['trigger_received_at'],NOW.isoformat())
        self.assertFalse(result['dispatch_authorized']);self.assertIsNone(result['durable_store_provider'])
        with self.assertRaisesRegex(ValueError,'TRIGGER_HEADER_BINDING'):
            receiver.receive(encoded(self.event_data),{**headers,'X-CloudScheduler-JobName':'wrong'},NOW)
        receiver.principal='other'
        with self.assertRaisesRegex(ValueError,'TRIGGER_PRINCIPAL'):receiver.receive(encoded(self.event_data),headers,NOW)
        receiver.authenticator=None
        with self.assertRaisesRegex(ValueError,'TRIGGER_AUTHENTICATOR'):receiver.receive(encoded(self.event_data),headers,NOW)

    def test_noncanonical_date_cannot_create_second_occurrence(self):
        self.event_data['trading_date']='20261204'
        with self.assertRaisesRegex(ValueError,'OCCURRENCE_DATE_FORMAT'):self.run_worker()
        self.assertEqual(self.factory.calls,[])

    def test_work_rejects_raw_attachment_before_transport(self):
        self.run_worker();package=copy.deepcopy(next(iter(self.state.executions.values()))['payload'])
        calls=len(self.work_factory.calls)
        package['handoff']['sources'][0]['raw_bytes']='TEST RAW CSV'
        with self.assertRaisesRegex(ValueError,'RAW_PAYLOAD_FORBIDDEN'):
            self.work().exchange('accepted',package)
        self.assertEqual(len(self.work_factory.calls),calls)

    def test_existing_private_filename_never_overwritten_or_registered_for_purge(self):
        class FixedId:hex='1'*32
        existing=self.raw/(FixedId.hex+'.csv');existing.write_bytes(b'owner fixture')
        with patch('src.four_source_runtime.uuid.uuid4',return_value=FixedId()):
            with self.assertRaisesRegex(ValueError,'RAW_FILE_EXISTS'):self.transport().fetch('11549',DAY)
        self.assertEqual(existing.read_bytes(),b'owner fixture')
        self.assertEqual(self.state.receipts,{})
        self.store.purge_expired(NOW+timedelta(days=100))
        self.assertTrue(existing.exists())

    def test_partial_source_failure_still_reaches_work_with_failure_evidence(self):
        original=self.factory.handler
        self.factory.handler=lambda host,method,path,body,headers: Response(b'failed',503) if 'STOCK_DAY_ALL' in path else original(host,method,path,body,headers)
        result=self.run_worker()
        self.assertEqual(result['status'],'RECEIVER_ACK_TEST_ONLY')
        package=next(iter(self.state.executions.values()))['payload']
        self.assertEqual(len(package['handoff']['current_observations']),3)
        self.assertEqual(package['handoff']['sources'][0]['reason'],'HTTP_STATUS_FAILED')

    def test_trigger_runtime_and_ack_times_stay_distinct(self):
        self.run_worker();row=next(iter(self.state.executions.values()));p=row['payload']
        self.assertNotEqual(p['trigger_received_at'],p['runtime_started_at'])
        self.assertEqual(p['worker_started_at'],NOW.isoformat())
        self.assertIn('accepted_at',row['accepted']);self.assertIn('generated_at',row['generated'])
        self.assertIn('delivered_at',row['delivered'])
        self.assertNotIn('independent_delivery_proof',row['delivered'])

    def test_independent_readonly_proof_separate_authority(self):
        self.run_worker();row=next(iter(self.state.executions.values()));p=row['payload'];r=row['delivered']
        proof={'occurrence_key':p['idempotency_key'],'package_sha256':sha(encoded(p)),
               'report_sha256':r['report_sha256'],'delivery_id':r['delivery_id'],'mode':'OFFLINE_TEST',
               'verifier_id':'separate-read-only-verifier','evidence_ref':'test-independent-receipt',
               'delivery_verified':True,'read_only':True,'delivered_at':r['delivered_at'],
               'delivery_observed_at':NOW.isoformat(),'verified_at':NOW.isoformat()}
        independent_key=b'independent test verifier authority'*2
        result=verify_independent_delivery(signed(proof,independent_key),key=independent_key,
                  package=p,receiver_receipt=r,now=NOW)
        self.assertEqual(result['status'],'TEST_PROOF_ONLY');self.assertTrue(result['on_time'])
        for field,value,reason in [('verifier_id',r['receiver_id'],'INDEPENDENT_VERIFIER_REQUIRED'),
            ('delivery_verified',False,'INDEPENDENT_DELIVERY_NOT_VERIFIED'),
            ('package_sha256','0'*64,'INDEPENDENT_PROOF_BINDING_MISMATCH'),
            ('verified_at',(NOW+timedelta(seconds=1)).isoformat(),'INDEPENDENT_PROOF_TIME_INVALID')]:
            bad={**proof,field:value}
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,reason):
                verify_independent_delivery(signed(bad,independent_key),key=independent_key,package=p,receiver_receipt=r,now=NOW)
        late=(NOW+timedelta(minutes=20)).isoformat()
        proof.update(delivered_at=late,delivery_observed_at=late,verified_at=late)
        result=verify_independent_delivery(signed(proof,independent_key),key=independent_key,
                  package=p,receiver_receipt={**r,'delivered_at':late},now=NOW+timedelta(minutes=20))
        self.assertFalse(result['on_time'])

    def test_failed_or_wrong_chapter_generation_ack_never_delivers(self):
        for change,reason in [({'outcome':'FAILED'},'WORK_RECEIPT_NOT_SUCCESSFUL'),
                              ({'chapter_ids':['01']},'REPORT_CHAPTERS_MISMATCH')]:
            self.state.executions.clear();self.receiver.seen={};self.receiver.created={}
            def corrupt(envelope):
                payload=copy.deepcopy(envelope['payload'])
                if payload['stage']=='generated':payload.update(change)
                return signed(payload,WORK_KEY)
            self.receiver.corrupt=corrupt
            with self.assertRaisesRegex(ValueError,reason):self.run_worker()
            self.assertNotIn('delivered',self.receiver.created)


def timestamp_local(value):return datetime.fromisoformat(value)


if __name__=='__main__':unittest.main()
