"""Offline replay of existing official adapter responses.

No fetch calls here. Original bytes must be supplied by an authorized evidence
owner; an adapter's digest alone cannot substitute for those bytes. All outputs
remain synthetic/unverified and must not be used for live market decisions.
"""
from collections.abc import Mapping
from datetime import date
import hashlib
import json
import math

from src.report_first_independent_eod import PAIRS, INDEX, need, collect_independent_eod
from src.report_first_phase2_diagnostics import utc_text
from src.report_first_three_gates import day
from src.sources.twse import TWSEAdapter
from src.sources.tpex import TPExAdapter
from scripts.build_production_source_bundle_from_official import (
    _rows, _normalize_source_date, _raw_market_row, _number,
)


def endpoints(key, target):
    month = target[:7].replace("-", "")
    return {
        "market_daily:TWSE": {"https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"},
        "market_daily:TPEX": {"https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"},
        "benchmark:TWSE": {
            "https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date="+month+"01&response=json",
        },
        "benchmark:TPEX": {"https://www.tpex.org.tw/www/zh-tw/indexInfo/inx"},
    }[key]


def explicit_date(row):
    values = [row[k] for k in ("trade_date", "trading_date", "Date", "日期")
              if k in row and row[k] is not None]
    need(bool(values), "RAW_DATE_MISSING")
    dates = {day(_normalize_source_date(v)).isoformat() for v in values}
    need(len(dates) == 1, "RAW_DATE_CONFLICT")
    return dates.pop()


def normalize_adapter_capture(key, capture, target, evaluated_at):
    """Check the original response before normalization; no endpoint invocation."""
    need(key in PAIRS and isinstance(capture, Mapping), "ADAPTER_INPUT_INVALID")
    day(target)
    domain, market = key.split(":")
    response, body = capture.get("response"), capture.get("raw_body")
    need(isinstance(response, Mapping) and type(body) is bytes and bool(body),
         "ORIGINAL_RESPONSE_BYTES_REQUIRED")
    h = hashlib.sha256(body).hexdigest()
    need(response.get("content_hash") == h, "RAW_BODY_HASH_MISMATCH")
    payload = json.loads(body.decode("utf-8-sig"))
    need(payload == response.get("raw_payload"), "RAW_PAYLOAD_MISMATCH")
    expected_provider = TWSEAdapter.provider if market == "TWSE" else TPExAdapter.provider
    need(response.get("provider") == expected_provider and response.get("source_type") == "OFFICIAL_PRIMARY"
         and response.get("domain") == ("benchmark_history" if domain == "benchmark" else domain),
         "ADAPTER_IDENTITY_MISMATCH")
    endpoint = response.get("endpoint")
    need(endpoint in endpoints(key, target), "ADAPTER_ENDPOINT_NOT_ADMITTED")
    # These checks are fixture evidence only, not authentication of the HTTP issuer.
    need(capture.get("http_status") == 200 and capture.get("final_url") == endpoint
         and capture.get("response_bytes") == len(body)
         and capture.get("fallback_used") is False, "TRANSPORT_RECEIPT_INCOMPLETE")
    retrieved = response.get("retrieval_timestamp")
    need(retrieved == capture.get("retrieved_at"), "RETRIEVAL_RECEIPT_MISMATCH")
    need(utc_text(retrieved) <= utc_text(evaluated_at), "FUTURE_RETRIEVAL")
    if domain == "benchmark" and market == "TWSE":
        need(isinstance(payload, dict) and payload.get("stat") == "OK"
             and isinstance(payload.get("title"), str)
             and ("發行量加權股價指數" in payload["title"] or "TAIEX" in payload["title"]),
             "BENCHMARK_PAYLOAD_IDENTITY_UNVERIFIED")
    if domain == "benchmark" and market == "TPEX":
        need(response.get("benchmark_symbol") == "TPEX"
             and response.get("request_method") == "POST"
             and response.get("request_params") == {
                 "date": target[:7].replace("-", "/")+"/01", "response": "json", "id": ""},
             "BENCHMARK_REQUEST_BINDING_INVALID")
        # Require the raw table title too; adapter-added symbol is not proof alone.
        need(isinstance(payload, dict) and isinstance(payload.get("title"), str)
             and ("櫃買指數" in payload["title"] or "TPEx Index" in payload["title"]),
             "BENCHMARK_PAYLOAD_IDENTITY_UNVERIFIED")
    rows = _rows(payload)
    need(bool(rows), "RAW_ROWS_MISSING")
    packet = {"dataset_source": key, "effective_date": target, "fallback_used": False,
              "observed_at": retrieved, "retrieved_at": retrieved,
              "observation_role": "RETRIEVAL_OBSERVATION_ONLY",
              "adapter_endpoint": endpoint, "raw_body_sha256": h, "raw_response_bytes": len(body)}
    if domain == "market_daily":
        normalized = []
        for row in rows:
            need(explicit_date(row) == target, "RAW_TRADING_DATE_MISMATCH")
            need(any(row.get(k) is not None for k in (
                "turnover", "TradeValue", "TradingValue", "TransactionAmount", "成交金額")),
                 "RAW_TURNOVER_MISSING")
            item = _raw_market_row(row, source=market, trading_date=target)
            normalized.append({**item, "market": market})
        packet["rows"] = normalized
    else:
        selected = [row for row in rows if explicit_date(row) == target]
        need(len(selected) == 1, "BENCHMARK_DATE_MISSING_OR_DUPLICATE")
        row = selected[0]
        close = row.get("close", row.get("ClosingIndex", row.get("收盤指數", row.get("收盤價"))))
        value = _number(close)
        need(math.isfinite(value) and value > 0, "BENCHMARK_CLOSE_INVALID")
        packet.update(index_id=INDEX[market], close=value)
    return json.dumps(packet, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")


def replay_adapter_inputs(*, trading_date, evaluated_at, calendar_raw, calendar_pin,
                          universe_raw, universe_pin, captures, synthetic):
    need(synthetic is True, "OFFLINE_ONLY")
    need(isinstance(captures, Mapping) and set(captures) <= set(PAIRS), "ADAPTER_REGISTRY_INVALID")
    loaders = {}
    pins = {}
    rejected = []
    for key, raw, pin in (("calendar", calendar_raw, calendar_pin), ("universe", universe_raw, universe_pin)):
        if raw is not None and pin is not None:
            loaders[key] = lambda raw=raw: raw
            pins[key] = pin
    for key, capture in captures.items():
        try:
            raw = normalize_adapter_capture(key, capture, trading_date, evaluated_at)
        except (ValueError, RuntimeError, TypeError, KeyError, AttributeError, OverflowError):
            rejected.append(key)
            continue
        loaders[key] = lambda raw=raw: raw
        pins[key] = hashlib.sha256(raw).hexdigest()
    result = collect_independent_eod(trading_date=trading_date, evaluated_at=evaluated_at,
                                    loaders=loaders, pins=pins, synthetic=True)
    for row in result["datasets"]:
        if row["dataset_source"] in rejected:
            row.update(status="BLOCKED", reason="ADAPTER_CAPTURE_VALIDATION_FAILED")
    result["adapter_replay_scope"] = "OFFLINE_ORIGINAL_RESPONSE_FIXTURE_ONLY"
    return result
