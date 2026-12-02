"""Read-only diagnostics on existing Phase2 19:30 material.

No acquisition, no state writer, no synthetic-to-official conversion. Existing
formal validators remain unchanged. Structural candidate tests are separate.
"""
from datetime import datetime, timezone
from collections import Counter
from collections.abc import Mapping
from src.report_first_three_gates import REQUIRED, day
from src.cer080_multi_day_continuity import is_trading_day, TRADING_CALENDAR_SOURCE
from src.full_market_catalogue import validate_catalogue

ARTIFACT = "RATE_REPORT_FIRST_PHASE2_GATE_DIAGNOSTICS_V1"
GATES = ("TRADING_DATE_GATE", "UNIVERSE_VALIDITY_GATE", "SOURCE_FRESHNESS_GATE")
STATUSES = ("BLOCKED", "NOT_RUN")
SOURCE_CONTRACT = "RATE_PRODUCTION_SOURCE_CADENCE_APPLICABILITY"


def result(name, reason, *, status="BLOCKED", **details):
    return {"gate": name, "status": status, "reason": reason,
            "official_authority": "UNVERIFIED", "details": details}


def utc_text(value):
    if not isinstance(value, str):
        raise ValueError("UTC_TIMESTAMP_REQUIRED")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("UTC_TIMESTAMP_REQUIRED")
    return dt.astimezone(timezone.utc)


def observe_calendar(target):
    try:
        day(target)
        legacy = is_trading_day(target)
    except (ValueError, TypeError):
        return result(GATES[0], "TRADING_DATE_INVALID")
    return result(GATES[0], "OFFICIAL_DUAL_MARKET_CALENDAR_COVERAGE_UNVERIFIED",
                  legacy_calendar_source=TRADING_CALENDAR_SOURCE,
                  legacy_calendar_result="OPEN" if legacy else "CLOSED")


def observe_universe(target, catalogue, failure):
    if catalogue is None:
        mismatch = failure.get("blocking_reason") == "STALE_OR_FUTURE_CATALOGUE"
        return result(GATES[1], "CATALOGUE_DATE_MISMATCH_PIT_UNVERIFIED" if mismatch
                      else "CATALOGUE_NOT_AVAILABLE",
                      legacy_catalogue_status="BLOCKED" if mismatch else "NOT_RUN")
    try:
        validate_catalogue(catalogue, target)
        legacy = "PASS"
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
        legacy = "BLOCKED"
    return result(GATES[1], "PIT_EVENT_AND_COVERAGE_AUTHORITY_UNVERIFIED",
                  legacy_catalogue_status=legacy, pit_universe_verified="BLOCKED")


def observe_sources(target, raw, evaluated_at):
    if raw is None:
        return result(GATES[2], "SOURCE_MATERIAL_NOT_AVAILABLE", status="NOT_RUN",
                      missing_pairs=sorted(REQUIRED), contract_matrix_status="NOT_RUN")
    receipts = raw.get("normalized_source_receipts")
    if not isinstance(receipts, list) or any(not isinstance(r, Mapping) for r in receipts):
        return result(GATES[2], "SOURCE_RECEIPTS_INVALID", contract_matrix_status="NOT_RUN")
    now = utc_text(evaluated_at)
    counts = Counter()
    invalid = set()
    for row in receipts:
        key = str(row.get("domain")) + ":" + str(row.get("source"))
        counts[key] += 1
        try:
            if row.get("normalization_status") != "PASS" or utc_text(row.get("retrieval_timestamp")) > now:
                invalid.add(key)
        except (ValueError, TypeError, OverflowError):
            invalid.add(key)
    missing = sorted(REQUIRED - set(counts))
    extra = sorted(set(counts) - REQUIRED)
    details = {"contract": SOURCE_CONTRACT, "receipt_counts": dict(sorted(counts.items())),
               "missing_pairs": missing, "unexpected_pairs": extra,
               "invalid_pairs": sorted(invalid), "contract_matrix_status": "NOT_RUN"}
    if missing or extra or invalid:
        return result(GATES[2], "SOURCE_RECEIPT_COVERAGE_OR_TIMESTAMP_INVALID", **details)
    # Reuse the existing cadence-specific validator rather than a new age threshold.
    from scripts.build_production_source_bundle_from_official import build_freshness_matrix
    matrix = build_freshness_matrix(trading_date=target, cadence="19:30",
        normalized_sources=receipts, retrieval_timestamp=evaluated_at)
    details["contract_matrix_status"] = matrix.get("validation_status")
    details["contract_matrix_blocking_reasons"] = matrix.get("blocking_reasons", [])
    details["dataset_checks"] = [
        {k: row.get(k) for k in ("dataset_name", "source_authority", "freshness_status",
                                 "max_age_minutes", "blocking_reason")}
        for row in matrix.get("datasets", [])]
    # A retrieval-time check is not proof of every underlying effective/publication
    # date. Do not manufacture an effective date from the requested trading date.
    reason = ("EXISTING_SOURCE_FRESHNESS_CONTRACT_BLOCKED" if matrix.get("validation_status") != "PASS"
              else "RAW_EFFECTIVE_DATE_AND_SOURCE_AUTHORITY_UNVERIFIED")
    return result(GATES[2], reason, **details)


