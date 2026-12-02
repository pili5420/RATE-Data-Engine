import unittest
from datetime import date, timedelta, datetime
from dataclasses import replace
from src.report_first_candidate import *

D=date(2026,12,2)
CAL=Calendar('SYNTHETIC-ONLY',{D+timedelta(days=i):True for i in range(-1,4)})

def inputs(slot):
    t=slot.nominal; domain=REQUIRED_DOMAIN[slot.cadence]; day=CAL.previous(slot.day) if slot.cadence=='07:30' else slot.day
    s=Source(domain,'SYNTHETIC-SOURCE',day,t+timedelta(seconds=10),True,day,t if domain=='market_intraday' else None,900 if domain=='market_intraday' else None)
    sections=(SectionSpec('01','總覽（測試章節）',(domain,)),SectionSpec('09','投資組合（測試章節）',(domain,),True))
    content={k:SectionContent('合成測試內容；非實際行情或投資建議。',True) for k in ['01','09']}
    start=StartEvidence('fixture-'+slot.key,slot.key,t,'run-'+slot.key,t,t+timedelta(seconds=5))
    return dict(now=t+timedelta(seconds=60),start=start,sources=(s,),sections=sections,content=content,previous_state_valid=True,decision_gate_pass=True,synthetic=True)

def report(slot,**kw):
    args=inputs(slot);args.update(kw);return build_report(slot,CAL,**args)

def receipt(slot,r,seconds=100):
    return DeliveryReceipt(slot.key,digest(r),slot.nominal+timedelta(seconds=seconds),'receipt-'+slot.key)

