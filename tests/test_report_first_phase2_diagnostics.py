"""Synthetic wiring tests against the real Phase2 builder and report bridge."""
import copy
from datetime import date, datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from src import report_first_phase2_diagnostics as d
from src.report_first_candidate import Calendar, Slot
from src.report_first_bridge import replay_exception, normalize_failure, PHASE2
from scripts import build_phase2_production_source as builder

DAY = "2026-12-01"
NOW = "2026-12-01T11:35:00Z"


def raw_fixture():
    return {"normalized_source_receipts": [
        {"domain": pair.split(":")[0], "source": pair.split(":")[1],
         "normalization_status": "PASS", "retrieval_timestamp": "2026-12-01T11:31:00Z"}
        for pair in sorted(d.REQUIRED)]}


def run(**kw):
    return d.assess_phase2_diagnostics(trading_date=DAY, cadence="19:30", evaluated_at=NOW, **kw)


def envelope(block):
    return {"artifact": PHASE2, "trading_date": DAY, "cadence": "19:30",
            "validation_status": "FAIL_CLOSED", "blocking_reason": "STALE_OR_FUTURE_CATALOGUE",
            "phase2_gate_diagnostics": block}


class Phase2GateDiagnosticsTests(unittest.TestCase):
    def test_historical_failure_shape_does_not_invent_receipts(self):
        r = run(failure={"blocking_reason": "STALE_OR_FUTURE_CATALOGUE"})
        self.assertEqual([x["status"] for x in r["gates"]], ["BLOCKED", "BLOCKED", "NOT_RUN"])
        self.assertEqual(r["gates"][1]["reason"], "CATALOGUE_DATE_MISMATCH_PIT_UNVERIFIED")
        self.assertEqual(r["production_admission"], "BLOCKED")

    def test_source_receipts_independent_of_missing_catalogue(self):
        r = run(raw=raw_fixture())
        self.assertEqual(r["gates"][1]["reason"], "CATALOGUE_NOT_AVAILABLE")
        self.assertEqual(r["gates"][2]["details"]["missing_pairs"], [])
        self.assertNotEqual(r["gates"][2]["details"]["contract_matrix_status"], "NOT_RUN")
        self.assertEqual(r["gates"][2]["status"], "BLOCKED")

    def test_missing_market_cannot_use_other_market(self):
        raw = raw_fixture()
        raw["normalized_source_receipts"] = [r for r in raw["normalized_source_receipts"]
                                              if (r["domain"], r["source"]) != ("market_daily", "TPEX")]
        r = run(raw=raw)["gates"][2]
        self.assertEqual(r["details"]["missing_pairs"], ["market_daily:TPEX"])

    def test_future_receipt_blocks(self):
        raw = raw_fixture()
        raw["normalized_source_receipts"][0]["retrieval_timestamp"] = "2026-12-01T11:36:00Z"
        self.assertTrue(run(raw=raw)["gates"][2]["details"]["invalid_pairs"])

    def test_contract_pass_is_not_official_effective_date_proof(self):
        with patch("scripts.build_production_source_bundle_from_official.build_freshness_matrix",
                   return_value={"validation_status": "PASS", "datasets": []}) as matrix:
            r = run(raw=raw_fixture())["gates"][2]
        self.assertEqual(matrix.call_args.kwargs["cadence"], "19:30")
        self.assertEqual(r["reason"], "RAW_EFFECTIVE_DATE_AND_SOURCE_AUTHORITY_UNVERIFIED")
        self.assertEqual(r["status"], "BLOCKED")

    def test_legacy_catalogue_pass_not_pit_authority(self):
        with patch.object(d, "validate_catalogue", return_value=True):
            r = run(catalogue={})["gates"][1]
        self.assertEqual(r["details"]["legacy_catalogue_status"], "PASS")
        self.assertEqual(r["status"], "BLOCKED")

    def test_actual_builder_failure_writes_observations_no_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(builder, "main_authority", return_value={}), \
                 patch.object(builder, "latest_predecessor", return_value=(None,None,{"state":{}})), \
                 patch.object(builder, "materialize_full_market", side_effect=RuntimeError("STALE_OR_FUTURE_CATALOGUE")), \
                 patch.object(builder, "prepare_bundle_state") as prepare:
                r = builder.build_phase2_bundle(trading_date=DAY, cadence="19:30",
                        output=root/"bundle.json", evidence_output=root/"evidence.json",
                        state_root=root/"state", history_root=root/"history")
            prepare.assert_not_called()
            self.assertEqual(r, json.loads((root/"evidence.json").read_bytes()))
            self.assertEqual(r["validation_status"], "FAIL_CLOSED")
            self.assertEqual(r["phase2_gate_diagnostics"]["gates"][2]["status"], "NOT_RUN")
            self.assertFalse((root/"bundle.json").exists())
            self.assertFalse((root/"state").exists())

    def test_report_bridge_preserves_three_gate_projection(self):
        slot = Slot(date.fromisoformat(DAY), "19:30")
        cal = Calendar("synthetic", {slot.day: True})
        r = replay_exception(slot, cal, now=datetime.fromisoformat(NOW.replace("Z","+00:00")),
               source=envelope(run()), synthetic=True)
        self.assertEqual(len(r["diagnostics"][0]["phase2_gate_diagnostics"]["gates"]), 3)
        self.assertEqual(len(r["sections"]), 10)
        self.assertFalse(r["state_write_authorized"])
        self.assertEqual(r["cer081_credit"], 0)

    def test_report_wrong_date_rejected(self):
        slot = Slot(date.fromisoformat(DAY), "19:30")
        block = run()
        block["trading_date"] = "2026-11-30"
        with self.assertRaisesRegex(ValueError, "THREE_GATE_EVIDENCE_BINDING_INVALID"):
            normalize_failure(slot, envelope(block), kind="source")

    def test_report_forged_pass_rejected(self):
        slot = Slot(date.fromisoformat(DAY), "19:30")
        block = run()
        block["gates"][0]["status"] = "PASS"
        with self.assertRaisesRegex(ValueError, "THREE_GATE_EVIDENCE_STATUS_INVALID"):
            normalize_failure(slot, envelope(block), kind="source")

    def test_report_missing_diagnostics_is_not_invented(self):
        slot = Slot(date.fromisoformat(DAY), "19:30")
        evidence = envelope(run())
        evidence.pop("phase2_gate_diagnostics")
        self.assertNotIn("phase2_gate_diagnostics", normalize_failure(slot, evidence, kind="source"))

    def test_non_1930_rejected(self):
        with self.assertRaisesRegex(ValueError, "CANDIDATE_1930_ONLY"):
            d.assess_phase2_diagnostics(trading_date=DAY, cadence="12:00", evaluated_at=NOW)
