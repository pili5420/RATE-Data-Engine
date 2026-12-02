"""19:30 Report First independent gates: synthetic structure only.

References PR226's calendar/receipt/PIT model without importing its coupled
calendar check. No official source authority, no I/O, no Production permit.
A fixture digest binds bytes to a supplied fixture pin, not to official issuance.
"""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re

MARKETS = ("TWSE", "TPEX")
TAIPEI = timezone(timedelta(hours=8))
REQUIRED = frozenset(
    f"{domain}:{market}" for domain in
    ("market_daily", "benchmark", "institutional", "trading_metadata")
    for market in MARKETS
) | {"large_holder:TDCC", "fundamental:MOPS"}
NORMAL = {"TWSE": {"TWSE LISTED", "TAIWAN INNOVATION BOARD"},
          "TPEX": {"TPEx LISTED"}}


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def day(value):
    need(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value),
         "INVALID_DATE")
    return date.fromisoformat(value)


def instant(value):
    need(isinstance(value, str) and value.endswith("Z"), "UTC_REQUIRED")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def envelope(raw, pin):
    need(type(raw) is bytes and bool(raw), "MISSING_FIXTURE_BYTES")
    need(isinstance(pin, str) and digest(raw) == pin, "FIXTURE_DIGEST_MISMATCH")
    value = json.loads(raw)
    need(type(value) is dict, "INVALID_FIXTURE_OBJECT")
    return value


def outcome(name, fn):
    try:
        details = fn()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        return {"gate": name, "status": "BLOCKED", "reason": str(exc),
                "official_authority": "UNVERIFIED"}
    return {"gate": name, "status": "PASS_OFFLINE_FIXTURE",
            "official_authority": "UNVERIFIED", "details": details}


def trading_date_gate(target, raw, pin):
    def check():
        requested = day(target)
        obj = envelope(raw, pin)
        need(obj["version"] and isinstance(obj["version"], str), "CALENDAR_VERSION_MISSING")
        markets = obj["markets"]
        need(set(markets) == set(MARKETS), "CALENDAR_MARKET_COVERAGE_MISSING")
        for market in MARKETS:
            item = markets[market]
            first, last = day(item["covered_from"]), day(item["covered_through"])
            need(first <= requested <= last, "CALENDAR_COVERAGE_GAP")
            span = (last - first).days
            need(0 <= span <= 370, "CALENDAR_COVERAGE_RANGE_INVALID")
            days = item["days"]
            expected = {(first + timedelta(days=n)).isoformat() for n in range(span + 1)}
            need(set(days) == expected, "CALENDAR_COVERAGE_GAP")
            need(all(v in ("OPEN", "CLOSED", "UNKNOWN") for v in days.values()),
                 "CALENDAR_STATUS_INVALID")
            need(days[target] == "OPEN", "CALENDAR_" + days[target])
        return {"trading_date": target, "version": obj["version"], "fixture_sha256": pin}
    return outcome("TRADING_DATE_GATE", check)


def universe_validity_gate(target, raw, pin):
    def check():
        requested = day(target)
        obj = envelope(raw, pin)
        need(obj["version"] and isinstance(obj["version"], str), "UNIVERSE_VERSION_MISSING")
        markets = obj["markets"]
        need(set(markets) == set(MARKETS), "UNIVERSE_MARKET_COVERAGE_MISSING")
        seen = set()
        count = 0
        observations = {}
        for market in MARKETS:
            item = markets[market]
            need(day(item["covered_from"]) <= requested <= day(item["covered_through"]),
                 "UNIVERSE_COVERAGE_GAP")
            manifest = item["expected_symbols"]
            rows = item["events"]
            need(type(manifest) is list and bool(manifest) and len(manifest) == len(set(manifest))
                 and type(rows) is list and len(rows) == len(manifest), "UNIVERSE_COVERAGE_GAP")
            actual = set()
            for row in rows:
                symbol = row["symbol"]
                need(isinstance(symbol, str) and symbol.strip() and symbol not in seen,
                     "UNIVERSE_DUPLICATE_OR_INVALID_SYMBOL")
                seen.add(symbol)
                actual.add(symbol)
                need(row["market"] == market and row["listing_market"] in NORMAL[market],
                     "UNIVERSE_MARKET_MISMATCH")
                need(isinstance(row["isin"], str) and bool(row["isin"].strip())
                     and isinstance(row["source_event_id"], str) and bool(row["source_event_id"].strip()),
                     "UNIVERSE_EVENT_BINDING_MISSING")
                start = day(row["effective_from"])
                end = day(row["effective_to_exclusive"]) if row["effective_to_exclusive"] is not None else None
                need((end is None or start < end) and start <= requested and
                     (end is None or requested < end), "UNIVERSE_INTERVAL_MISMATCH")
                life, cfi = row["lifecycle"], row["cfi_code"]
                need(life in ("ACTIVE", "SUSPENDED", "TERMINATED", "TRANSFERRED"),
                     "UNIVERSE_LIFECYCLE_UNKNOWN")
                # Conservative synthetic subset; not authoritative ISO assignment.
                need(isinstance(cfi, str) and re.fullmatch(r"(?:ES[VNRE][TU][OPF][BRNM]|CE[COM][IGJ][RBEVLCDFKM][SU])", cfi),
                     "UNIVERSE_CFI_UNQUALIFIED")
                eligible = cfi.startswith("ES") and life in ("ACTIVE", "SUSPENDED")
                need(row["eligible"] is eligible, "UNIVERSE_ELIGIBILITY_CONFLICT")
                count += int(eligible)
            need(actual == set(manifest), "UNIVERSE_COVERAGE_GAP")
            # Observation only; neither equality nor inequality establishes effective dates.
            observations[market] = item.get("date_stock_updated")
        need(count > 30, "UNIVERSE_TOP30_ONLY_FORBIDDEN")
        return {"fixture_eligible_count": count, "version": obj["version"],
                "fixture_sha256": pin, "date_stock_updated_observation": observations,
                "pit_universe_verified": "BLOCKED", "full_market_coverage_qualified": False}
    return outcome("UNIVERSE_VALIDITY_GATE", check)