class CandidateTests(unittest.TestCase):
    def setUp(self): self.slot=Slot(D,'19:30');self.args=inputs(self.slot);self.t=self.slot.nominal
    def test_four_complete(self):
        for c in SLOTS:
            with self.subTest(c=c):
                r=report(Slot(D,c));self.assertEqual(r['report_status'],'COMPLETE');self.assertFalse(r['state_write_authorized']);self.assertEqual(r['production_credit'],0)
    def test_missing_predecessor(self):
        r=report(self.slot,previous_state_valid=False);self.assertEqual(r['report_status'],'DEGRADED');self.assertEqual(r['sections'][1]['status'],'UNAVAILABLE')
    def test_source_absent(self): self.assertEqual(report(self.slot,sources=())['report_status'],'DATA_UNAVAILABLE')
    def test_stale_source(self):
        s=replace(self.args['sources'][0],source_date=D-timedelta(days=1));r=report(self.slot,sources=(s,));self.assertEqual(r['data_freshness'][0]['freshness'],'STALE');self.assertEqual(r['report_status'],'DATA_UNAVAILABLE')
    def test_future_source(self):
        s=replace(self.args['sources'][0],source_date=D+timedelta(days=1));self.assertIn('SOURCE_FUTURE',report(self.slot,sources=(s,))['failure_reasons'])
    def test_future_retrieval(self):
        s=replace(self.args['sources'][0],retrieved_at=self.t+timedelta(seconds=61));self.assertIn('SOURCE_FUTURE',report(self.slot,sources=(s,))['failure_reasons'])
    def test_unvalidated_source(self): self.assertEqual(report(self.slot,sources=(replace(self.args['sources'][0],validated=False),))['report_status'],'DATA_UNAVAILABLE')
    def test_expected_date_spoof(self):
        s=replace(self.args['sources'][0],source_date=D-timedelta(days=1),expected_date=D-timedelta(days=1));self.assertIn('SOURCE_DATE_MISMATCH',report(self.slot,sources=(s,))['failure_reasons'])
    def test_existing_failure(self):
        s=replace(self.args['sources'][0],failure_reason='STALE_OR_FUTURE_CATALOGUE');self.assertIn('STALE_OR_FUTURE_CATALOGUE',report(self.slot,sources=(s,))['failure_reasons'])
    def test_unknown_failure_sanitized(self):
        s=replace(self.args['sources'][0],failure_reason='PRIVATE TEXT');r=report(self.slot,sources=(s,));self.assertNotIn('PRIVATE TEXT',str(r));self.assertIn('OTHER_UNCLASSIFIED',r['failure_reasons'])
    def test_partial(self):
        r=report(self.slot,content={'01':self.args['content']['01']});self.assertEqual(r['report_status'],'PARTIAL_VALID');self.assertEqual(r['section_completeness']['rendered'],2)
    def test_non_synthetic_rejected(self):
        with self.assertRaisesRegex(ValueError,'SYNTHETIC_ONLY'): report(self.slot,synthetic=False)
    def test_calendar_unknown(self):
        with self.assertRaisesRegex(ValueError,'COVERAGE_UNKNOWN'): Calendar('fixture',{}).trading(D)
    def test_calendar_previous(self): self.assertEqual(CAL.previous(D),D-timedelta(days=1))
    def test_calendar_no_weekday_inference(self):
        with self.assertRaises(ValueError): Calendar('fixture',{D:True,D-timedelta(days=1):False}).previous(D)
    def test_missing_start(self):
        r=report(self.slot,start=None,now=self.slot.deadline);self.assertEqual(r['report_status'],'SCHEDULER_EXCEPTION');self.assertIsNone(r['actual_start_time'])
    def test_start_before_due(self):
        with self.assertRaisesRegex(ValueError,'NOT_DUE'): report(self.slot,start=None)
    def test_start_boundary(self):
        for sec,expected in [(900,'ON_TIME'),(901,'SCHEDULER_START_LATE')]:
            s=replace(self.args['start'],actual_start=self.t+timedelta(seconds=sec));self.assertEqual(assess_start(self.slot,s,self.t+timedelta(seconds=901)),expected)
    def test_start_wrong_slot(self): self.assertEqual(assess_start(self.slot,replace(self.args['start'],slot_key='wrong'),self.args['now']),'SCHEDULER_START_INVALID')
    def test_start_future(self): self.assertEqual(assess_start(self.slot,replace(self.args['start'],actual_start=self.t+timedelta(seconds=61)),self.args['now']),'SCHEDULER_START_INVALID')
    def test_intraday_expired(self):
        slot=Slot(D,'09:30');args=inputs(slot);s=replace(args['sources'][0],max_age_seconds=59);self.assertEqual(report(slot,sources=(s,))['report_status'],'DATA_UNAVAILABLE')
    def test_intraday_missing_observation(self):
        slot=Slot(D,'12:00');s=replace(inputs(slot)['sources'][0],observed_at=None);self.assertEqual(report(slot,sources=(s,))['report_status'],'DATA_UNAVAILABLE')
    def test_delivery_boundary(self):
        r=report(self.slot)
        for sec,expected in [(900,'ON_TIME'),(901,'LATE')]: self.assertEqual(verify_delivery(self.slot,r,receipt(self.slot,r,sec),self.t+timedelta(seconds=901))['delivery_status'],expected)
    def test_delivery_wrong_hash(self):
        r=report(self.slot);self.assertEqual(verify_delivery(self.slot,r,replace(receipt(self.slot,r),report_sha256='wrong'),self.slot.deadline)['delivery_status'],'INVALID_RECEIPT')
    def test_delivery_missing(self): self.assertEqual(verify_delivery(self.slot,report(self.slot),None,self.slot.deadline)['delivery_status'],'MISSING')
    def test_watchdog(self):
        self.assertEqual(watchdog(self.slot,CAL,now=self.slot.deadline,start=None,delivery=None),'SCHEDULER_EXCEPTION_REQUIRED')
        self.assertEqual(watchdog(self.slot,CAL,now=self.slot.deadline,start=self.args['start'],delivery=None),'DELIVERY_EXCEPTION_REQUIRED')
    def test_twelve_deliveries(self):
        days=tuple(D+timedelta(days=i) for i in range(3));out=[]
        for d in days:
            for c in SLOTS:
                slot=Slot(d,c);r=report(slot);out.append(verify_delivery(slot,r,receipt(slot,r),slot.deadline))
        self.assertTrue(verify_three_days(CAL,days,tuple(out))['synthetic_delivery_target_met'])
        self.assertFalse(verify_three_days(CAL,days,tuple(out[:-1]))['synthetic_delivery_target_met'])
        with self.assertRaisesRegex(ValueError,'INVALID_DELIVERY_SET'): verify_three_days(CAL,days,tuple(out+[out[0]]))

if __name__=='__main__': unittest.main()
