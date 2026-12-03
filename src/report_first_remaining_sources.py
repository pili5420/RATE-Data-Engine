"""Six independent report-domain capture replay adapters, never live authority.

Uses existing institutional parsers and published source contracts. Revenue
and metadata observations deliberately do not satisfy fundamental or trading
status gates. No network, no history writes, no inferred full-market coverage.
"""
import hashlib
import json
import math
import re
from collections.abc import Mapping
from src.report_first_source_adapter import replay_adapter_inputs, normalize_adapter_capture
from src.report_first_independent_eod import PAIRS, need, validate_observation
from src.report_first_phase2_diagnostics import utc_text
from src.report_first_three_gates import day, TAIPEI
from src.institutional_history import normalize_t86_response, normalize_tpex_daily_response, _tpex_daily_schema
from src.sources.tpex import TPExAdapter, INSTITUTIONAL_DAILY_OFFICIAL_PAGE
from src.sources.fundamental_history import normalize_revenue_period
from scripts.build_production_source_bundle_from_official import _rows, _normalize_source_date, _number

EXTRA = ("institutional:TWSE", "institutional:TPEX", "large_holder:TDCC",
         "fundamental:MOPS", "trading_metadata:TWSE", "trading_metadata:TPEX")
SCOPE = {
    "institutional:TWSE": "MATCHED_DAILY_ROWS_ONLY",
    "institutional:TPEX": "MATCHED_DAILY_ROWS_ONLY",
    "large_holder:TDCC": "OBSERVED_HOLDER_PERIOD_ONLY",
    "fundamental:MOPS": "MONTHLY_REVENUE_ONLY_EPS_UNVERIFIED",
    "trading_metadata:TWSE": "ISSUER_METADATA_ONLY_TRADING_STATUS_UNVERIFIED",
    "trading_metadata:TPEX": "DAILY_QUOTE_METADATA_ONLY_TRADING_STATUS_UNVERIFIED",
}


def finite(value):
    n = _number(value)
    need(math.isfinite(n), "NUMBER_INVALID")
    return n


def pick(row, *keys):
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    raise ValueError("EXPLICIT_FIELD_MISSING")


def explicit_day(row, *keys):
    values = [row[k] for k in keys if row.get(k) not in (None, "")]
    need(bool(values), "SOURCE_DATE_MISSING")
    dates = {day(_normalize_source_date(v)).isoformat() for v in values}
    need(len(dates) == 1, "SOURCE_DATE_CONFLICT")
    return dates.pop()


def verified_capture(capture, endpoint, provider, domain, target, evaluated_at):
    need(isinstance(capture, Mapping), "CAPTURE_MISSING")
    response, raw = capture.get("response"), capture.get("raw_body")
    need(isinstance(response, Mapping) and type(raw) is bytes and bool(raw), "RAW_BYTES_MISSING")
    digest = hashlib.sha256(raw).hexdigest()
    need(response.get("content_hash") == digest, "RAW_HASH_MISMATCH")
    payload = json.loads(raw.decode("utf-8-sig"))
    need(payload == response.get("raw_payload"), "RAW_PAYLOAD_MISMATCH")
    need(response.get("endpoint") == endpoint and response.get("provider") == provider
         and response.get("domain") == domain and response.get("source_type") == "OFFICIAL_PRIMARY",
         "SOURCE_IDENTITY_INVALID")
    need(capture.get("http_status") == 200 and capture.get("final_url") == endpoint
         and capture.get("response_bytes") == len(raw) and capture.get("fallback_used") is False,
         "TRANSPORT_RECEIPT_INVALID")
    retrieved = response.get("retrieval_timestamp")
    when = utc_text(retrieved)
    need(retrieved == capture.get("retrieved_at") and when <= utc_text(evaluated_at),
         "RETRIEVAL_RECEIPT_INVALID")
    need(when.astimezone(TAIPEI).date() >= day(target), "RETRIEVAL_BEFORE_TARGET")
    return response, payload, {"endpoint": endpoint, "raw_body_sha256": digest,
                               "retrieved_at": retrieved, "response_bytes": len(raw)}


