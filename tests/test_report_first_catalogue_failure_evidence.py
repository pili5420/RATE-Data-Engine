"""Synthetic-only failure propagation, no official endpoint request."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_phase2_production_source as builder
from src import full_market_catalogue as cat

DAY = "2026-12-01"
HEADER = ["Security Code & Security Name", "ISIN Code", "Date Listed", "Market",
          "Industrial Group", "CFICode", "Remarks"]


def fixture_fetch(dates, *, bad_receipt=False):
    def fetch(endpoint, html=False):
        market = next(m for m in cat.CLASSIFICATION_ENDPOINTS
                      if endpoint in (cat.CLASSIFICATION_ENDPOINTS[m], cat.LISTING_ENDPOINTS[m]))
        symbols = [str((1000 if market == "TWSE" else 2000) + n) for n in range(20)]
        if html:
            rows = [HEADER, ["Stocks"]] + [[s + " Fixture", "TEST" + s, "2000/01/01",
                    "TWSE LISTED" if market == "TWSE" else "TPEx LISTED", "", "ESVUFR", ""] for s in symbols]
            raw = dates.get(market)
            prefix = "" if raw is None else "Date Stock Updated:" + raw
            body = (prefix + "<table>" + "".join("<tr>" + "".join(
                "<td>" + c.replace("&", "&amp;") + "</td>" for c in row) + "</tr>"
                for row in rows) + "</table>").encode("big5")
        else:
            key = "\u516c\u53f8\u4ee3\u865f" if market == "TWSE" else "SecuritiesCompanyCode"
            body = json.dumps([{key: s} for s in symbols]).encode()
        digest = hashlib.sha256(body).hexdigest()
        attempt = {"market": market, "endpoint": endpoint, "http_status": 200,
                   "bytes_actually_read": len(body)}
        return body, {"endpoint": endpoint, "http_status": 200,
                      "body_sha256": "0" * 64 if bad_receipt else digest,
                      "response_bytes": len(body), "retrieved_at": "2026-12-01T11:31:00Z",
                      "fallback_used": False, "transport_attempts": [attempt]}
    return fetch


class CatalogueFailureEvidenceTests(unittest.TestCase):
    def capture_failure(self, dates, *, bad_receipt=False):
        with self.assertRaises((RuntimeError, ValueError)) as caught:
            cat.build_catalogue(DAY, fetcher=fixture_fetch(dates, bad_receipt=bad_receipt))
        return caught.exception

    def test_earlier_date_stays_blocked_and_preserved(self):
        exc = self.capture_failure({"TWSE": "2026/11/30"})
        self.assertEqual(str(exc), "STALE_OR_FUTURE_CATALOGUE")
        row = exc.catalogue_date_observations[0]
        self.assertEqual((row["market"], row["source_update_date_raw"], row["observed_source_date"],
                          row["expected_trading_date"], row["date_relation"]),
                         ("TWSE", "2026/11/30", "2026-11-30", DAY, "EARLIER"))
        self.assertTrue(row["receipt_hash_match"])
        self.assertFalse(row["source_date_authority_verified"])

    def test_later_date_stays_blocked(self):
        exc = self.capture_failure({"TWSE": "2026/12/02"})
        self.assertEqual(str(exc), "STALE_OR_FUTURE_CATALOGUE")
        self.assertEqual(exc.catalogue_date_observations[0]["date_relation"], "LATER")

    def test_second_market_failure_keeps_first_observation_and_transports(self):
        exc = self.capture_failure({"TWSE": "2026/12/01", "TPEX": "2026/11/30"})
        self.assertEqual([x["market"] for x in exc.catalogue_date_observations], ["TWSE", "TPEX"])
        self.assertEqual([x["date_relation"] for x in exc.catalogue_date_observations], ["MATCH", "EARLIER"])
        self.assertEqual(len(exc.catalogue_transport_evidence), 3)

    def test_missing_date_never_invented(self):
        exc = self.capture_failure({})
        self.assertEqual(str(exc), "CATALOGUE_ASOF_MISSING")
        row = exc.catalogue_date_observations[0]
        self.assertIsNone(row["source_update_date_raw"])
        self.assertIsNone(row["observed_source_date"])
        self.assertEqual(row["date_relation"], "UNAVAILABLE")

    def test_bad_receipt_hash_is_not_claimed_matching(self):
        exc = self.capture_failure({"TWSE": "2026/11/30"}, bad_receipt=True)
        self.assertFalse(exc.catalogue_date_observations[0]["receipt_hash_match"])

    def test_valid_dates_preserve_existing_success_shape(self):
        result = cat.build_catalogue(DAY, fetcher=fixture_fetch({"TWSE": "2026/12/01", "TPEX": "2026/12/01"}))
        self.assertEqual(result["validation_status"], "PASS")
        self.assertTrue(cat.validate_catalogue(result, DAY))
        self.assertNotIn("catalogue_date_observations", result)

    def test_phase2_failure_json_preserves_evidence_and_no_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exc = self.capture_failure({"TWSE": "2026/11/30"})
            with patch.object(builder, "main_authority", return_value={}), \
                    patch.object(builder, "latest_predecessor", return_value=(None, None, {"state": {}})), \
                    patch.object(builder, "materialize_full_market", side_effect=exc), \
                    patch.object(builder, "prepare_bundle_state") as prepare:
                result = builder.build_phase2_bundle(trading_date=DAY, cadence="19:30",
                    output=root / "bundle.json", evidence_output=root / "evidence.json",
                    state_root=root / "state", history_root=root / "history")
            prepare.assert_not_called()
            self.assertEqual(result["validation_status"], "FAIL_CLOSED")
            self.assertEqual(result["blocking_reason"], "STALE_OR_FUTURE_CATALOGUE")
            self.assertEqual(result["catalogue_date_observations"], exc.catalogue_date_observations)
            self.assertEqual(result["catalogue_transport_evidence"], exc.catalogue_transport_evidence)
            self.assertEqual(result, json.loads((root / "evidence.json").read_bytes()))
            self.assertEqual(result["live_state_mutation"], 0)
            self.assertEqual(result["production_state_latest_mutation"], 0)
            self.assertFalse((root / "bundle.json").exists())
            self.assertFalse((root / "state").exists())
