import unittest
from datetime import date,timedelta
from src.report_first_candidate import Slot, Calendar, StartEvidence, SLOTS, digest, DeliveryReceipt, verify_delivery, verify_three_days
from src.report_first_bridge import *
D=date(2026,12,2)
CAL=Calendar('SYNTHETIC-ONLY',{D+timedelta(days=n):True for n in range(-1,3)})

def runtime(slot,reason):
    return {'artifact':RUNTIME,'trading_date':slot.day.isoformat(),'cadence':slot.cadence,'validation_status':'BLOCKED','blocking_reason':reason}

def source(slot,reason):
    return {'artifact':PHASE2,'trading_date':slot.day.isoformat(),'cadence':slot.cadence,'validation_status':'FAIL_CLOSED','blocking_reason':reason,'ranking':None}

class BridgeTests(unittest.TestCase):
    def setUp(self): self.s=Slot(D,'19:30'); self.t=self.s.nominal
    def replay(self,**kw):
        args={'now':self.t+timedelta(seconds=600),'synthetic':True};args.update(kw)
        return replay_exception(self.s,CAL,**args)
    def test_counts(self):
        self.assertEqual([len(section_registry(s)) for s in SLOTS],[10,6,8,10])
    def test_complete_four(self):
        for s in SLOTS:
            r=synthetic_complete(Slot(D,s),CAL,synthetic=True)
            self.assertEqual(r['report_status'],'COMPLETE');self.assertFalse(r['formal_publication_authorized']);self.assertEqual(r['section_completeness']['available'],len(section_registry(s)))
    def test_0730_short_evidence(self):
        r=replay_exception(Slot(D,'07:30'),CAL,now=Slot(D,'07:30').nominal+timedelta(seconds=600),runtime={'validation_status':'BLOCKED','blocking_reason':'LATEST_PASS_1930_STATE_REQUIRED'},synthetic=True)
        self.assertIn('LATEST_PASS_1930_STATE_REQUIRED',r['failure_reasons']);self.assertEqual(r['diagnostics'][0]['slot_binding'],'UNBOUND')
    def test_missing_previous_both(self):
        for c in ('09:30','12:00'):
            s=Slot(D,c);r=replay_exception(s,CAL,now=s.deadline,runtime=runtime(s,'LIVE_PREVIOUS_PRODUCTION_STATE_MISSING'),synthetic=True)
            self.assertIn('LIVE_PREVIOUS_PRODUCTION_STATE_MISSING',r['failure_reasons']);self.assertEqual(r['section_completeness']['available'],0)
    def test_stale_catalogue(self):
        r=self.replay(source=source(self.s,'STALE_OR_FUTURE_CATALOGUE'));self.assertIn('STALE_OR_FUTURE_CATALOGUE',r['failure_reasons']);self.assertIsNone(r['data_as_of'])
    def test_other_source_artifacts(self):
        for artifact in ('RATE_PRODUCTION_OFFICIAL_SOURCE_ACQUISITION_EVIDENCE','RATE_PUBLIC_OFFICIAL_ACQUISITION_EVIDENCE'):
            r=self.replay(source={**source(self.s,'SOURCE_MISSING'),'artifact':artifact});self.assertEqual(r['diagnostics'][0]['artifact'],artifact);self.assertFalse(r['diagnostics'][0]['authority_verified'])
    def test_slot_mismatch(self):
        with self.assertRaisesRegex(ValueError,'SLOT_MISMATCH'):self.replay(source=source(Slot(D,'12:00'),'STALE_OR_FUTURE_CATALOGUE'))
    def test_artifact_mismatch(self):
        with self.assertRaisesRegex(ValueError,'ARTIFACT_MISMATCH'):self.replay(runtime=source(self.s,'STALE_OR_FUTURE_CATALOGUE'))
    def test_sanitized(self):
        r=self.replay(source={**source(self.s,'arbitrary text not for output'),'secret':'not for output'});self.assertNotIn('not for output',str(r));self.assertIn('OTHER_UNCLASSIFIED',r['failure_reasons'])
    def test_pass_not_authority(self):
        r=self.replay(source={'artifact':PHASE2,'validation_status':'PASS','cadence':'19:30','trading_date':D.isoformat()});self.assertEqual(r['section_completeness']['available'],0);self.assertFalse(r['diagnostics'][0]['authority_verified'])
    def test_no_live(self):
        with self.assertRaisesRegex(ValueError,'OFFLINE_REPLAY_ONLY'):self.replay(synthetic=False)
    def test_no_state_write(self):
        r=self.replay();self.assertFalse(r['state_write_authorized']);self.assertFalse(r['formal_publication_authorized']);self.assertEqual(r['production_credit'],0);self.assertEqual(r['cer081_credit'],0)
    def test_cutoff_boundary(self):
        for sec,expected in [(599,'WAIT'),(600,'EXCEPTION_REPORT_DUE'),(899,'EXCEPTION_REPORT_DUE'),(900,'MISSED_START_ALERT')]:
            self.assertEqual(deadline_action(self.s,CAL,now=self.t+timedelta(seconds=sec),delivered=False,start=None),expected)
    def test_cutoff_not_compliance_fail(self):
        r=self.replay();self.assertEqual(r['scheduler_status'],'PENDING_START_EVIDENCE');self.assertIsNone(r['actual_start_time'])
    def test_no_premature_report(self):
        with self.assertRaisesRegex(ValueError,'REPORT_NOT_DUE'):self.replay(now=self.t+timedelta(seconds=599))
    def test_deadline_missing(self):
        self.assertEqual(self.replay(now=self.s.deadline)['scheduler_status'],'SCHEDULER_START_MISSING')
    def test_delivery_alert(self):
        s=StartEvidence('occ',self.s.key,self.t,'run',self.t,self.t);self.assertEqual(deadline_action(self.s,CAL,now=self.s.deadline,start=s,delivered=False),'MISSED_DELIVERY_ALERT')
    def test_duplicate(self):
        self.assertEqual(deadline_action(self.s,CAL,now=self.s.deadline,delivered=True,start=None),'NO_DUPLICATE_DELIVERY')
    def test_nontrading(self):
        self.assertEqual(deadline_action(self.s,Calendar('synthetic',{D:False}),now=self.s.deadline,delivered=False,start=None),'SKIP_NON_TRADING_DAY')
    def test_unknown_calendar(self):
        with self.assertRaisesRegex(ValueError,'CALENDAR_COVERAGE_UNKNOWN'):deadline_action(self.s,Calendar('synthetic',{}),now=self.s.deadline,delivered=False,start=None)
    def test_12_mixed_delivery(self):
        days=tuple(D+timedelta(days=i) for i in range(3)); rows=[]
        for d in days:
            for c in SLOTS:
                s=Slot(d,c);r=synthetic_complete(s,CAL,synthetic=True) if c=='07:30' else replay_exception(s,CAL,now=s.nominal+timedelta(seconds=600),synthetic=True)
                a=DeliveryReceipt(s.key,digest(r),s.nominal+timedelta(seconds=700),'synthetic-'+s.key)
                rows.append(verify_delivery(s,r,a,s.deadline))
        self.assertTrue(verify_three_days(CAL,days,tuple(rows))['synthetic_delivery_target_met'])
