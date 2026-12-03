"""Independent 19:30 report-only acquisition candidate.

Explicit injected loaders, never the live default. One invocation per input.
Only offline fixtures are admitted here. A caller cannot elevate fixture pins,
loader output or catalogue-independent observations to Production authority.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import math

from src.report_first_three_gates import trading_date_gate, universe_validity_gate, day
from src.report_first_phase2_diagnostics import utc_text

ARTIFACT = "RATE_REPORT_FIRST_INDEPENDENT_EOD_V1"
MARKETS = ("TWSE", "TPEX")
PAIRS = tuple(f"{domain}:{market}" for domain in ("market_daily", "benchmark") for market in MARKETS)
KEYS = ("calendar", "universe", *PAIRS)
INDEX = {"TWSE": "TAIEX", "TPEX": "TPEX"}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def packet(raw, pin):
    need(type(raw) is bytes and bool(raw), "FIXTURE_BYTES_REQUIRED")
    need(isinstance(pin, str) and hashlib.sha256(raw).hexdigest() == pin, "FIXTURE_PIN_MISMATCH")
    value = json.loads(raw)
    need(isinstance(value, dict), "FIXTURE_OBJECT_REQUIRED")
    return value


def number(value):
    need(type(value) in (int, float) and math.isfinite(value), "INVALID_NUMBER")
    return value


def validate_observation(key, raw, pin, target, now):
    """Validate independent normalized observation packet, not official raw HTTP.
    Explicit effective date required; never substitute the requested date.
    """
    from scripts.publish_production_source_bundle_latest import CADENCE_FRESHNESS_MINUTES
    obj = packet(raw, pin)
    domain, market = key.split(":")
    need(obj.get("dataset_source") == key, "SOURCE_IDENTITY_MISMATCH")
    need(obj.get("fallback_used") is False, "SOURCE_FALLBACK_FORBIDDEN")
    need(day(obj.get("effective_date")) == day(target), "SOURCE_DATE_MISMATCH")
    observed = utc_text(obj.get("observed_at"))
    retrieved = utc_text(obj.get("retrieved_at"))
    # Explicit observation timestamp is separate from effective date and retrieval.
    need(observed <= retrieved <= now, "SOURCE_TIMESTAMP_ORDER_INVALID")
    from src.report_first_three_gates import TAIPEI
    need(observed.astimezone(TAIPEI).date() >= day(target), "SOURCE_OBSERVATION_BEFORE_EFFECTIVE_DATE")
    if domain == "market_daily":
        limit = CADENCE_FRESHNESS_MINUTES["19:30"] * 60
        need((now-retrieved).total_seconds() <= limit, "SOURCE_STALE")
        rows = obj.get("rows")
        need(isinstance(rows, list) and bool(rows), "SOURCE_ROWS_MISSING")
        seen = set()
        for row in rows:
            need(isinstance(row, Mapping) and row.get("market") == market, "SOURCE_MARKET_MISMATCH")
            symbol = row.get("symbol")
            need(isinstance(symbol, str) and bool(symbol.strip()) and symbol not in seen,
                 "SOURCE_DUPLICATE_OR_INVALID_SYMBOL")
            seen.add(symbol)
            need(day(row.get("trade_date")) == day(target), "SOURCE_ROW_DATE_MISMATCH")
            o,h,l,c = (number(row.get(k)) for k in ("open","high","low","close"))
            need(0 < l <= min(o,c) <= max(o,c) <= h, "SOURCE_OHLC_INVALID")
            need(number(row.get("volume")) >= 0 and number(row.get("turnover")) >= 0,
                 "SOURCE_VOLUME_INVALID")
        # Deliberately no full-market aggregate or ranking without eligible universe.
        details = {"observed_row_count": len(seen), "coverage": "OBSERVED_ROWS_ONLY"}
    else:
        need(obj.get("index_id") == INDEX[market], "BENCHMARK_IDENTITY_MISMATCH")
        close = number(obj.get("close"))
        need(close > 0, "BENCHMARK_CLOSE_INVALID")
        details = {"index_id": INDEX[market], "close": close, "coverage": "SINGLE_INDEX_OBSERVATION"}
    for field in ("adapter_endpoint", "raw_body_sha256", "raw_response_bytes", "observation_role"):
        if field in obj:
            details[field] = obj[field]
    return {"dataset_source": key, "status": "PASS_OFFLINE_FIXTURE",
            "effective_date": target, "observed_at": obj["observed_at"],
            "retrieved_at": obj["retrieved_at"], "fixture_sha256": pin,
            "official_authority": "UNVERIFIED", **details}


def blocked(key, reason, status="BLOCKED"):
    return {"dataset_source": key, "status": status, "reason": reason,
            "official_authority": "UNVERIFIED"}


def collect_independent_eod(*, trading_date, evaluated_at, loaders, pins, synthetic):
    """Call registered fixture loaders separately; missing/failing sources do not
    suppress other sources. No state/history writes, network or default loader.
    """
    need(synthetic is True, "OFFLINE_ONLY")
    day(trading_date)
    now = utc_text(evaluated_at)
    need(isinstance(loaders, Mapping) and isinstance(pins, Mapping)
         and set(loaders) <= set(KEYS) and set(pins) <= set(KEYS), "INPUT_REGISTRY_INVALID")
    gates = {}
    datasets = []
    for key in KEYS:
        try:
            if key not in loaders or key not in pins:
                raise ValueError("INPUT_NOT_AVAILABLE")
            need(callable(loaders[key]), "INVALID_LOADER")
            raw = loaders[key]()
            if key == "calendar":
                gates[key] = trading_date_gate(trading_date, raw, pins[key])
            elif key == "universe":
                gates[key] = universe_validity_gate(trading_date, raw, pins[key])
            else:
                datasets.append(validate_observation(key, raw, pins[key], trading_date, now))
        except Exception as exc:
            # Isolate source-local failure. No arbitrary exception strings in report.
            row = blocked(key, "INPUT_NOT_AVAILABLE" if key not in loaders or key not in pins
                          else "INPUT_ACQUISITION_OR_VALIDATION_FAILED",
                          "NOT_RUN" if key not in loaders or key not in pins else "BLOCKED")
            if key in ("calendar", "universe"):
                gates[key] = {"gate": "TRADING_DATE_GATE" if key == "calendar" else "UNIVERSE_VALIDITY_GATE",
                              "status": row["status"], "reason": row["reason"],
                              "official_authority": "UNVERIFIED"}
            else:
                datasets.append(row)
    # The remaining domains need separate authorized acquisition and coverage rules.
    deferred = ["institutional:TWSE", "institutional:TPEX", "large_holder:TDCC",
                "fundamental:MOPS", "trading_metadata:TWSE", "trading_metadata:TPEX"]
    datasets.extend(blocked(k, "DEPENDENT_SOURCE_ADAPTER_NOT_CONNECTED", "NOT_RUN") for k in deferred)
    return {"artifact": ARTIFACT, "trading_date": trading_date, "cadence": "19:30",
            "evaluated_at": evaluated_at, "synthetic": True, "gates": gates,
            "datasets": datasets, "observation_count": sum(r["status"] == "PASS_OFFLINE_FIXTURE" for r in datasets),
            "formal_catalogue_gate": "UNCHANGED", "official_authority": "UNVERIFIED",
            "production_admission": "BLOCKED", "state_write_authorized": False,
            "ranking_authorized": False, "production_credit": 0, "cer081_credit": 0}


def project_report_observations(result, trading_date):
    """Allowlist numerical observation fields; never expose arbitrary loader text."""
    need(isinstance(result, Mapping) and result.get("artifact") == ARTIFACT
         and result.get("synthetic") is True and result.get("trading_date") == trading_date
         and result.get("cadence") == "19:30" and result.get("production_admission") == "BLOCKED"
         and result.get("state_write_authorized") is False and result.get("ranking_authorized") is False
         and type(result.get("production_credit")) is int and result["production_credit"] == 0
         and type(result.get("cer081_credit")) is int and result["cer081_credit"] == 0,
         "REPORT_INPUT_BINDING_INVALID")
    # Calendar unknown/closed: preserve diagnostics but suppress quantitative report input.
    calendar = result.get("gates", {}).get("calendar", {})
    rows = []
    seen = set()
    for row in result.get("datasets", []):
        key = row.get("dataset_source")
        need(key not in seen, "REPORT_DUPLICATE_DATASET")
        seen.add(key)
        if key not in PAIRS or row.get("status") != "PASS_OFFLINE_FIXTURE":
            continue
        need(row.get("official_authority") == "UNVERIFIED" and row.get("effective_date") == trading_date,
             "REPORT_OBSERVATION_BINDING_INVALID")
        if calendar.get("status") != "PASS_OFFLINE_FIXTURE":
            continue
        item = {k: row[k] for k in ("dataset_source", "effective_date", "observed_at",
                                  "retrieved_at", "fixture_sha256")}
        if key.startswith("benchmark:"):
            market = key.split(":")[1]
            need(row.get("index_id") == INDEX[market] and number(row.get("close")) > 0,
                 "BENCHMARK_IDENTITY_MISMATCH")
            item.update(index_id=row["index_id"], close=row["close"])
        else:
            count = row.get("observed_row_count")
            need(type(count) is int and count > 0, "SOURCE_ROWS_MISSING")
            item.update(observed_row_count=count, coverage="OBSERVED_ROWS_ONLY")
        if row.get("observation_role") == "RETRIEVAL_OBSERVATION_ONLY":
            item.update(observation_role=row["observation_role"],
                        raw_body_sha256=row["raw_body_sha256"],
                        raw_response_bytes=row["raw_response_bytes"],
                        adapter_endpoint=row["adapter_endpoint"])
        rows.append(item)
    return rows
