"""Exercise existing adapters with mocked transport and original fixture bytes."""
import copy
from datetime import date, datetime, timezone
import hashlib
import json
import unittest
from unittest.mock import patch, MagicMock

from src.sources import twse, tpex
from src.report_first_source_adapter import normalize_adapter_capture
from src.report_first_candidate import Slot
from src.report_first_bridge import independent_eod_handoff
from scripts.build_phase2_production_source import build_phase2_adapter_report_inputs

DAY = "2026-12-01"
PERIOD = "202612"


def bytes_of(value):
    return json.dumps(value, ensure_ascii=False).encode()


def capture(response, body):
    return {"response":response,"raw_body":body,"http_status":200,
            "final_url":response["endpoint"],"response_bytes":len(body),
            "retrieved_at":response["retrieval_timestamp"],"fallback_used":False}


def daily(market):
    symbol = "Code" if market == "TWSE" else "SecuritiesCompanyCode"
    payload = [{symbol:"2330" if market=="TWSE" else "6488", "Date":"1151201",
               "OpeningPrice":"100","HighestPrice":"110","LowestPrice":"95",
               "ClosingPrice":"105","TradeVolume":"1000","TradeValue":"105000"}]
    body = bytes_of(payload)
    h = hashlib.sha256(body).hexdigest()
    if market == "TWSE":
        with patch.object(twse,"fetch_json",return_value=(payload,h)) as transport:
            response = twse.TWSEAdapter().fetch_daily()
    else:
        with patch.object(tpex,"_resilient_tpex_current_daily_json",
                          return_value={"payload":payload,"body_sha256":h,"diagnostics":{}}) as transport:
            response = tpex.TPExAdapter().fetch_daily()
    transport.assert_called_once()
    return capture(response,body)


def benchmark(market):
    payload = {"stat":"OK","title":"發行量加權股價指數" if market=="TWSE" else "櫃買指數",
               "fields":["日期","收盤指數"],"data":[["115/11/30","111.11"],["115/12/01","222.22"]]}
    body = bytes_of(payload)
    h = hashlib.sha256(body).hexdigest()
    if market=="TWSE":
        response_mock = MagicMock()
        response_mock.__enter__.return_value.read.return_value = body
        response_mock.__enter__.return_value.status = 200
        response_mock.__enter__.return_value.headers = {"Content-Type":"application/json"}
        with patch.object(twse,"urlopen",return_value=response_mock) as transport:
            response = twse.TWSEAdapter().fetch_historical_benchmark(PERIOD)
    else:
        with patch.object(tpex,"_resilient_json",return_value=(payload,h,{"http_status":200})) as transport:
            response = tpex.TPExAdapter().fetch_historical_benchmark(PERIOD)
    transport.assert_called_once()
    return capture(response,body)


class AdapterReplayTests(unittest.TestCase):
    def setUp(self):
        self.captures = {domain+":"+market: loader(market)
                         for domain,loader in (("market_daily",daily),("benchmark",benchmark))
                         for market in ("TWSE","TPEX")}
        self.now = datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
        self.calendar = bytes_of({"version":"fixture","markets":{
            m:{"covered_from":DAY,"covered_through":DAY,"days":{DAY:"OPEN"}}
            for m in ("TWSE","TPEX")}})

    def run_inputs(self, **kw):
        args = dict(trading_date=DAY,cadence="19:30",evaluated_at=self.now,
                    calendar_raw=self.calendar,calendar_pin=hashlib.sha256(self.calendar).hexdigest(),
                    universe_raw=None,universe_pin=None,captures=self.captures,synthetic=True)
        args.update(kw)
        return build_phase2_adapter_report_inputs(**args)

    def mutate_body(self,key,edit):
        cap=self.captures[key]
        payload=copy.deepcopy(cap["response"]["raw_payload"])
        edit(payload)
        raw=bytes_of(payload)
        cap["response"]["raw_payload"]=payload
        cap["response"]["content_hash"]=hashlib.sha256(raw).hexdigest()
        cap["raw_body"]=raw
        cap["response_bytes"]=len(raw)

    def test_real_adapter_methods_fixture_replay_without_catalogue(self):
        r=self.run_inputs()
        self.assertEqual(r["observation_count"],4)
        self.assertEqual(r["gates"]["universe"]["status"],"NOT_RUN")
        handoff=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),r,synthetic=True)
        rows=handoff["sections"][0]["observations"]
        self.assertEqual(len(rows),4)
        self.assertEqual(next(x for x in rows if x["dataset_source"]=="benchmark:TWSE")["close"],222.22)
        self.assertEqual(rows[0]["observation_role"],"RETRIEVAL_OBSERVATION_ONLY")
        self.assertEqual(len(rows[0]["raw_body_sha256"]),64)
        self.assertFalse(handoff["state_write_authorized"])

    def test_raw_hash_mismatch_isolated(self):
        self.captures["market_daily:TWSE"]["raw_body"]+=b" "
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_payload_mismatch_isolated(self):
        self.captures["market_daily:TWSE"]["response"]["raw_payload"][0]["ClosingPrice"]="999"
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_missing_raw_date_never_filled(self):
        self.mutate_body("market_daily:TWSE",lambda p:p[0].pop("Date"))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_stale_daily_date(self):
        self.mutate_body("market_daily:TPEX",lambda p:p[0].update(Date="1151130"))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_conflicting_raw_date(self):
        self.mutate_body("market_daily:TPEX",lambda p:p[0].update(trading_date="2026-11-30"))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_missing_actual_turnover_no_proxy(self):
        self.mutate_body("market_daily:TPEX",lambda p:p[0].pop("TradeValue"))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_unadmitted_endpoint(self):
        self.captures["benchmark:TWSE"]["response"]["endpoint"]="https://example.invalid/"
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_receipt_incomplete(self):
        self.captures["market_daily:TWSE"].pop("http_status")
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_benchmark_duplicate_target(self):
        self.mutate_body("benchmark:TWSE",lambda p:p["data"].append(["115/12/01","333"]))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_benchmark_wrong_title(self):
        self.mutate_body("benchmark:TPEX",lambda p:p.update(title="OTHER"))
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_benchmark_wrong_request_period(self):
        self.captures["benchmark:TPEX"]["response"]["request_params"]["date"]="2026/11/01"
        self.assertEqual(self.run_inputs()["observation_count"],3)

    def test_no_actual_source_execution(self):
        with patch.object(twse.TWSEAdapter,"fetch_daily") as live:
            with self.assertRaisesRegex(ValueError,"OFFLINE_ONLY"):
                self.run_inputs(synthetic=False)
            self.run_inputs()
            live.assert_not_called()

    def test_no_calendar_no_numbers(self):
        r=self.run_inputs(calendar_raw=None,calendar_pin=None)
        handoff=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),r,synthetic=True)
        self.assertEqual(handoff["report_status"],"DATA_UNAVAILABLE")
