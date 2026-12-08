"""P0 V2 *offline-only* source-date and receipt candidate.

No network calls, no official-calendar authority, no Production admission.
Caller-supplied fixture bytes and timestamps are not trusted source evidence.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any, Mapping

SCHEMA = "RATE-P0-V2-SOURCE-RECEIPT-OFFLINE-CANDIDATE-V1"
ALLOWED_ENDPOINTS = {
    ("TWSE", "classification"): "https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
    ("TPEX", "classification"): "https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=4",
    ("TWSE", "market_daily"): "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
    ("TPEX", "market_daily"): "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
}
MARKETS = ("TWSE", "TPEX")


class V2Blocked(ValueError):
    """Fail-closed rejection with stable reason codes."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise V2Blocked(reason)


def parse_date(value: str, reason: str = "V2_DATE_INVALID") -> date:
    require(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), reason)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise V2Blocked(reason) from exc


def parse_utc(value: str) -> datetime:
    require(isinstance(value, str) and bool(re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value
    )), "V2_OBSERVATION_UTC_REQUIRED")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise V2Blocked("V2_OBSERVATION_UTC_REQUIRED") from exc
    require(parsed.utcoffset() == timedelta(0), "V2_OBSERVATION_UTC_REQUIRED")
    return parsed