def institutions(market, capture, daily_capture, target, evaluated_at):
    # Existing parsers require stock close/turnover; use only independently
    # validated matching daily rows, not a fabricated stock or catalogue.
    raw = normalize_adapter_capture("market_daily:"+market, daily_capture, target, evaluated_at)
    validate_observation("market_daily:"+market, raw, hashlib.sha256(raw).hexdigest(),
                         target, utc_text(evaluated_at))
    daily = json.loads(raw)
    stock = {r["symbol"]: [r] for r in daily["rows"]}
    if market == "TWSE":
        endpoint = "https://www.twse.com.tw/rwd/zh/fund/T86?date="+target.replace("-","")+"&selectType=ALLBUT0999&response=json"
        response,payload,receipt = verified_capture(capture, endpoint, "TWSE Official OpenAPI",
                                                   "institutional_listed", target, evaluated_at)
        rows = _rows(payload)
        symbols = {str(r.get("證券代號") or r.get("symbol") or "").strip() for r in rows}
        selected = sorted(symbols & set(stock))
        need(bool(selected), "MATCHED_DAILY_ROWS_MISSING")
        parsed = normalize_t86_response(response, target, stock, selected)
    else:
        endpoint = "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade"
        response,payload,receipt = verified_capture(capture, endpoint, "TPEx Official OpenAPI",
                                                   "institutional_history_daily", target, evaluated_at)
        d = day(target)
        need(response.get("request_method") == "POST" and response.get("request_params") ==
             {"type":"Daily","sect":"EW","date":f"{d.year-1911:03d}/{d.month:02d}/{d.day:02d}",
              "id":"","response":"json"}, "INSTITUTIONAL_REQUEST_DATE_INVALID")
        schema = capture.get("schema_body")
        diagnostics = response.get("diagnostics", {})
        need(type(schema) is bytes and bool(schema)
             and hashlib.sha256(schema).hexdigest() == diagnostics.get("semantic_schema_sha256")
             and diagnostics.get("semantic_schema_source") == INSTITUTIONAL_DAILY_OFFICIAL_PAGE
             and diagnostics.get("semantic_schema_status") == "PASS"
             and diagnostics.get("semantic_schema_http_status") == 200
             and diagnostics.get("semantic_schema_response_bytes") == len(schema),
             "SEMANTIC_HEADER_ORIGINAL_BYTES_REQUIRED")
        table = payload["tables"][0] if isinstance(payload.get("tables"), list) and payload["tables"] else payload
        fields = table.get("fields") or payload.get("fields")
        need(TPExAdapter()._parse_institutional_header_template(schema.decode("utf-8-sig"), fields)
             == diagnostics.get("semantic_field_names"), "SEMANTIC_HEADER_MISMATCH")
        _,_,rows,_ = _tpex_daily_schema(response)
        selected = sorted({str(r.get("代號") or r.get("證券代號") or r.get("symbol") or "").strip()
                           for r in rows} & set(stock))
        need(bool(selected), "MATCHED_DAILY_ROWS_MISSING")
        parsed = normalize_tpex_daily_response(response, target, stock, selected)["records"]
        receipt["schema_sha256"] = hashlib.sha256(schema).hexdigest()
    return {"effective_date":target, "observed_row_count":len(parsed),
            "matched_foreign_net_shares":sum(v["foreign_net_shares"] for v in parsed.values()),
            "matched_investment_trust_net_shares":sum(v["investment_trust_net_shares"] for v in parsed.values()),
            "receipts":[receipt]}