def assess_phase2_diagnostics(*, trading_date, cadence, catalogue=None, raw=None,
                              failure=None, evaluated_at):
    if cadence != "19:30":
        raise ValueError("CANDIDATE_1930_ONLY")
    failure = failure if isinstance(failure, Mapping) else {}
    checks = [(GATES[0], lambda: observe_calendar(trading_date)),
              (GATES[1], lambda: observe_universe(trading_date, catalogue, failure)),
              (GATES[2], lambda: observe_sources(trading_date, raw, evaluated_at))]
    gates = []
    for name, check in checks:
        try:
            gates.append(check())
        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
            gates.append(result(name, "DIAGNOSTIC_INPUT_UNVERIFIED"))
    return {"artifact": ARTIFACT, "trading_date": trading_date, "cadence": cadence,
            "evaluated_at": evaluated_at, "gates": gates,
            "formal_catalogue_gate": "UNCHANGED", "production_admission": "BLOCKED",
            "state_write_authorized": False, "production_credit": 0, "cer081_credit": 0,
            "scope": "OBSERVATION_ONLY_EXISTING_MATERIAL"}


def report_gate_summary(slot, evidence):
    """Report-safe projection: no authority inferred from a supplied diagnostic."""
    block = evidence.get("phase2_gate_diagnostics")
    if not isinstance(block, Mapping):
        return None
    if (block.get("artifact") != ARTIFACT or block.get("trading_date") != slot.day.isoformat()
            or block.get("cadence") != "19:30" or slot.cadence != "19:30"
            or block.get("production_admission") != "BLOCKED"
            or block.get("state_write_authorized") is not False
            or type(block.get("production_credit")) is not int or block["production_credit"] != 0
            or type(block.get("cer081_credit")) is not int or block["cer081_credit"] != 0):
        raise ValueError("THREE_GATE_EVIDENCE_BINDING_INVALID")
    rows = block.get("gates")
    if not isinstance(rows, list) or len(rows) != len(GATES) or any(
            not isinstance(r, Mapping) or r.get("gate") != name or r.get("status") not in STATUSES
            or r.get("official_authority") != "UNVERIFIED" for r, name in zip(rows, GATES)):
        raise ValueError("THREE_GATE_EVIDENCE_STATUS_INVALID")
    reasons = {"TRADING_DATE_INVALID", "OFFICIAL_DUAL_MARKET_CALENDAR_COVERAGE_UNVERIFIED",
               "CATALOGUE_DATE_MISMATCH_PIT_UNVERIFIED", "CATALOGUE_NOT_AVAILABLE",
               "PIT_EVENT_AND_COVERAGE_AUTHORITY_UNVERIFIED", "SOURCE_MATERIAL_NOT_AVAILABLE",
               "SOURCE_RECEIPTS_INVALID", "SOURCE_RECEIPT_COVERAGE_OR_TIMESTAMP_INVALID",
               "EXISTING_SOURCE_FRESHNESS_CONTRACT_BLOCKED", "RAW_EFFECTIVE_DATE_AND_SOURCE_AUTHORITY_UNVERIFIED",
               "DIAGNOSTIC_INPUT_UNVERIFIED"}
    return {"authority_verified": False, "production_admission": "BLOCKED",
            "gates": [{"gate": r["gate"], "status": r["status"],
                       "reason": r["reason"] if isinstance(r.get("reason"), str)
                       and r["reason"] in reasons else "DIAGNOSTIC_INPUT_UNVERIFIED"} for r in rows]}
