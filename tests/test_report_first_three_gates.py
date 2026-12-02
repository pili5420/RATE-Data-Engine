"""Synthetic three-gate negative/boundary tests; no external I/O."""
import copy
import json
import unittest
from src import report_first_three_gates as g

DAY = "2026-12-01"
NOW = "2026-12-01T11:35:00Z"


def pack(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return raw, g.digest(raw)


def fixture():
    calendar = {"version": "synthetic-v1", "markets": {
        m: {"covered_from": DAY, "covered_through": DAY, "days": {DAY: "OPEN"}}
        for m in g.MARKETS}}
    universe = {"version": "synthetic-v1", "markets": {}}
    for i, m in enumerate(g.MARKETS):
        rows = [{"market": m, "symbol": str(1000 + i*100 + j),
                 "listing_market": "TWSE LISTED" if i == 0 else "TPEx LISTED",
                 "isin": "FIXTURE"+str(i*100+j), "source_event_id": "EVENT"+str(i*100+j),
                 "effective_from": "2026-11-01", "effective_to_exclusive": None,
                 "lifecycle": "ACTIVE", "cfi_code": "ESVUFR", "eligible": True}
                for j in range(20)]
        universe["markets"][m] = {"covered_from": "2026-11-01", "covered_through": DAY,
                                   "expected_symbols": [r["symbol"] for r in rows],
                                   "events": rows, "date_stock_updated": "2026/11/30"}
    receipts = {k: {"dataset_source": k, "effective_date": DAY,
                    "observed_at": "2026-12-01T11:30:00Z",
                    "retrieved_at": "2026-12-01T11:31:00Z",
                    "validation_status": "PASS", "fallback_used": False}
                for k in g.REQUIRED}
    return calendar, universe, receipts


def run(calendar, universe, receipts, *, policy_edit=None, receipt_edit=None, **extra):
    raw_calendar, cp = pack(calendar)
    raw_universe, up = pack(universe)
    bound = {key: pack(value)[0] for key, value in receipts.items()}
    policy = {"version": "synthetic-v1", "cadence": "19:30", "trading_date": DAY,
              "rules": {key: {"expected_effective_date": DAY,
                               "max_observation_age_seconds": 300,
                               "fixture_sha256": g.digest(raw)} for key, raw in bound.items()}}
    if policy_edit:
        policy_edit(policy)
    pp, pin = pack(policy)
    if receipt_edit:
        receipt_edit(bound)
    args = dict(target=DAY, cadence="19:30", evaluated_at=NOW, calendar_raw=raw_calendar,
                calendar_pin=cp, universe_raw=raw_universe, universe_pin=up,
                policy_raw=pp, policy_pin=pin, receipts=bound, synthetic=True)
    args.update(extra)
    return g.assess_three_gates(**args)


class ThreeGateTests(unittest.TestCase):
    def setUp(self):
        self.c, self.u, self.r = fixture()

    def statuses(self, **kw):
        return [x["status"] for x in run(self.c, self.u, self.r, **kw)["gates"]]

    def test_earlier_catalogue_observation_not_effective_date(self):
        result = run(self.c, self.u, self.r)
        self.assertEqual(result["structural_fixture_status"], "PASS_OFFLINE_FIXTURE")
        self.assertEqual(result["production_admission"], "BLOCKED")
        self.assertEqual(result["production_credit"], 0)
        self.assertFalse(result["state_write_authorized"])
        self.assertEqual(result["gates"][1]["details"]["pit_universe_verified"], "BLOCKED")

    def test_missing_observed_catalogue_field_is_not_universe_proof(self):
        self.u["markets"]["TWSE"].pop("date_stock_updated")
        self.assertEqual(self.statuses(), ["PASS_OFFLINE_FIXTURE"]*3)

    def test_closed_calendar_only_blocks_trading_gate(self):
        self.c["markets"]["TPEX"]["days"][DAY] = "CLOSED"
        self.assertEqual(self.statuses(), ["BLOCKED", "PASS_OFFLINE_FIXTURE", "PASS_OFFLINE_FIXTURE"])

    def test_unknown_calendar_blocks(self):
        self.c["markets"]["TWSE"]["days"][DAY] = "UNKNOWN"
        self.assertEqual(self.statuses()[0], "BLOCKED")

    def test_calendar_missing_day_blocks(self):
        self.c["markets"]["TWSE"]["days"].clear()
        self.assertEqual(self.statuses()[0], "BLOCKED")

    def test_calendar_pin_tamper_blocks(self):
        self.assertEqual(self.statuses(calendar_pin="0"*64)[0], "BLOCKED")

    def test_missing_calendar_version_blocks(self):
        self.c["version"] = ""
        self.assertEqual(self.statuses()[0], "BLOCKED")

    def test_expired_universe_only_blocks_universe(self):
        self.u["markets"]["TWSE"]["events"][0]["effective_to_exclusive"] = DAY
        self.assertEqual(self.statuses(), ["PASS_OFFLINE_FIXTURE", "BLOCKED", "PASS_OFFLINE_FIXTURE"])

    def test_universe_manifest_gap(self):
        self.u["markets"]["TPEX"]["expected_symbols"].pop()
        self.assertEqual(self.statuses()[1], "BLOCKED")

    def test_duplicate_cross_market(self):
        row = self.u["markets"]["TPEX"]["events"][0]
        row["symbol"] = self.u["markets"]["TWSE"]["events"][0]["symbol"]
        self.u["markets"]["TPEX"]["expected_symbols"][0] = row["symbol"]
        self.assertEqual(self.statuses()[1], "BLOCKED")

    def test_terminated_eligible_conflict(self):
        self.u["markets"]["TWSE"]["events"][0]["lifecycle"] = "TERMINATED"
        self.assertEqual(self.statuses()[1], "BLOCKED")

    def test_missing_event_id(self):
        self.u["markets"]["TWSE"]["events"][0]["source_event_id"] = ""
        self.assertEqual(self.statuses()[1], "BLOCKED")

    def test_missing_market_source(self):
        self.r.pop("market_daily:TPEX")
        self.assertEqual(self.statuses(), ["PASS_OFFLINE_FIXTURE", "PASS_OFFLINE_FIXTURE", "BLOCKED"])

    def test_stale_market_only_blocks_source(self):
        self.r["market_daily:TWSE"]["effective_date"] = "2026-11-30"
        self.assertEqual(self.statuses(), ["PASS_OFFLINE_FIXTURE", "PASS_OFFLINE_FIXTURE", "BLOCKED"])

    def test_policy_cannot_allow_old_eod(self):
        def edit(p): p["rules"]["market_daily:TWSE"]["expected_effective_date"] = "2026-11-30"
        self.r["market_daily:TWSE"]["effective_date"] = "2026-11-30"
        self.assertEqual(self.statuses(policy_edit=edit)[2], "BLOCKED")

    def test_300_second_boundary_pass_301_fails(self):
        self.assertEqual(self.statuses()[2], "PASS_OFFLINE_FIXTURE")
        self.assertEqual(self.statuses(evaluated_at="2026-12-01T11:35:01Z")[2], "BLOCKED")

    def test_future_retrieval_blocks(self):
        self.r["fundamental:MOPS"]["retrieved_at"] = "2026-12-01T11:36:00Z"
        self.assertEqual(self.statuses()[2], "BLOCKED")

    def test_tampered_receipt_bytes_block(self):
        def edit(r): r["market_daily:TWSE"] += b" "
        self.assertEqual(self.statuses(receipt_edit=edit)[2], "BLOCKED")

    def test_unknown_age_policy_blocks(self):
        def edit(p): p["rules"]["fundamental:MOPS"]["max_observation_age_seconds"] = None
        self.assertEqual(self.statuses(policy_edit=edit)[2], "BLOCKED")

    def test_fallback_blocks(self):
        self.r["market_daily:TWSE"]["fallback_used"] = True
        self.assertEqual(self.statuses()[2], "BLOCKED")

    def test_other_cadence_and_live_rejected(self):
        with self.assertRaisesRegex(ValueError, "CANDIDATE_1930_ONLY"):
            run(self.c, self.u, self.r, cadence="09:30")
        with self.assertRaisesRegex(ValueError, "SYNTHETIC_ONLY"):
            run(self.c, self.u, self.r, synthetic=False)