def holders(capture, target, evaluated_at):
    _,payload,receipt = verified_capture(capture,"https://openapi.tdcc.com.tw/v1/opendata/1-5",
                                         "TDCC Official OpenAPI","large_holder",target,evaluated_at)
    rows = _rows(payload)
    need(bool(rows), "TDCC_ROWS_MISSING")
    periods, groups = set(), {}
    for row in rows:
        period = explicit_day(row,"資料日期","effective_date","period_end")
        need(period <= target, "TDCC_FUTURE_PERIOD")
        periods.add(period)
        symbol = str(pick(row,"證券代號","symbol","stock_code")).strip()
        tier = int(str(pick(row,"持股分級","holding_range")))
        need(bool(symbol) and 1 <= tier <= 17, "TDCC_TIER_INVALID")
        if tier in (16,17):
            continue
        pct = finite(pick(row,"占集保庫存數比例%","holder_percentage","percentage"))
        need(0 <= pct <= 100, "TDCC_PERCENT_INVALID")
        bucket = groups.setdefault(symbol,{})
        need(tier not in bucket, "TDCC_DUPLICATE_TIER")
        bucket[tier] = pct
    need(len(periods)==1 and bool(groups) and all(set(v)==set(range(1,16)) for v in groups.values()),
         "TDCC_PERIOD_OR_TIER_COVERAGE_INVALID")
    large = [sum(v[t] for t in range(12,16)) for v in groups.values()]
    need(all(v<=100 for v in large), "TDCC_LARGE_HOLDER_INVALID")
    return {"effective_date":next(iter(periods)), "observed_row_count":len(groups),
            "observed_mean_large_holder_pct":sum(large)/len(large),
            "latest_published_period_verified":False, "receipts":[receipt]}


def revenue(captures, target, evaluated_at):
    need(isinstance(captures, Mapping) and set(captures)=={"TWSE","TPEX"}, "MOPS_BOTH_MARKETS_REQUIRED")
    counts, periods, publication_dates, receipts = {}, set(), set(), []
    for market in ("TWSE","TPEX"):
        endpoint = ("https://openapi.twse.com.tw/v1/opendata/t187ap05_L" if market=="TWSE"
                    else "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O")
        _,payload,receipt = verified_capture(captures[market],endpoint,
            "TWSE Official OpenAPI" if market=="TWSE" else "TPEx/MOPS Official OpenAPI",
            "fundamental_revenue",target,evaluated_at)
        rows = _rows(payload)
        seen=set()
        need(bool(rows),"REVENUE_ROWS_MISSING")
        for row in rows:
            symbol=str(pick(row,"公司代號","symbol")).strip()
            need(bool(symbol) and symbol not in seen,"REVENUE_DUPLICATE_SYMBOL")
            seen.add(symbol)
            period=normalize_revenue_period(pick(row,"資料年月","revenue_period"))
            published=explicit_day(row,"出表日期","publication_date","official_disclosure_date")
            need(period < published[:7] and published <= target,"REVENUE_PERIOD_OR_PUBLICATION_INVALID")
            # An explicit YoY field only. Do not calculate or infer absent EPS.
            finite(pick(row,"營業收入-去年同月增減(%)","revenue_yoy"))
            periods.add(period)
            publication_dates.add(published)
        counts[market]=len(seen)
        receipts.append(receipt)
    need(len(periods)==1,"REVENUE_PERIOD_MISMATCH")
    return {"effective_date":max(publication_dates),"revenue_period":next(iter(periods)),
            "observed_row_count":sum(counts.values()),"market_counts":counts,
            "latest_published_period_verified":False,"eps_verified":False,"receipts":receipts}


def metadata(market,capture,target,evaluated_at):
    if market=="TWSE":
        _,payload,receipt=verified_capture(capture,"https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
            "TWSE Official OpenAPI","trading_metadata",target,evaluated_at)
    else:
        _,payload,receipt=verified_capture(capture,"https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
            "TPEx Official OpenAPI","market_daily",target,evaluated_at)
    rows=_rows(payload)
    need(bool(rows),"METADATA_ROWS_MISSING")
    seen=set()
    for row in rows:
        symbol=str(pick(row,"公司代號","SecuritiesCompanyCode","symbol")).strip()
        need(bool(symbol) and symbol not in seen,"METADATA_DUPLICATE_SYMBOL")
        seen.add(symbol)
        observed=explicit_day(row,"出表日期","資料日期","Date","publication_date","trade_date","trading_date")
        need(observed==target,"METADATA_DATE_MISMATCH")
    return {"effective_date":target,"observed_row_count":len(seen),
            "current_trading_status_verified":False,"receipts":[receipt]}


