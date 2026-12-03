"""Ten source replay tests using synthetic original response bytes."""
from datetime import date
import copy
import hashlib
import unittest
from unittest.mock import patch
from src.report_first_candidate import Slot
from src.report_first_bridge import independent_eod_handoff
from src.report_first_remaining_sources import replay_all_sources
from tests.test_report_first_source_adapter import daily, benchmark, capture, bytes_of, DAY
from src.sources.base import provenance
from src.sources import tdcc, fundamental
from datetime import datetime, timezone


def make_capture(domain,provider,endpoint,payload,**kwargs):
    body=bytes_of(payload)
    response=provenance(domain,provider,endpoint,hashlib.sha256(body).hexdigest(),payload)
    response.update(kwargs)
    return capture(response,body)


def revenue_capture(market):
    payload=[{"公司代號":"2330" if market=="TWSE" else "6488","資料年月":"11511",
              "出表日期":"1151201","營業收入-去年同月增減(%)":"5.5"}]
    body=bytes_of(payload)
    with patch.object(fundamental,"fetch_json",return_value=(payload,hashlib.sha256(body).hexdigest())):
        a=fundamental.FundamentalAdapter()
        r=a.fetch_monthly_revenue() if market=="TWSE" else a.fetch_otc_monthly_revenue()
    return capture(r,body)


