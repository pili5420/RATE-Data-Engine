"""Actual report-entrypoint isolation and independent synthetic packet validation."""
import copy
from datetime import date
import hashlib
import json
import unittest
from unittest.mock import patch, Mock
from scripts import build_phase2_production_source as builder
from src.report_first_candidate import Slot
from src.report_first_bridge import independent_eod_handoff
from src.report_first_independent_eod import KEYS

DAY = "2026-12-01"
NOW = "2026-12-01T11:35:00Z"


def fixtures():
    out = {"calendar": {"version":"fixture-v1","markets":{
        m:{"covered_from":DAY,"covered_through":DAY,"days":{DAY:"OPEN"}}
        for m in ("TWSE","TPEX")}},
        "universe": {"version":"fixture-v1","markets":{}}}
    for market, index in (("TWSE","TAIEX"),("TPEX","TPEX")):
        for domain in ("market_daily","benchmark"):
            key=domain+":"+market
            row={"dataset_source":key,"effective_date":DAY,"observed_at":"2026-12-01T11:30:00Z",
                 "retrieved_at":"2026-12-01T11:31:00Z","fallback_used":False}
            if domain=="market_daily":
                row["rows"]=[{"market":market,"symbol":"FIXTURE","trade_date":DAY,
                              "open":10,"high":12,"low":9,"close":11,"volume":100,"turnover":1100}]
            else:
                row.update(index_id=index, close=123.45)
            out[key]=row
    return out


class IndependentEodTests(unittest.TestCase):
    def setUp(self):
        self.objects=fixtures()

    def call(self, *, failure=None, missing=None, tampered=None, **kwargs):
        raw={k:json.dumps(v,sort_keys=True).encode() for k,v in self.objects.items()}
        pins={k:hashlib.sha256(v).hexdigest() for k,v in raw.items()}
        if tampered:
            raw[tampered]+=b" "
        loaders={k:Mock(return_value=v) for k,v in raw.items() if k!=missing}
        if failure:
            loaders[failure].side_effect=RuntimeError("STALE_OR_FUTURE_CATALOGUE")
        args=dict(trading_date=DAY,cadence="19:30",evaluated_at=NOW,loaders=loaders,pins=pins,synthetic=True)
        args.update(kwargs)
        with patch.object(builder,"materialize_full_market") as materialize, \
             patch.object(builder,"latest_predecessor") as predecessor, \
             patch.object(builder,"prepare_bundle_state") as state:
            result=builder.build_phase2_report_inputs(**args)
        materialize.assert_not_called()
        predecessor.assert_not_called()
        state.assert_not_called()
        for loader in loaders.values():
            loader.assert_called_once_with()
        return result

    def test_catalogue_failure_does_not_block_four_market_inputs(self):
        result=self.call(failure="universe")
        self.assertEqual(result["gates"]["universe"]["status"],"BLOCKED")
        self.assertEqual(result["observation_count"],4)
        self.assertFalse(result["ranking_authorized"])
        self.assertEqual(result["production_admission"],"BLOCKED")

    def test_one_market_failure_does_not_block_others(self):
        result=self.call(failure="market_daily:TWSE")
        self.assertEqual(result["observation_count"],3)

    def test_calendar_failure_does_not_stop_read_only_fixture_collection(self):
        result=self.call(failure="calendar")
        self.assertEqual(result["observation_count"],4)
        handoff=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),result,synthetic=True)
        self.assertEqual(handoff["report_status"],"DATA_UNAVAILABLE")

    def test_missing_source_is_not_run(self):
        result=self.call(missing="benchmark:TPEX")
        self.assertEqual(result["observation_count"],3)
        self.assertEqual(next(x for x in result["datasets"] if x["dataset_source"]=="benchmark:TPEX")["status"],"NOT_RUN")

    def test_stale_market_date_is_not_promoted(self):
        self.objects["market_daily:TWSE"]["effective_date"]="2026-11-30"
        self.assertEqual(self.call()["observation_count"],3)

    def test_missing_row_date_cannot_be_inferred(self):
        del self.objects["market_daily:TWSE"]["rows"][0]["trade_date"]
        self.assertEqual(self.call()["observation_count"],3)

    def test_invalid_ohlc_isolated(self):
        self.objects["market_daily:TWSE"]["rows"][0]["low"]=100
        self.assertEqual(self.call()["observation_count"],3)

    def test_duplicate_symbol_isolated(self):
        rows=self.objects["market_daily:TPEX"]["rows"]
        rows.append(copy.deepcopy(rows[0]))
        self.assertEqual(self.call()["observation_count"],3)

    def test_wrong_index_isolated(self):
        self.objects["benchmark:TWSE"]["index_id"]="OTHER"
        self.assertEqual(self.call()["observation_count"],3)

    def test_future_retrieval_isolated(self):
        self.objects["benchmark:TWSE"]["retrieved_at"]="2026-12-01T12:00:00Z"
        self.assertEqual(self.call()["observation_count"],3)

    def test_raw_pin_mismatch_isolated(self):
        self.assertEqual(self.call(tampered="market_daily:TWSE")["observation_count"],3)

    def test_daily_age_exact_boundary(self):
        obj=self.objects["market_daily:TWSE"]
        obj["observed_at"]=obj["retrieved_at"]="2026-12-01T08:35:00Z"
        self.assertEqual(self.call()["observation_count"],4)
        obj["observed_at"]=obj["retrieved_at"]="2026-12-01T08:34:59Z"
        self.assertEqual(self.call()["observation_count"],3)

    def test_remaining_domains_never_claim_available(self):
        result=self.call()
        self.assertEqual(len(result["datasets"]),10)
        self.assertEqual(sum(x["status"]=="NOT_RUN" for x in result["datasets"]),6)

    def test_report_has_values_not_just_failure_codes(self):
        result=self.call(failure="universe")
        report=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),result,synthetic=True)
        self.assertEqual(len(report["sections"]),10)
        self.assertEqual(report["report_status"],"DEGRADED")
        rows=report["sections"][0]["observations"]
        self.assertEqual(len(rows),4)
        self.assertEqual(next(x for x in rows if x["dataset_source"]=="benchmark:TWSE")["close"],123.45)
        self.assertEqual(report["section_completeness"]["formal_available"],0)
        self.assertEqual(report["production_credit"],0)

    def test_forged_production_admission_rejected(self):
        result=self.call()
        result["production_admission"]="PASS"
        with self.assertRaisesRegex(ValueError,"REPORT_INPUT_BINDING_INVALID"):
            independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),result,synthetic=True)

    def test_wrong_cadence_and_live_rejected_before_loaders(self):
        loader=Mock()
        for cadence,synthetic in (("12:00",True),("19:30",False)):
            with self.assertRaises(ValueError):
                builder.build_phase2_report_inputs(trading_date=DAY,cadence=cadence,evaluated_at=NOW,
                    loaders={"calendar":loader},pins={"calendar":"0"*64},synthetic=synthetic)
        loader.assert_not_called()
