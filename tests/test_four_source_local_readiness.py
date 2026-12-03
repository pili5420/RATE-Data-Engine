"""Generated fixtures only. No official source HTTP and no private originals."""
from datetime import timedelta
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.four_source_runtime import RuntimeStore, encoded, sha
from src.four_source_sqlite import LocalSQLiteEvidenceStore
from src.four_source_first_live import run_once
from src.four_source_delivery import occurrence_binding
from src.four_source_csv import SOURCES
from tests.test_four_source_runtime import NOW, KEY, signed, Factory, Response
from tests.test_four_source_csv import DAY, capture


class LocalReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.raw=root/'raw';self.meta=root/'meta';self.out=root/'out'
        for directory in (self.raw,self.meta,self.out):directory.mkdir()
        self.db=self.meta/'evidence.sqlite'
        self.binding={'schedule_job_id':'local-qualification/four-source','nominal_schedule_time':'2026-12-04T11:30:00+00:00',
            'trading_date':DAY,'cadence':'19:30','contract_version':'1.0.0'}
        self.key=occurrence_binding(self.binding,expected_schedule_job_id=self.binding['schedule_job_id'])[1]
        self.evidence={'mode':'OFFLINE_TEST','reference':'fixture-access','automatic_access_allowed':True,
            'sources':{k:s.url for k,s in SOURCES.items()},'not_before':(NOW-timedelta(minutes=1)).isoformat(),
            'expires_at':(NOW+timedelta(hours=1)).isoformat(),'private_root':str(self.raw),
            'retention_evidence_ref':'fixture-retention','retention_days':{k:1 for k in SOURCES}}
        self.permit={'mode':'OFFLINE_TEST','permit_id':'fixture-permit','target_date':DAY,
            'not_before':self.evidence['not_before'],'expires_at':self.evidence['expires_at'],
            'operations':['SOURCE_HTTP'],'source_ids':list(SOURCES),'private_root':str(self.raw),
            'retention_days':self.evidence['retention_days'],'automatic_access_confirmed':True,'retention_confirmed':True,
            'access_evidence_ref':'fixture-access','retention_evidence_ref':'fixture-retention',
            'access_evidence_sha256':sha(encoded(self.evidence)),'metadata_path':str(self.db),'outbox_root':str(self.out),
            'occurrence':self.binding}
        self.factory=Factory(self.handler)

    def store(self,**kw):return LocalSQLiteEvidenceStore(self.db,mode=kw.get('mode','OFFLINE_TEST'),raw_root=self.raw)
    def handler(self,host,method,path,body,headers):
        self.assertIsNone(body);self.assertEqual(method,'GET')
        source=next(k for k,s in SOURCES.items() if s.url=='https://'+host+path)
        return Response(capture(source).body)
    def run_once(self,**kw):
        args=dict(target=DAY,raw_root=self.raw,db_path=self.db,outbox=self.out,permit=signed(self.permit),
            access_evidence=signed(self.evidence),authority_key=KEY,clock=lambda:NOW,connection_factory=self.factory)
        args.update(kw)
        with patch('http.client.HTTPSConnection',side_effect=AssertionError('LIVE_HTTP_FORBIDDEN')):
            return run_once(**args)
    def child(self,code):
        prelude='from src.four_source_sqlite import LocalSQLiteEvidenceStore; from datetime import datetime; import json,os; '
        prelude+=f's=LocalSQLiteEvidenceStore({str(self.db)!r},mode="OFFLINE_TEST",raw_root={str(self.raw)!r}); '
        return subprocess.run([sys.executable,'-B','-c',prelude+code],capture_output=True,text=True)

    def test_cross_process_permit_persistence(self):
        self.store().consume('p','11549',DAY)
        result=self.child(f's.consume("p","11549",{DAY!r})')
        self.assertNotEqual(result.returncode,0);self.assertIn('SINGLE_USE_ALREADY_CONSUMED',result.stderr)
    def test_cross_process_claim_persistence(self):
        self.store().claim(self.key,self.binding,NOW)
        result=self.child(f'print(s.claim({self.key!r},{self.binding!r},datetime.fromisoformat({NOW.isoformat()!r}))[0])')
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(result.stdout.strip(),'None')
    def test_concurrent_atomic_claim(self):
        self.store()
        pre=f'from src.four_source_sqlite import LocalSQLiteEvidenceStore; from datetime import datetime; s=LocalSQLiteEvidenceStore({str(self.db)!r},mode="OFFLINE_TEST",raw_root={str(self.raw)!r}); print(s.claim({self.key!r},{self.binding!r},datetime.fromisoformat({NOW.isoformat()!r}))[0])'
        children=[subprocess.Popen([sys.executable,'-B','-c',pre],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(4)]
        results=[p.communicate(timeout=30) for p in children]
        self.assertTrue(all(p.returncode==0 for p in children),results)
        self.assertEqual(sum(out.strip()!='None' for out,err in results),1)
    def test_owner_fenced_immutable_stages(self):
        s=self.store();owner,_=s.claim(self.key,self.binding,NOW)
        with self.assertRaisesRegex(ValueError,'FENCED'):s.save(self.key,'wrong','payload',{},NOW)
        s.save(self.key,owner,'payload',{'a':1},NOW)
        with self.assertRaisesRegex(ValueError,'IMMUTABLE'):s.save(self.key,owner,'payload',{'a':2},NOW)
        s.finish(self.key,owner,'OUTBOX_WRITTEN',NOW)
        with self.assertRaisesRegex(ValueError,'FENCED'):s.save(self.key,owner,'outbox',{},NOW)
    def test_test_live_isolation(self):
        self.store()
        with self.assertRaisesRegex(ValueError,'MODE_OR_ROOT'):self.store(mode='LIVE_SINGLE_USE')
    def test_crash_uncommitted_transaction_rolls_back(self):
        self.store()
        result=self.child('db=s._open(); db.execute("BEGIN IMMEDIATE"); db.execute("INSERT INTO attempts VALUES(?,?,?)",("p","11549","2026-12-04")); os._exit(23)')
        self.assertEqual(result.returncode,23);self.store().consume('p','11549',DAY)
    def test_crash_committed_claim_cannot_reclaim(self):
        result=self.child(f's.claim({self.key!r},{self.binding!r},datetime.fromisoformat({NOW.isoformat()!r})); os._exit(23)')
        self.assertEqual(result.returncode,23)
        owner,record=self.store().claim(self.key,self.binding,NOW)
        self.assertIsNone(owner);self.assertEqual(record['status'],'CLAIMED')
    def test_receipt_immutable_hash_and_inventory(self):
        self.run_once();s=self.store();rows=s.retention_records();self.assertEqual(len(rows),4)
        row=rows[0]['receipt'];self.assertEqual(row['sha256'],sha((self.raw/(row['receipt_id']+'.csv')).read_bytes()))
        with self.assertRaisesRegex(ValueError,'ALREADY_EXISTS'):s.insert_receipt(row)
        with closing(sqlite3.connect(self.db)) as db:
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE receipts SET digest='bad'")
        self.assertEqual(len(self.store().retention_records()),4)
    def test_permit_cannot_bind_another_occurrence(self):
        s=self.store();s.claim(self.key,self.binding,NOW,permit_id='p')
        other={**self.binding,'schedule_job_id':'another-job'}
        key=occurrence_binding(other,expected_schedule_job_id='another-job')[1]
        with self.assertRaisesRegex(ValueError,'BATCH_PERMIT_ALREADY_CONSUMED'):
            self.store().claim(key,other,NOW,permit_id='p')
        self.assertIsNone(s.read_execution(key))
    def test_retention_expiry_only_owned_files(self):
        self.run_once();historical=self.raw/'unowned-fixture.csv';historical.write_bytes(b'generated fixture')
        runtime=RuntimeStore(raw_root=self.raw,metadata_store=self.store())
        row=self.store().retention_records()[0]['receipt']
        with self.assertRaisesRegex(ValueError,'EXPIRED'):
            runtime.load(row['receipt_id'],source=row['dataset_id'],target=DAY,now=NOW+timedelta(days=1))
        self.assertEqual(len(runtime.purge_expired(NOW+timedelta(days=1))),4)
        self.assertTrue(historical.exists());self.assertEqual(self.store().retention_records(),[])
    def test_retention_above_90_rejected_before_io(self):
        self.permit['retention_days']={k:91 for k in SOURCES}
        with self.assertRaisesRegex(ValueError,'RETENTION_BOUNDARY'):self.run_once()
        self.assertEqual(self.factory.calls,[]);self.assertFalse(self.db.exists())
    def test_no_permit_zero_requests_and_no_state(self):
        with self.assertRaises(ValueError):self.run_once(permit=None)
        self.assertEqual(self.factory.calls,[]);self.assertFalse(self.db.exists())
    def test_expired_evidence_zero_requests(self):
        self.evidence['expires_at']=NOW.isoformat()
        self.permit['access_evidence_sha256']=sha(encoded(self.evidence))
        with self.assertRaisesRegex(ValueError,'ACCESS_EVIDENCE_EXPIRED'):self.run_once()
        self.assertEqual(self.factory.calls,[]);self.assertFalse(self.db.exists())
    def test_outside_slot_zero_requests(self):
        with self.assertRaisesRegex(ValueError,'OUTSIDE_1930_1945_WINDOW'):
            self.run_once(clock=lambda:NOW+timedelta(minutes=15))
        self.assertEqual(self.factory.calls,[]);self.assertFalse(self.db.exists())
    def test_no_mock_in_live_mode(self):
        self.permit['mode']='LIVE_SINGLE_USE'
        with self.assertRaisesRegex(ValueError,'TRANSPORT_MODE_MISMATCH'):self.run_once()
        self.assertEqual(self.factory.calls,[])
    def test_writing_receipt_cannot_load_after_restart(self):
        s=self.store();runtime=RuntimeStore(raw_root=self.raw,metadata_store=s)
        raw=capture('11549').body;s.consume('p','11549',DAY)
        receipt={'requested_url':SOURCES['11549'].url,'final_url':SOURCES['11549'].url,
            'bytes':len(raw),'sha256':sha(raw),'acquired_at':NOW.isoformat()}
        with patch.object(s,'mark_receipt',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):runtime.persist('11549',DAY,raw,receipt,permit='p',retention_days=1,mode='OFFLINE_TEST')
        restarted=RuntimeStore(raw_root=self.raw,metadata_store=self.store())
        rid=restarted.find('p','11549',DAY)
        with self.assertRaisesRegex(ValueError,'RECEIPT_NOT_READY'):restarted.load(rid,source='11549',target=DAY,now=NOW)
        self.assertEqual(restarted.purge_expired(NOW+timedelta(days=1)),[rid])
    def test_missing_access_evidence_zero_requests(self):
        with self.assertRaises(ValueError):self.run_once(access_evidence=None)
        self.assertEqual(self.factory.calls,[]);self.assertFalse(self.db.exists())
    def test_modified_external_evidence_rejected(self):
        self.evidence['automatic_access_allowed']=False
        with self.assertRaisesRegex(ValueError,'ACCESS_EVIDENCE_BINDING'):self.run_once()
        self.assertEqual(self.factory.calls,[])
    def test_database_switch_rejected(self):
        with self.assertRaisesRegex(ValueError,'DATABASE_BINDING'):self.run_once(db_path=self.meta/'other.db')
        self.assertEqual(self.factory.calls,[])
    def test_duplicate_batch_no_http(self):
        self.run_once()
        with self.assertRaisesRegex(ValueError,'DUPLICATE_OCCURRENCE'):self.run_once()
        self.assertEqual(len(self.factory.calls),4)
    def test_partial_failure_and_no_raw_outbound(self):
        original=self.handler
        def fail_one(host,method,path,body,headers):
            if 'STOCK_DAY_ALL' in path:raise TimeoutError('generated failure')
            return original(host,method,path,body,headers)
        self.factory=Factory(fail_one);result=self.run_once()
        self.assertEqual(len(self.factory.calls),4)
        payload=Path(result['outbox']).read_bytes();handoff=json.loads(payload)
        self.assertEqual(len(handoff['sources']),4)
        self.assertEqual(len(self.store().retention_records()),3)
        self.assertIsNone(handoff['local_qualification']['receiver_acknowledged_at'])
        for source in SOURCES:self.assertNotIn(capture(source).body,payload)
        self.assertFalse(handoff['RAW_CSV_UPLOAD'])
    def test_outbox_existing_never_overwritten(self):
        destination=self.out/('work_handoff_'+DAY.replace('-','')+'.json');destination.write_bytes(b'prior')
        with self.assertRaisesRegex(ValueError,'OUTBOX_ALREADY_EXISTS'):self.run_once()
        self.assertEqual(destination.read_bytes(),b'prior');self.assertEqual(self.factory.calls,[])
    def test_crash_after_payload_never_reacquires(self):
        with patch('src.four_source_first_live.os.link',side_effect=KeyboardInterrupt):
            # Patch only outbox linking after acquisition by replacing acquisition with fixture projection.
            with patch('src.four_source_first_live.acquire_handoff',return_value={'sources':[]}):
                with self.assertRaises(KeyboardInterrupt):self.run_once()
        with self.assertRaisesRegex(ValueError,'DUPLICATE_OCCURRENCE'):self.run_once()
        self.assertEqual(self.factory.calls,[])


if __name__=='__main__':unittest.main()