class RemainingTests(unittest.TestCase):
    def setUp(self):
        self.captures={d+":"+m:fn(m) for d,fn in (("market_daily",daily),("benchmark",benchmark))
                       for m in ("TWSE","TPEX")}
        fields=["證券代號","外陸資買進股數(不含外資自營商)","外陸資賣出股數(不含外資自營商)",
                "外陸資買賣超股數(不含外資自營商)","投信買進股數","投信賣出股數","投信買賣超股數"]
        payload={"date":DAY.replace("-",""),"fields":fields,"data":[["2330","12","5","7","9","4","5"]]}
        self.captures["institutional:TWSE"]=make_capture("institutional_listed","TWSE Official OpenAPI",
            "https://www.twse.com.tw/rwd/zh/fund/T86?date=20261201&selectType=ALLBUT0999&response=json",
            payload,diagnostics={"http_status":200})
        leaves=["買進股數","賣出股數","買賣超股數"]
        groups=["外資及陸資(不含外資自營商)","投信"]
        schema=('<template id="theads"><thead><tr><th rowspan="2">代號</th>'+
                ''.join('<th colspan="3">'+g+'</th>' for g in groups)+'</tr><tr>'+
                ''.join('<th>'+s+'</th>' for s in leaves*2)+'</tr></thead></template>').encode()
        payload={"date":"115/12/01","fields":["代號"]+leaves*2,"data":[["6488","12","5","7","9","4","5"]]}
        self.captures["institutional:TPEX"]=make_capture("institutional_history_daily","TPEx Official OpenAPI",
            "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade",payload,request_method="POST",
            request_params={"type":"Daily","sect":"EW","date":"115/12/01","id":"","response":"json"},
            diagnostics={"http_status":200,"semantic_field_names":["代號"]+[g+"."+l for g in groups for l in leaves],
                "semantic_schema_sha256":hashlib.sha256(schema).hexdigest(),"semantic_schema_response_bytes":len(schema),
                "semantic_schema_http_status":200,"semantic_schema_status":"PASS",
                "semantic_schema_source":"https://www.tpex.org.tw/zh-tw/mainboard/trading/major-institutional/detail/day.html"})
        self.captures["institutional:TPEX"]["schema_body"]=schema
        payload=[{"證券代號":"2330","資料日期":"20261127","持股分級":str(i),"占集保庫存數比例%":"5"}
                 for i in range(1,16)]
        body=bytes_of(payload)
        with patch.object(tdcc,"fetch_json",return_value=(payload,hashlib.sha256(body).hexdigest())), \
             patch.dict("os.environ",{"TDCC_OPENAPI_BASE":"https://openapi.tdcc.com.tw"}):
            self.captures["large_holder:TDCC"]=capture(tdcc.TDCCAdapter().fetch(),body)
        self.captures["fundamental:MOPS"]={m:revenue_capture(m) for m in ("TWSE","TPEX")}
        self.captures["trading_metadata:TWSE"]=make_capture("trading_metadata","TWSE Official OpenAPI",
            "https://openapi.twse.com.tw/v1/opendata/t187ap03_L",[{"公司代號":"2330","出表日期":"1151201"}])
        self.captures["trading_metadata:TPEX"]=copy.deepcopy(self.captures["market_daily:TPEX"])
        self.calendar=bytes_of({"version":"fixture","markets":{
            m:{"covered_from":DAY,"covered_through":DAY,"days":{DAY:"OPEN"}} for m in ("TWSE","TPEX")}})
        self.now=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")

    def collect(self,**kw):
        args=dict(trading_date=DAY,evaluated_at=self.now,calendar_raw=self.calendar,
                  calendar_pin=hashlib.sha256(self.calendar).hexdigest(),universe_raw=None,
                  universe_pin=None,captures=self.captures,synthetic=True)
        args.update(kw)
        return replay_all_sources(**args)

    def row(self,result,key):
        return next(r for r in result["datasets"] if r["dataset_source"]==key)

    def mutate(self,key,edit,market=None):
        c=self.captures[key] if market is None else self.captures[key][market]
        p=copy.deepcopy(c["response"]["raw_payload"])
        edit(p)
        raw=bytes_of(p)
        c["raw_body"]=raw
        c["response_bytes"]=len(raw)
        c["response"]["content_hash"]=hashlib.sha256(raw).hexdigest()
        c["response"]["raw_payload"]=p

    def test_all_ten_and_report_handoff(self):
        r=self.collect()
        self.assertEqual(r["observation_count"],10)
        self.assertEqual(r["gates"]["universe"]["status"],"NOT_RUN")
        self.assertEqual(self.row(r,"institutional:TWSE")["matched_foreign_net_shares"],7)
        self.assertEqual(self.row(r,"large_holder:TDCC")["observed_mean_large_holder_pct"],20)
        self.assertFalse(self.row(r,"fundamental:MOPS")["eps_verified"])
        report=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),r,synthetic=True)
        self.assertEqual(len(report["sections"][0]["observations"]),10)
        self.assertEqual(report["section_completeness"]["formal_available"],0)
        self.assertFalse(report["state_write_authorized"])

    def test_wrong_institutional_arithmetic(self):
        self.mutate("institutional:TWSE",lambda p:p["data"][0].__setitem__(3,"999"))
        self.assertEqual(self.collect()["observation_count"],9)

    def test_missing_tpex_schema(self):
        self.captures["institutional:TPEX"].pop("schema_body")
        self.assertEqual(self.collect()["observation_count"],9)

    def test_institutional_requires_valid_daily(self):
        self.captures.pop("market_daily:TWSE")
        r=self.collect()
        self.assertEqual(r["observation_count"],8)
        self.assertEqual(self.row(r,"institutional:TWSE")["status"],"BLOCKED")

    def test_tdcc_future_period(self):
        self.mutate("large_holder:TDCC",lambda p:p[0].update(資料日期="20261204"))
        self.assertEqual(self.collect()["observation_count"],9)

    def test_tdcc_missing_tier(self):
        self.mutate("large_holder:TDCC",lambda p:p.pop())
        self.assertEqual(self.collect()["observation_count"],9)

    def test_revenue_missing_market(self):
        self.captures["fundamental:MOPS"].pop("TPEX")
        self.assertEqual(self.collect()["observation_count"],9)

    def test_revenue_future_disclosure(self):
        self.mutate("fundamental:MOPS",lambda p:p[0].update(出表日期="1151202"),market="TWSE")
        self.assertEqual(self.collect()["observation_count"],9)

    def test_metadata_never_claims_active_status(self):
        r=self.collect()
        self.assertFalse(self.row(r,"trading_metadata:TWSE")["current_trading_status_verified"])
        self.assertFalse(self.row(r,"trading_metadata:TPEX")["current_trading_status_verified"])

    def test_metadata_missing_date(self):
        self.mutate("trading_metadata:TWSE",lambda p:p[0].pop("出表日期"))
        self.assertEqual(self.collect()["observation_count"],9)

    def test_no_calendar_no_quantitative_observations(self):
        r=self.collect(calendar_raw=None,calendar_pin=None)
        report=independent_eod_handoff(Slot(date.fromisoformat(DAY),"19:30"),r,synthetic=True)
        self.assertEqual(report["report_status"],"DATA_UNAVAILABLE")

    def test_live_rejected(self):
        with self.assertRaisesRegex(ValueError,"OFFLINE_ONLY"):
            self.collect(synthetic=False)