def replay_all_sources(*, trading_date, evaluated_at, calendar_raw, calendar_pin,
                       universe_raw, universe_pin, captures, synthetic):
    need(synthetic is True,"OFFLINE_ONLY")
    need(isinstance(captures,Mapping) and set(captures)<=set(PAIRS+EXTRA),"ADAPTER_REGISTRY_INVALID")
    result=replay_adapter_inputs(trading_date=trading_date,evaluated_at=evaluated_at,
        calendar_raw=calendar_raw,calendar_pin=calendar_pin,universe_raw=universe_raw,
        universe_pin=universe_pin,captures={k:v for k,v in captures.items() if k in PAIRS},synthetic=True)
    for row in result["datasets"]:
        key=row["dataset_source"]
        if key not in EXTRA or key not in captures:
            continue
        try:
            if key.startswith("institutional:"):
                market=key.split(":")[1]
                values=institutions(market,captures[key],captures.get("market_daily:"+market),
                                    trading_date,evaluated_at)
            elif key=="large_holder:TDCC":
                values=holders(captures[key],trading_date,evaluated_at)
            elif key=="fundamental:MOPS":
                values=revenue(captures[key],trading_date,evaluated_at)
            else:
                values=metadata(key.split(":")[1],captures[key],trading_date,evaluated_at)
            row.clear()
            row.update(dataset_source=key,status="PASS_OFFLINE_FIXTURE",official_authority="UNVERIFIED",
                       coverage=SCOPE[key],**values)
        except (ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError):
            row.update(status="BLOCKED",reason="SOURCE_CAPTURE_OR_DEPENDENCY_INVALID")
    result["observation_count"]=sum(r["status"]=="PASS_OFFLINE_FIXTURE" for r in result["datasets"])
    result["source_scope"]="TEN_PAIR_OFFLINE_REPLAY"
    return result


def project_remaining(result,target):
    """Only report-safe observations, never formal availability or decision signals."""
    need(result.get("source_scope")=="TEN_PAIR_OFFLINE_REPLAY","SOURCE_SCOPE_INVALID")
    if result.get("gates",{}).get("calendar",{}).get("status")!="PASS_OFFLINE_FIXTURE":
        return []
    output=[]
    for row in result["datasets"]:
        key=row["dataset_source"]
        if key not in EXTRA or row.get("status")!="PASS_OFFLINE_FIXTURE":
            continue
        need(row.get("official_authority")=="UNVERIFIED" and row.get("coverage")==SCOPE[key]
             and day(row["effective_date"])<=day(target),"REPORT_SOURCE_BINDING_INVALID")
        count=row.get("observed_row_count")
        need(type(count) is int and count>0,"REPORT_COUNT_INVALID")
        item={"dataset_source":key,"effective_date":row["effective_date"],"observed_row_count":count,
              "coverage":SCOPE[key],"official_authority":"UNVERIFIED"}
        for field in ("matched_foreign_net_shares","matched_investment_trust_net_shares",
                      "observed_mean_large_holder_pct"):
            if field in row:
                item[field]=finite(row[field])
        if key=="fundamental:MOPS":
            item["revenue_period"]=normalize_revenue_period(row["revenue_period"])
            item["eps_verified"]=False
        if key.startswith("trading_metadata:"):
            item["current_trading_status_verified"]=False
        if key in ("large_holder:TDCC","fundamental:MOPS"):
            item["latest_published_period_verified"]=False
        item["receipts"]=[{k:r[k] for k in ("endpoint","raw_body_sha256","retrieved_at","response_bytes")}
                          for r in row["receipts"]]
        output.append(item)
    return output