def build_source_receipt(*, market: str, dataset_role: str, endpoint: str,
                         trading_date: str, source_update_date_raw: str | None,
                         observed_at_utc: str, body: bytes, http_status: int,
                         final_url: str, content_length: int,
                         fallback_used: bool = False) -> dict[str, Any]:
    """Check an offline fixture envelope, NOT official issuance or historical truth."""
    target = parse_date(trading_date)
    require((market, dataset_role) in ALLOWED_ENDPOINTS
            and endpoint == ALLOWED_ENDPOINTS[(market, dataset_role)],
            "V2_SOURCE_ENDPOINT_NOT_ALLOWLISTED")
    require(http_status == 200 and final_url == endpoint and fallback_used is False,
            "V2_SOURCE_TRANSPORT_UNQUALIFIED")
    require(isinstance(body, bytes) and bool(body) and type(content_length) is int
            and content_length == len(body), "V2_SOURCE_BYTES_INCOMPLETE")
    observed = parse_utc(observed_at_utc)
    observed_taipei_date = observed.astimezone(timezone(timedelta(hours=8))).date()
    updated = None
    if source_update_date_raw is not None:
        require(isinstance(source_update_date_raw, str)
                and bool(re.fullmatch(r"\d{4}/\d{2}/\d{2}", source_update_date_raw)),
                "V2_SOURCE_UPDATE_DATE_INVALID")
        updated = parse_date(source_update_date_raw.replace("/", "-"),
                             "V2_SOURCE_UPDATE_DATE_INVALID")
        require(updated <= observed_taipei_date, "V2_SOURCE_UPDATE_DATE_FUTURE_TO_OBSERVATION")
    require(dataset_role != "classification" or updated is not None,
            "V2_CLASSIFICATION_UPDATE_DATE_MISSING")
    candidate = {
        "schema": SCHEMA, "market": market, "dataset_role": dataset_role,
        "endpoint": endpoint, "trading_date": target.isoformat(),
        "source_update_date_raw": source_update_date_raw,
        "source_update_date_parsed": updated.isoformat() if updated else None,
        "date_relation": ("UNKNOWN" if updated is None else
                          "EQUAL_NOMINAL_DATE" if updated == target else "DIFFERENT_NOMINAL_DATE"),
        "publication_time": None, "effective_from": None,
        "effective_to_exclusive": None, "observed_at_utc": observed_at_utc,
        "response_bytes": len(body), "raw_body_sha256": hashlib.sha256(body).hexdigest(),
        "source_provenance_status": "UNVERIFIED_OFFLINE_FIXTURE",
        "source_valid_for_trading_date": "NOT_ESTABLISHED",
        "date_semantics_authority": "UNQUALIFIED",
        "pit_coverage_status": "UNKNOWN",
        "fallback_used": False, "production_permit": "NOT_ISSUED",
        "production_credit": 0, "cer081_credit": 0,
    }
    candidate["candidate_receipt_sha256"] = hashlib.sha256(
        json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return candidate


def assess_calendar_fixture(trading_date: str, calendars: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """Both exchange calendars must claim OPEN; no official validity is established."""
    parse_date(trading_date)
    require(isinstance(calendars, Mapping) and set(calendars) == set(MARKETS),
            "V2_CALENDAR_COVERAGE_MISSING")
    for market in MARKETS:
        item = calendars[market]
        require(isinstance(item, Mapping) and item.get("trading_date") == trading_date,
                "V2_CALENDAR_DATE_MISMATCH")
        status = item.get("status")
        require(status in ("OPEN", "CLOSED", "UNKNOWN"),
                "V2_CALENDAR_STATUS_INVALID")
        require(status == "OPEN",
                "V2_TRADING_DAY_CLOSED" if status == "CLOSED" else "V2_CALENDAR_UNKNOWN")
        require(bool(re.fullmatch(r"[0-9a-f]{64}", str(item.get("receipt_sha256", "")))),
                "V2_CALENDAR_RECEIPT_MISSING")
    return {"calendar_model": "PASS_OFFLINE_FIXTURE",
            "official_calendar_authority": "UNVERIFIED",
            "production_permit": "NOT_ISSUED"}


TIME_ROLES = ("trading_date", "source_update_date", "publication_at_utc",
              "retrieved_at_utc", "effective_from", "effective_to_exclusive",
              "observed_at_utc")


def separate_time_roles(roles: Mapping[str, str | None]) -> dict[str, Any]:
    """Keep seven fixture time roles distinct; no role supplies another's value."""
    require(isinstance(roles, Mapping) and set(roles) == set(TIME_ROLES),
            "V2_TIME_ROLES_INCOMPLETE")
    result = dict(roles)
    for name in ("trading_date", "source_update_date", "effective_from",
                 "effective_to_exclusive"):
        if result[name] is not None:
            result[name] = parse_date(result[name], "V2_TIME_ROLE_DATE_INVALID").isoformat()
    for name in ("publication_at_utc", "retrieved_at_utc", "observed_at_utc"):
        if result[name] is not None:
            result[name] = parse_utc(result[name]).isoformat().replace("+00:00", "Z")
    require(result["trading_date"] is not None and result["retrieved_at_utc"] is not None
            and result["observed_at_utc"] is not None, "V2_TIME_ROLES_INCOMPLETE")
    require(parse_utc(result["retrieved_at_utc"]) <= parse_utc(result["observed_at_utc"]),
            "V2_TIME_ORDER_INVALID")
    if result["publication_at_utc"] is not None:
        require(parse_utc(result["publication_at_utc"]) <= parse_utc(result["retrieved_at_utc"]),
                "V2_LATE_PUBLICATION_OR_CORRECTION")
    if result["effective_to_exclusive"] is not None:
        require(result["effective_from"] is not None and
                result["effective_from"] < result["effective_to_exclusive"],
                "V2_EFFECTIVE_INTERVAL_INVALID")
    return {**result, "time_role_authority": "UNVERIFIED_OFFLINE_FIXTURE",
            "production_permit": "NOT_ISSUED"}


def validate_freshness_receipt_fixture(receipt: Mapping[str, Any], *, as_of_utc: str) -> dict[str, Any]:
    """Structural receipt check; freshness policy and official authority remain blocked."""
    require(isinstance(receipt, Mapping) and set(receipt) == {
        "endpoint", "final_url", "status", "content_length", "response_bytes",
        "raw_body_sha256", "source_update_date", "publication_at_utc",
        "retrieved_at_utc", "effective_from", "effective_to_exclusive",
        "trading_date", "observed_at_utc", "correction_id"},
        "V2_FRESHNESS_RECEIPT_SCHEMA")
    require(receipt["endpoint"] in ALLOWED_ENDPOINTS.values() and
            receipt["final_url"] == receipt["endpoint"] and receipt["status"] == 200,
            "V2_SOURCE_TRANSPORT_UNQUALIFIED")
    require(type(receipt["content_length"]) is int and
            type(receipt["response_bytes"]) is int and
            0 < receipt["response_bytes"] == receipt["content_length"] and
            bool(re.fullmatch(r"[0-9a-f]{64}", str(receipt["raw_body_sha256"]))),
            "V2_SOURCE_BYTES_INCOMPLETE")
    roles = {name: receipt[name] for name in TIME_ROLES}
    separate_time_roles(roles)
    cutoff = parse_utc(as_of_utc)
    require(parse_utc(receipt["retrieved_at_utc"]) <= cutoff,
            "V2_LATE_RECEIPT_AFTER_AS_OF")
    require(receipt["publication_at_utc"] is not None and
            parse_utc(receipt["publication_at_utc"]) <= cutoff,
            "V2_PUBLICATION_AUTHORITY_MISSING_OR_LATE")
    require(receipt["correction_id"] is None, "V2_CORRECTION_AUTHORITY_UNVERIFIED")
    return {"structure": "PASS_OFFLINE_FIXTURE", "freshness_authority": "UNVERIFIED",
            "production_permit": "NOT_ISSUED", "production_credit": 0}


def assess_calendar_versions_fixture(trading_date: str,
                                     events: Mapping[str, list[Mapping[str, Any]]],
                                     *, as_of_utc: str) -> dict[str, Any]:
    """Require one current version per exchange, including year-boundary events."""
    day = parse_date(trading_date); cutoff = parse_utc(as_of_utc)
    require(isinstance(events, Mapping) and set(events) == set(MARKETS),
            "V2_CALENDAR_COVERAGE_MISSING")
    for market in MARKETS:
        rows = events[market]
        require(isinstance(rows, list) and bool(rows), "V2_CALENDAR_HISTORY_MISSING")
        seen = set(); applicable = []
        for row in rows:
            require(isinstance(row, Mapping) and set(row) == {
                "event_id", "version", "trading_date", "status", "published_at_utc",
                "receipt_sha256", "supersedes"}, "V2_CALENDAR_EVENT_SCHEMA")
            require(isinstance(row["event_id"], str) and row["event_id"] and
                    row["event_id"] not in seen, "V2_CALENDAR_EVENT_CONFLICT")
            seen.add(row["event_id"])
            require(type(row["version"]) is int and row["version"] > 0 and
                    bool(re.fullmatch(r"[0-9a-f]{64}", str(row["receipt_sha256"]))),
                    "V2_CALENDAR_EVENT_SCHEMA")
            require(row["status"] in ("OPEN", "CLOSED", "UNKNOWN"),
                    "V2_CALENDAR_STATUS_INVALID")
            parse_date(row["trading_date"])
            published = parse_utc(row["published_at_utc"])
            require(published <= cutoff, "V2_LATE_CALENDAR_REVISION")
            if row["trading_date"] == day.isoformat(): applicable.append(row)
        require(applicable, "V2_CALENDAR_DATE_MISMATCH")
        applicable.sort(key=lambda x: x["version"])
        require(applicable[0]["supersedes"] is None and
                all(cur["version"] > prev["version"] and cur["supersedes"] == prev["event_id"]
                    for prev, cur in zip(applicable, applicable[1:])),
                "V2_CALENDAR_VERSION_CONFLICT")
        final = applicable[-1]
        require(final["status"] == "OPEN",
                "V2_TRADING_DAY_CLOSED" if final["status"] == "CLOSED" else "V2_CALENDAR_UNKNOWN")
    return {"calendar_model": "PASS_OFFLINE_VERSION_STRUCTURE",
            "official_calendar_authority": "UNVERIFIED", "production_permit": "NOT_ISSUED"}


def assess_market_calendar_evidence_fixture(*, trading_date: str, as_of_utc: str,
                                            markets: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """B2 strict annual/notice model; every asserted completeness is still a fixture."""
    day = parse_date(trading_date); cutoff = parse_utc(as_of_utc)
    require(isinstance(markets, Mapping) and set(markets) == set(MARKETS),
            "V2_CALENDAR_COVERAGE_MISSING")
    for market in MARKETS:
        item = markets[market]
        require(isinstance(item, Mapping) and set(item) == {
            "issuer", "market", "system", "year", "version", "version_url",
            "receipt_sha256", "published_at_utc", "observed_at_utc",
            "annual_status", "event_coverage_complete", "events"},
            "V2_CALENDAR_IDENTITY_MISSING")
        require(item["issuer"] == market and item["market"] == market and
                item["system"] == "STOCK_TRADING" and type(item["year"]) is int
                and item["year"] == day.year and isinstance(item["version"], str)
                and bool(item["version"]) and isinstance(item["version_url"], str)
                and item["version_url"].startswith(
                    "https://www.twse.com.tw/" if market == "TWSE" else "https://www.tpex.org.tw/") and
                bool(re.fullmatch(r"[0-9a-f]{64}", str(item["receipt_sha256"]))),
                "V2_CALENDAR_IDENTITY_MISSING")
        require(parse_utc(item["published_at_utc"]) <= parse_utc(item["observed_at_utc"]) <= cutoff,
                "V2_LATE_CALENDAR_REVISION")
        require(item["event_coverage_complete"] is True and isinstance(item["events"], list),
                "V2_CALENDAR_EVENT_COVERAGE_UNKNOWN")
        status = item["annual_status"]
        require(status in ("OPEN", "CLOSED", "UNKNOWN", "SETTLEMENT_ONLY"),
                "V2_CALENDAR_STATUS_INVALID")
        prior = None; prior_published = parse_utc(item["published_at_utc"]); ids = set()
        for event in item["events"]:
            require(isinstance(event, Mapping) and set(event) == {
                "event_id", "kind", "status", "effective_date", "published_at_utc",
                "observed_at_utc", "supersedes", "receipt_sha256"},
                "V2_CALENDAR_EVENT_SCHEMA")
            require(isinstance(event["event_id"], str) and event["event_id"] and
                    event["event_id"] not in ids and event["kind"] in ("AMENDMENT", "EMERGENCY")
                    and bool(re.fullmatch(r"[0-9a-f]{64}", str(event["receipt_sha256"]))),
                    "V2_CALENDAR_EVENT_CONFLICT")
            ids.add(event["event_id"])
            require(parse_date(event["effective_date"]) == day and
                    parse_utc(event["published_at_utc"]) <= parse_utc(event["observed_at_utc"]) <= cutoff,
                    "V2_LATE_CALENDAR_REVISION")
            require(parse_utc(event["published_at_utc"]) >= prior_published,
                    "V2_CALENDAR_VERSION_CONFLICT")
            require(event["supersedes"] == prior and event["status"] in ("OPEN", "CLOSED", "UNKNOWN"),
                    "V2_CALENDAR_VERSION_CONFLICT")
            prior = event["event_id"]; prior_published = parse_utc(event["published_at_utc"])
            status = event["status"]
        require(status == "OPEN", "V2_TRADING_DAY_CLOSED" if status in ("CLOSED", "SETTLEMENT_ONLY")
                else "V2_CALENDAR_UNKNOWN")
    return {"calendar_model": "PASS_OFFLINE_FIXTURE", "official_calendar_authority": "UNVERIFIED",
            "production_permit": "NOT_ISSUED", "production_credit": 0}


def assess_product_freshness_fixture(*, roles: Mapping[str, Any], as_of_utc: str,
                                     previous_state_id: str | None,
                                     product_identity: str | None = None,
                                     data_scope: str | None = None,
                                     correction_chain: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """B4 explicit seven authorities; never infer publication or predecessor."""
    expected = {"trading_date", "source_date", "publication_at_utc", "effective_date",
                "request_started_at_utc", "response_completed_at_utc", "retrieved_at_utc",
                "as_of_utc", "correction_sequence", "correction_supersedes"}
    require(isinstance(roles, Mapping) and set(roles) == expected, "V2_FRESHNESS_ROLES_INCOMPLETE")
    parse_date(roles["trading_date"]);parse_date(roles["source_date"])
    require(parse_date(roles["source_date"]) <= parse_date(roles["trading_date"]),
            "V2_SOURCE_DATE_FUTURE")
    require(roles["effective_date"] is not None, "V2_EFFECTIVE_AUTHORITY_UNKNOWN")
    parse_date(roles["effective_date"])
    require(parse_date(roles["effective_date"]) <= parse_date(roles["trading_date"]),
            "V2_EFFECTIVE_DATE_FUTURE")
    require(roles["publication_at_utc"] is not None, "V2_PUBLICATION_AUTHORITY_UNKNOWN")
    publication = parse_utc(roles["publication_at_utc"])
    start = parse_utc(roles["request_started_at_utc"])
    end = parse_utc(roles["response_completed_at_utc"])
    retrieval = parse_utc(roles["retrieved_at_utc"])
    cutoff = parse_utc(as_of_utc)
    require(roles["as_of_utc"] == as_of_utc and publication <= start <= end == retrieval <= cutoff,
            "V2_FRESHNESS_TIME_ORDER")
    require(type(roles["correction_sequence"]) is int and roles["correction_sequence"] >= 0,
            "V2_CORRECTION_SEQUENCE_UNKNOWN")
    require((roles["correction_sequence"] == 0 and roles["correction_supersedes"] is None)
            or (roles["correction_sequence"] > 0 and isinstance(roles["correction_supersedes"], str)
                and bool(roles["correction_supersedes"])), "V2_CORRECTION_CHAIN_UNVERIFIED")
    require(isinstance(previous_state_id, str) and bool(previous_state_id),
            "V2_CORRECTION_CHAIN_UNVERIFIED" if roles["correction_sequence"] > 0
            else "V2_PREVIOUS_STATE_UNVERIFIED")
    if roles["correction_sequence"] > 0 or correction_chain is not None:
        _validate_product_correction_chain(roles, cutoff, previous_state_id,
                                           product_identity, data_scope, correction_chain)
    return {"time_structure": "PASS_OFFLINE_FIXTURE", "source_freshness_authority": "UNVERIFIED",
            "previous_state_authority": "UNVERIFIED", "production_permit": "NOT_ISSUED",
            "production_credit": 0}


def _validate_product_correction_chain(roles, cutoff, previous_state_id,
                                       product_identity, data_scope, chain):
    """Verify a supplied visible prefix; never select or invent a missing version.

    Digests bind synthetic receipt content, not official custody or source truth.
    Existing sequence, supersession and as-of meanings are unchanged.
    """
    reason = "V2_CORRECTION_CHAIN_UNVERIFIED"
    require(isinstance(product_identity, str) and bool(product_identity.strip())
            and isinstance(data_scope, str) and bool(data_scope.strip())
            and isinstance(chain, list) and bool(chain), reason)
    prior = None
    seen = set()
    for receipt in chain:
        require(isinstance(receipt, Mapping) and set(receipt) == {
            "receipt_id", "receipt_sha256", "previous_digest", "product_identity",
            "data_scope", "roles"}, reason)
        rid = receipt["receipt_id"]
        require(isinstance(rid, str) and bool(rid.strip()) and rid not in seen
                and receipt["product_identity"] == product_identity
                and receipt["data_scope"] == data_scope, reason)
        seen.add(rid)
        version = receipt["roles"]
        require(isinstance(version, Mapping) and set(version) == set(roles), reason)
        try:
            # Reuse all seven-role boundaries without recursively checking a chain.
            # A copy with sequence zero validates times only; originals remain bound
            # by their receipt digest and the sequence/link checks below.
            times = dict(version, correction_sequence=0, correction_supersedes=None)
            assess_product_freshness_fixture(roles=times, as_of_utc=version["as_of_utc"],
                                             previous_state_id=previous_state_id)
            publication = parse_utc(version["publication_at_utc"])
            retrieval = parse_utc(version["retrieved_at_utc"])
            require(retrieval <= cutoff and parse_utc(version["as_of_utc"]) <= cutoff, reason)
            payload = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
        except (ValueError, TypeError, OverflowError) as exc:
            raise V2Blocked(reason) from exc
        require(receipt["receipt_sha256"] == digest, reason)
        sequence = version["correction_sequence"]
        require(type(sequence) is int and sequence >= 0, reason)
        if prior is None:
            require(sequence == 0 and version["correction_supersedes"] is None
                    and receipt["previous_digest"] is None, reason)
        else:
            require(version["correction_supersedes"] == prior["receipt_id"]
                    and receipt["previous_digest"] == prior["receipt_sha256"]
                    and sequence > prior["roles"]["correction_sequence"]
                    and version["trading_date"] == prior["roles"]["trading_date"]
                    and publication >= parse_utc(prior["roles"]["publication_at_utc"])
                    and parse_utc(version["request_started_at_utc"]) >=
                        parse_utc(prior["roles"]["retrieved_at_utc"])
                    and parse_utc(version["as_of_utc"]) >= parse_utc(prior["roles"]["as_of_utc"]),
                    reason)
        prior = receipt
    require(dict(chain[-1]["roles"]) == dict(roles), reason)
    if roles["correction_sequence"] > 0:
        require(len(chain) >= 2 and previous_state_id == chain[-2]["receipt_id"], reason)