def source_freshness_gate(target, evaluated_at, policy_raw, policy_pin, receipts):
    """Explicit fixture policies, one rule per required 19:30 dataset/source.

    Each receipt's fixture bytes are bound to a policy-pinned digest and its
    embedded identity/effective date/observation/retrieval timestamps. This
    does not parse official payloads or establish real freshness authority.
    """
    def check():
        requested = day(target)
        now = instant(evaluated_at)
        need(now.astimezone(TAIPEI).date() >= requested, "EVALUATION_BEFORE_TARGET")
        policy = envelope(policy_raw, policy_pin)
        need(policy["cadence"] == "19:30" and policy["trading_date"] == target
             and isinstance(policy["version"], str) and bool(policy["version"]),
             "SOURCE_POLICY_SLOT_MISMATCH")
        rules = policy["rules"]
        need(set(rules) == REQUIRED and set(receipts) == REQUIRED, "SOURCE_COVERAGE_GAP")
        results = {}
        for key in sorted(REQUIRED):
            rule = rules[key]
            expected = day(rule["expected_effective_date"])
            need(expected <= requested, "SOURCE_POLICY_FUTURE_DATE")
            if key.startswith("market_daily:"):
                need(expected == requested, "SOURCE_EOD_POLICY_MISMATCH")
            limit = rule["max_observation_age_seconds"]
            need(type(limit) is int and limit > 0, "SOURCE_POLICY_AGE_UNKNOWN")
            item = envelope(receipts[key], rule["fixture_sha256"])
            need(item["dataset_source"] == key and item["validation_status"] == "PASS"
                 and item["fallback_used"] is False, "SOURCE_RECEIPT_INVALID")
            effective = day(item["effective_date"])
            observed, retrieved = instant(item["observed_at"]), instant(item["retrieved_at"])
            need(effective == expected, "SOURCE_EFFECTIVE_DATE_MISMATCH")
            need(effective <= observed.astimezone(TAIPEI).date(), "SOURCE_FUTURE_EFFECTIVE_DATE")
            need(observed <= retrieved <= now, "SOURCE_TIMESTAMP_ORDER_INVALID")
            need((now-observed).total_seconds() <= limit, "SOURCE_STALE")
            results[key] = {"effective_date": item["effective_date"], "observed_at": item["observed_at"],
                            "retrieved_at": item["retrieved_at"], "fixture_sha256": rule["fixture_sha256"]}
        return {"datasets": results, "policy_version": policy["version"], "policy_fixture_sha256": policy_pin}
    return outcome("SOURCE_FRESHNESS_GATE", check)


def assess_three_gates(*, target, cadence, evaluated_at, calendar_raw, calendar_pin,
                       universe_raw, universe_pin, policy_raw, policy_pin, receipts, synthetic):
    need(synthetic is True, "SYNTHETIC_ONLY")
    need(cadence == "19:30", "CANDIDATE_1930_ONLY")
    gates = [trading_date_gate(target, calendar_raw, calendar_pin),
             universe_validity_gate(target, universe_raw, universe_pin),
             source_freshness_gate(target, evaluated_at, policy_raw, policy_pin, receipts)]
    return {"artifact": "RATE_REPORT_FIRST_THREE_GATES_CANDIDATE_V1",
            "trading_date": target, "cadence": cadence, "gates": gates,
            "structural_fixture_status": "PASS_OFFLINE_FIXTURE" if all(
                g["status"] == "PASS_OFFLINE_FIXTURE" for g in gates) else "BLOCKED",
            "official_source_authority": "UNVERIFIED", "formal_catalogue_gate": "UNCHANGED",
            "production_admission": "BLOCKED", "state_write_authorized": False,
            "production_credit": 0, "cer081_credit": 0}
