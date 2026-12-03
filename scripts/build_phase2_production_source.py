"""Additive full-market source path, never the legacy rebaseline seed path."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.cer074_acceptance import atomic_write_json
from src.full_market_materialization import materialize_full_market
from src.full_market_rotation import EXTERNAL_FEED
from src.intraday_phase2_admission import qualify_phase2_intraday_feed
from src.phase2_production import (bind_input_material, bundle_from_material, latest_predecessor,
                                   main_authority, prepare_bundle_state, require_intraday_authority)
from src.production_live_state import require
from scripts.run_phase2_production import preflight_manifest


def build_phase2_bundle(*, trading_date, cadence, output, evidence_output, state_root, history_root):
    evidence = {"artifact": "RATE_PHASE2_OFFICIAL_SOURCE_INGESTION_EVIDENCE", "validation_status": "FAIL_CLOSED",
        "trading_date": trading_date, "cadence": cadence, "fallback_used": False,
        "live_state_mutation": 0, "production_state_latest_mutation": 0, "ranking": None, "blocked_dependencies": []}
    catalogue = raw = None
    try:
        authority = main_authority()
        feed = None
        intraday_admission = None
        if cadence in {"09:30", "12:00"}:
            require_intraday_authority()
            path = os.getenv("RATE_AUTHORIZED_INTRADAY_FEED_PATH")
            require(path and Path(path).is_file(), EXTERNAL_FEED)
            feed = json.loads(Path(path).read_bytes())
            intraday_admission = qualify_phase2_intraday_feed(
                feed, trading_date=trading_date, cadence=cadence
            )
        _, _, loaded = latest_predecessor(state_root, trading_date, cadence)
        previous = loaded["state"]
        if cadence == "19:30":
            catalogue, raw = materialize_full_market(trading_date, history_root)
        else:
            catalogue = previous["decision"]["catalogue"]
            raw = {"carried_state_id": previous["current_state_id"],
                   "carried_state_hash": previous["decision_payload_hash"], "intraday_feed": feed}
            if cadence in {"09:30", "12:00"}:
                raw["intraday_admission"] = intraday_admission
        material = bind_input_material(raw, catalogue, previous, trading_date=trading_date, cadence=cadence, authority=authority)
        bundle = bundle_from_material(material, catalogue, state_root)
        # All canonical and account gates precede publishing either LATEST pointer.
        state = prepare_bundle_state(bundle, state_root=state_root)
        atomic_write_json(Path(output), bundle)
        preflight_manifest(output, bundle, authority)
        evidence.update(validation_status="PASS", production_snapshot_id=bundle["production_snapshot_id"],
            input_snapshot_id=bundle["input_snapshot_id"], candidate_universe_count=len(bundle["decision_records"]),
            ranking_counts={key: len(bundle["ranking"][key]) for key in ("top50", "short_top30", "long_top30")},
            proposed_state_id=state["current_state_id"])
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
        evidence["blocking_reason"] = str(exc)
        # Preserve observed catalogue diagnostics; never infer missing values or a PASS.
        for field in ("catalogue_transport_evidence", "catalogue_date_observations"):
            observed = getattr(exc, field, None)
            if isinstance(observed, list):
                evidence[field] = observed
        if EXTERNAL_FEED in str(exc):
            evidence["blocked_dependencies"] = [EXTERNAL_FEED]
    if cadence == "19:30":
        from src.report_first_phase2_diagnostics import assess_phase2_diagnostics
        evidence["phase2_gate_diagnostics"] = assess_phase2_diagnostics(
            trading_date=trading_date, cadence=cadence, catalogue=catalogue, raw=raw,
            failure=evidence, evaluated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
    atomic_write_json(Path(evidence_output), evidence)
    return evidence

def build_phase2_report_inputs(*, trading_date, cadence, evaluated_at, loaders, pins, synthetic):
    """Separate candidate report entrypoint: never call full-market materialization,
    predecessor resolution, ranking, bundle publication or state persistence."""
    if cadence != "19:30":
        raise ValueError("CANDIDATE_1930_ONLY")
    from src.report_first_independent_eod import collect_independent_eod
    return collect_independent_eod(trading_date=trading_date, evaluated_at=evaluated_at,
        loaders=loaders, pins=pins, synthetic=synthetic)

def build_phase2_adapter_report_inputs(*, trading_date, cadence, evaluated_at, calendar_raw,
                                       calendar_pin, universe_raw, universe_pin, captures, synthetic):
    """Replay existing adapter responses through the independent report path.
    No live adapter calls or Production writes."""
    if cadence != "19:30":
        raise ValueError("CANDIDATE_1930_ONLY")
    from src.report_first_source_adapter import replay_adapter_inputs
    return replay_adapter_inputs(trading_date=trading_date, evaluated_at=evaluated_at,
        calendar_raw=calendar_raw, calendar_pin=calendar_pin, universe_raw=universe_raw,
        universe_pin=universe_pin, captures=captures, synthetic=synthetic)

def build_phase2_all_source_report_inputs(*, trading_date, cadence, evaluated_at, calendar_raw,
                                          calendar_pin, universe_raw, universe_pin, captures, synthetic):
    """All ten report-domain pairs; offline original response replay only."""
    if cadence != "19:30":
        raise ValueError("CANDIDATE_1930_ONLY")
    from src.report_first_remaining_sources import replay_all_sources
    return replay_all_sources(trading_date=trading_date, evaluated_at=evaluated_at,
        calendar_raw=calendar_raw, calendar_pin=calendar_pin, universe_raw=universe_raw,
        universe_pin=universe_pin, captures=captures, synthetic=synthetic)
