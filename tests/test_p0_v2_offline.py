"""P0 V2 Track A offline-only negative tests; no live official-source calls."""
import unittest

from src.p0_v2_date_semantics import V2Blocked, build_source_receipt, assess_calendar_fixture
from src.p0_v2_pit_universe import assess_pit_model, assess_forward_snapshot
from src.p0_v2_date_semantics import (separate_time_roles, validate_freshness_receipt_fixture,
    assess_calendar_versions_fixture)
from src.p0_v2_pit_universe import validate_lifecycle_events_fixture, assess_d0_initialization_fixture
from src.p0_v2_date_semantics import assess_market_calendar_evidence_fixture, assess_product_freshness_fixture
from src.p0_v2_pit_universe import assess_security_baseline_and_events_fixture

H = "a" * 64
T = "2026-11-23"


def receipt(**changes):
    vals = dict(market="TWSE", dataset_role="classification",
                endpoint="https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
                trading_date=T, source_update_date_raw="2026/11/20",
                observed_at_utc="2026-11-23T01:20:00Z",
                body=b"offline-fixture", http_status=200,
                final_url="https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
                content_length=len(b"offline-fixture"))
    vals.update(changes)
    return build_source_receipt(**vals)


def calendar():
    return {m: {"trading_date": T, "status": "OPEN", "receipt_sha256": H}
            for m in ("TWSE", "TPEX")}


def rows():
    return [
        {"market": "TWSE", "symbol": "2330", "isin": "TW0002330008",
         "cfi_code": "ESVUFR", "listing_market": "TWSE LISTED",
         "lifecycle": "ACTIVE", "effective_from": "2020-01-01",
         "effective_to_exclusive": None, "eligible": True,
         "source_event_id": "synthetic-1", "receipt_sha256": H},
        {"market": "TPEX", "symbol": "6488", "isin": "TW0006488000",
         "cfi_code": "ESVUFR", "listing_market": "TPEx LISTED",
         "lifecycle": "ACTIVE", "effective_from": "2020-01-01",
         "effective_to_exclusive": None, "eligible": True,
         "source_event_id": "synthetic-2", "receipt_sha256": H},
    ]


def coverage():
    return {m: {"model_history_complete": True, "covered_from": "2020-01-01",
                "covered_through": T, "expected_symbols": [s],
                "history_receipt_sha256": H}
            for m, s in (("TWSE", "2330"), ("TPEX", "6488"))}


def assess(rs=None, cs=None, cal=None):
    return assess_pit_model(trading_date=T, rows=rows() if rs is None else rs,
                            coverage=coverage() if cs is None else cs,
                            calendars=calendar() if cal is None else cal)


class Batch1ABoundaryTests(unittest.TestCase):
    def blocked(self, reason, function, *args, **kwargs):
        with self.assertRaises(V2Blocked) as error:function(*args, **kwargs)
        self.assertEqual(str(error.exception),reason)

    def roles(self):
        return dict(trading_date=T,source_update_date="2026-11-20",
            publication_at_utc="2026-11-23T00:10:00Z",retrieved_at_utc="2026-11-23T01:00:00Z",
            effective_from="2026-11-23",effective_to_exclusive="2026-11-24",
            observed_at_utc="2026-11-23T01:20:00Z")

    def test_seven_roles_remain_distinct(self):
        result=separate_time_roles(self.roles())
        self.assertEqual(result["source_update_date"],"2026-11-20")
        self.assertEqual(result["publication_at_utc"],"2026-11-23T00:10:00Z")
        self.assertEqual(result["production_permit"],"NOT_ISSUED")
    def test_missing_role_rejected(self):
        r=self.roles();del r["publication_at_utc"]
        self.blocked("V2_TIME_ROLES_INCOMPLETE",separate_time_roles,r)
    def test_late_publication_rejected(self):
        r=self.roles();r["publication_at_utc"]="2026-11-23T01:10:00Z"
        self.blocked("V2_LATE_PUBLICATION_OR_CORRECTION",separate_time_roles,r)
    def test_bad_effective_interval_rejected(self):
        r=self.roles();r["effective_to_exclusive"]="2026-11-23"
        self.blocked("V2_EFFECTIVE_INTERVAL_INVALID",separate_time_roles,r)
    def source_receipt(self):
        return dict(endpoint="https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
            final_url="https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",status=200,
            content_length=4,response_bytes=4,raw_body_sha256=H,correction_id=None,**self.roles())
    def test_freshness_structure_no_authority(self):
        v=validate_freshness_receipt_fixture(self.source_receipt(),as_of_utc="2026-11-23T01:20:00Z")
        self.assertEqual(v["freshness_authority"],"UNVERIFIED")
        self.assertEqual(v["production_credit"],0)
    def test_late_receipt_rejected(self):
        self.blocked("V2_LATE_RECEIPT_AFTER_AS_OF",validate_freshness_receipt_fixture,
            self.source_receipt(),as_of_utc="2026-11-23T00:30:00Z")
    def test_correction_without_authority_rejected(self):
        r=self.source_receipt();r["correction_id"]="revision-1"
        self.blocked("V2_CORRECTION_AUTHORITY_UNVERIFIED",validate_freshness_receipt_fixture,
            r,as_of_utc="2026-11-23T01:20:00Z")
    def calendar_events(self,day="2027-01-01"):
        return {m:[dict(event_id=m+"-1",version=1,trading_date=day,status="CLOSED",
            published_at_utc="2026-12-30T00:00:00Z",receipt_sha256=H,supersedes=None),
            dict(event_id=m+"-2",version=2,trading_date=day,status="OPEN",
            published_at_utc="2026-12-31T00:00:00Z",receipt_sha256=H,supersedes=m+"-1")]
            for m in ("TWSE","TPEX")}
    def test_cross_year_calendar_revision(self):
        v=assess_calendar_versions_fixture("2027-01-01",self.calendar_events(),as_of_utc="2026-12-31T10:00:00Z")
        self.assertEqual(v["official_calendar_authority"],"UNVERIFIED")
    def test_calendar_late_revision_rejected(self):
        self.blocked("V2_LATE_CALENDAR_REVISION",assess_calendar_versions_fixture,
            "2027-01-01",self.calendar_events(),as_of_utc="2026-12-30T10:00:00Z")
    def test_calendar_conflict_rejected(self):
        e=self.calendar_events();e["TWSE"][1]["supersedes"]="wrong"
        self.blocked("V2_CALENDAR_VERSION_CONFLICT",assess_calendar_versions_fixture,
            "2027-01-01",e,as_of_utc="2026-12-31T10:00:00Z")
    def events(self):
        return [dict(event_id="one",isin="TW0002330008",symbol="2330",market="TWSE",
            event_type="LISTED",effective_date="2020-01-01",published_at_utc="2020-01-01T00:00:00Z",
            supersedes=None,receipt_sha256=H,history_complete=True),
            dict(event_id="two",isin="TW0002330008",symbol="2330",market="TWSE",
            event_type="SUSPENDED",effective_date="2026-11-20",published_at_utc="2026-11-20T00:00:00Z",
            supersedes="one",receipt_sha256=H,history_complete=True)]
    def test_lifecycle_suspension_does_not_terminate(self):
        v=validate_lifecycle_events_fixture(trading_date=T,events=self.events(),as_of_utc="2026-11-23T01:20:00Z")
        self.assertEqual(v["pit_coverage_status"],"BLOCKED_PIT_HISTORY_GAP")
    def test_lifecycle_missing_link_rejected(self):
        e=self.events();e[1]["supersedes"]="missing"
        self.blocked("PIT_EVENT_CHAIN_CONFLICT",validate_lifecycle_events_fixture,
            trading_date=T,events=e,as_of_utc="2026-11-23T01:20:00Z")
    def test_lifecycle_late_event_rejected(self):
        e=self.events();e[1]["published_at_utc"]="2026-11-24T00:00:00Z"
        self.blocked("PIT_LATE_OR_FUTURE_EVENT",validate_lifecycle_events_fixture,
            trading_date=T,events=e,as_of_utc="2026-11-23T01:20:00Z")
    def test_d0_observed_only(self):
        v=assess_d0_initialization_fixture(d0_date=T,observed_at_utc="2026-11-23T01:20:00Z",
            sha256=H,history_complete=False,prior_state_id=None)
        self.assertEqual(v["state_initialization"],"NOT_AUTHORIZED")
    def test_d0_cannot_retroactively_claim_history(self):
        self.blocked("PIT_D0_RETROSPECTIVE_AUTHORITY_FORBIDDEN",assess_d0_initialization_fixture,
            d0_date=T,observed_at_utc="2026-11-23T01:20:00Z",sha256=H,
            history_complete=True,prior_state_id=None)


class Batch1AR1CorrectiveTests(unittest.TestCase):
    def blocked(self, reason, fn, **kwargs):
        with self.assertRaises(V2Blocked) as error:fn(**kwargs)
        self.assertEqual(str(error.exception),reason)
    def markets(self):
        return {m:dict(issuer=m,market=m,system="STOCK_TRADING",year=2027,version="2027-v1",
            version_url=("https://www.twse.com.tw/holidaySchedule/2027" if m=="TWSE"
                         else "https://www.tpex.org.tw/holiday/2027"),receipt_sha256=H,
            published_at_utc="2026-12-01T00:00:00Z",observed_at_utc="2026-12-01T00:01:00Z",
            annual_status="CLOSED",event_coverage_complete=True,
            events=[dict(event_id=m+"-resume",kind="EMERGENCY",status="OPEN",
                effective_date="2027-01-04",published_at_utc="2027-01-03T00:00:00Z",
                observed_at_utc="2027-01-03T00:01:00Z",supersedes=None,receipt_sha256=H)])
            for m in ("TWSE","TPEX")}
    def calendar(self, markets=None):
        return assess_market_calendar_evidence_fixture(trading_date="2027-01-04",
            as_of_utc="2027-01-03T01:00:00Z",markets=self.markets() if markets is None else markets)
    def test_b2_cross_year_two_market_open_fixture_still_unverified(self):
        self.assertEqual(self.calendar()["official_calendar_authority"],"UNVERIFIED")
    def test_b2_wrong_stock_system(self):
        m=self.markets();m["TPEX"]["system"]="SETTLEMENT"
        self.blocked("V2_CALENDAR_IDENTITY_MISSING",self.calendar,markets=m)
    def test_b2_wrong_year(self):
        m=self.markets();m["TWSE"]["year"]=2026
        self.blocked("V2_CALENDAR_IDENTITY_MISSING",self.calendar,markets=m)
    def test_b2_non_exchange_url(self):
        m=self.markets();m["TPEX"]["version_url"]="https://example.invalid/2027"
        self.blocked("V2_CALENDAR_IDENTITY_MISSING",self.calendar,markets=m)
    def test_b2_event_coverage_unknown(self):
        m=self.markets();m["TPEX"]["event_coverage_complete"]=False
        self.blocked("V2_CALENDAR_EVENT_COVERAGE_UNKNOWN",self.calendar,markets=m)
    def test_b2_late_emergency(self):
        m=self.markets();m["TWSE"]["events"][0]["observed_at_utc"]="2027-01-04T02:00:00Z"
        self.blocked("V2_LATE_CALENDAR_REVISION",self.calendar,markets=m)
    def test_b2_amendment_order_reversed(self):
        m=self.markets();m["TWSE"]["events"][0]["published_at_utc"]="2026-11-30T00:00:00Z"
        self.blocked("V2_CALENDAR_VERSION_CONFLICT",self.calendar,markets=m)
    def test_b2_settlement_only_not_stock_open(self):
        m=self.markets();m["TPEX"]["events"]=[];m["TPEX"]["annual_status"]="SETTLEMENT_ONLY"
        self.blocked("V2_TRADING_DAY_CLOSED",self.calendar,markets=m)
    def baseline(self):
        return dict(d0_date="2026-11-23",security_level_complete=True,source_receipt_sha256=H,
            custody_ref="synthetic-custody",observed_at_utc="2026-11-23T00:00:00Z",
            markets={m:[dict(isin=i,symbol=s,cfi_code="ESVUFR",listing_effective_date="2020-01-01",
                receipt_sha256=H,lifecycle="ACTIVE")] for m,i,s in (("TWSE","TW0002330008","2330"),
                                              ("TPEX","TW0006488000","6488"))})
    def event(self):
        return dict(event_id="synthetic-transfer",isin="TW0002330008",symbol="2330",
            from_market="TWSE",to_market="TPEX",event_type="TRANSFERRED",
            effective_date="2026-11-23",published_at_utc="2026-11-23T00:10:00Z",
            observed_at_utc="2026-11-23T00:11:00Z",correction_sequence=0,
            supersedes=None,receipt_sha256=H,custody_ref="synthetic-custody",new_cfi_code=None)
    def pit(self,baseline=None,events=None):
        return assess_security_baseline_and_events_fixture(d0_date="2026-11-23",
            as_of_utc="2026-11-23T01:00:00Z",baseline=self.baseline() if baseline is None else baseline,
            events=[self.event()] if events is None else events)
    def test_b3_transfer_still_blocked_authority(self):
        self.assertEqual(self.pit()["pit_coverage_status"],"BLOCKED_PIT_HISTORY_GAP")
    def test_b3_missing_security_baseline(self):
        b=self.baseline();b["security_level_complete"]=False
        self.blocked("PIT_INITIAL_UNIVERSE_UNVERIFIED",self.pit,baseline=b)
    def test_b3_stale_d0_observation(self):
        b=self.baseline();b["observed_at_utc"]="2026-11-20T00:00:00Z"
        self.blocked("PIT_INITIAL_UNIVERSE_UNVERIFIED",self.pit,baseline=b)
    def test_b3_duplicate_cross_market_symbol(self):
        b=self.baseline();b["markets"]["TPEX"][0]["symbol"]="2330"
        self.blocked("PIT_CROSS_MARKET_DUPLICATE",self.pit,baseline=b)
    def test_b3_transfer_same_market(self):
        e=self.event();e["to_market"]="TWSE"
        self.blocked("PIT_TRANSFER_RECONCILIATION_FAILED",self.pit,events=[e])
    def test_b3_late_correction_event(self):
        e=self.event();e["observed_at_utc"]="2026-11-24T00:00:00Z"
        self.blocked("PIT_LATE_OR_FUTURE_EVENT",self.pit,events=[e])
    def test_b3_unlinked_correction(self):
        e=self.event();e["supersedes"]="unseen-event";e["correction_sequence"]=1
        self.blocked("PIT_EVENT_CHAIN_CONFLICT",self.pit,events=[e])
    def test_b3_invalid_cfi_change(self):
        e=self.event();e.update(event_type="CFI_CHANGED",to_market=None,new_cfi_code="CEVUFR")
        self.blocked("PIT_CFI_ATTRIBUTE_UNQUALIFIED",self.pit,events=[e])
    def test_b3_valid_cfi_change_still_unverified(self):
        e=self.event();e.update(event_type="CFI_CHANGED",to_market=None,new_cfi_code="ESVUFR")
        self.assertEqual(self.pit(events=[e])["security_source_authority"],"UNVERIFIED")
    def freshness(self):
        return dict(trading_date="2026-11-23",source_date="2026-11-23",
            publication_at_utc="2026-11-23T00:00:00Z",effective_date="2026-11-23",
            request_started_at_utc="2026-11-23T00:10:00Z",
            response_completed_at_utc="2026-11-23T00:11:00Z",
            retrieved_at_utc="2026-11-23T00:11:00Z",as_of_utc="2026-11-23T01:00:00Z",
            correction_sequence=0,correction_supersedes=None)
    def fresh(self,roles=None,previous="synthetic-state"):
        return assess_product_freshness_fixture(roles=self.freshness() if roles is None else roles,
            as_of_utc="2026-11-23T01:00:00Z",previous_state_id=previous)
    def test_b4_seven_roles_and_predecessor_still_unverified(self):
        self.assertEqual(self.fresh()["source_freshness_authority"],"UNVERIFIED")
    def test_b4_publication_unknown_not_retrieval(self):
        r=self.freshness();r["publication_at_utc"]=None
        self.blocked("V2_PUBLICATION_AUTHORITY_UNKNOWN",self.fresh,roles=r)
    def test_b4_late_retrieval(self):
        r=self.freshness();r["as_of_utc"]="2026-11-23T00:10:00Z"
        self.blocked("V2_FRESHNESS_TIME_ORDER",self.fresh,roles=r)
    def test_b4_missing_predecessor(self):
        self.blocked("V2_PREVIOUS_STATE_UNVERIFIED",self.fresh,previous=None)
    def test_b4_unlinked_correction(self):
        r=self.freshness();r["correction_sequence"]=1
        self.blocked("V2_CORRECTION_CHAIN_UNVERIFIED",self.fresh,roles=r)
    def test_b4_future_source_date(self):
        r=self.freshness();r["source_date"]="2026-11-24"
        self.blocked("V2_SOURCE_DATE_FUTURE",self.fresh,roles=r)


class P0V2OfflineTests(unittest.TestCase):
    def blocked(self, reason, fn, *args, **kwargs):
        with self.assertRaises(V2Blocked) as error:
            fn(*args, **kwargs)
        self.assertEqual(str(error.exception), reason)

    def test_date_mismatch_preserved_without_authority(self):
        result = receipt()
        self.assertEqual(result["source_update_date_raw"], "2026/11/20")
        self.assertEqual(result["source_update_date_parsed"], "2026-11-20")
        self.assertEqual(result["date_relation"], "DIFFERENT_NOMINAL_DATE")
        self.assertEqual(result["source_valid_for_trading_date"], "NOT_ESTABLISHED")
        self.assertEqual(result["production_credit"], 0)

    def test_date_equal_still_not_authoritative(self):
        result = receipt(source_update_date_raw="2026/11/23")
        self.assertEqual(result["date_relation"], "EQUAL_NOMINAL_DATE")
        self.assertEqual(result["date_semantics_authority"], "UNQUALIFIED")

    def test_raw_bytes_content_digest(self):
        result = receipt()
        self.assertEqual(result["response_bytes"], len(b"offline-fixture"))
        self.assertEqual(len(result["raw_body_sha256"]), 64)
        self.assertNotEqual(result["raw_body_sha256"], result["candidate_receipt_sha256"])

    def test_http_partial_rejected(self):
        self.blocked("V2_SOURCE_BYTES_INCOMPLETE", receipt, content_length=200)

    def test_unapproved_redirect_rejected(self):
        self.blocked("V2_SOURCE_TRANSPORT_UNQUALIFIED", receipt,
                     final_url="https://example.com")

    def test_invalid_endpoint_rejected(self):
        self.blocked("V2_SOURCE_ENDPOINT_NOT_ALLOWLISTED", receipt,
                     endpoint="https://example.com")

    def test_failed_http_rejected(self):
        self.blocked("V2_SOURCE_TRANSPORT_UNQUALIFIED", receipt, http_status=503)

    def test_fallback_rejected(self):
        self.blocked("V2_SOURCE_TRANSPORT_UNQUALIFIED", receipt, fallback_used=True)

    def test_naive_observation_rejected(self):
        self.blocked("V2_OBSERVATION_UTC_REQUIRED", receipt,
                     observed_at_utc="2026-11-23T01:20:00")

    def test_future_source_update_date_rejected(self):
        self.blocked("V2_SOURCE_UPDATE_DATE_FUTURE_TO_OBSERVATION", receipt,
                     source_update_date_raw="2026/12/01")

    def test_missing_classification_date_rejected(self):
        self.blocked("V2_CLASSIFICATION_UPDATE_DATE_MISSING", receipt,
                     source_update_date_raw=None)

    def test_closed_exchange_holiday_fixture_rejected(self):
        cal = calendar()
        cal["TWSE"]["status"] = "CLOSED"
        self.blocked("V2_TRADING_DAY_CLOSED", assess_calendar_fixture, T, cal)

    def test_unknown_calendar_rejected(self):
        cal = calendar()
        cal["TPEX"]["status"] = "UNKNOWN"
        self.blocked("V2_CALENDAR_UNKNOWN", assess_calendar_fixture, T, cal)

    def test_calendar_market_coverage_rejected(self):
        cal = calendar()
        del cal["TPEX"]
        self.blocked("V2_CALENDAR_COVERAGE_MISSING", assess_calendar_fixture, T, cal)

    def test_synthetic_pit_model_never_qualifies_official_history(self):
        result = assess()
        self.assertEqual(result["structural_model_status"], "PASS_OFFLINE_FIXTURE")
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
        self.assertFalse(result["full_market_coverage_qualified"])
        self.assertEqual(result["production_permit"], "NOT_ISSUED")
        self.assertEqual(result["cer081_credit"], 0)

    def test_missing_history_rejected(self):
        c = coverage()
        c["TPEX"]["model_history_complete"] = False
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess, cs=c)

    def test_missing_exchange_coverage_rejected(self):
        c = coverage()
        del c["TPEX"]
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess, cs=c)

    def test_missing_effective_date_rejected(self):
        r = rows()
        r[0]["effective_from"] = None
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess, rs=r)

    def test_delisted_before_target_rejected(self):
        r = rows()
        r[0]["effective_to_exclusive"] = "2026-10-01"
        self.blocked("PIT_EFFECTIVE_INTERVAL_MISMATCH", assess, rs=r)

    def test_cross_market_duplicate_symbol_rejected(self):
        r = rows()
        r[1]["symbol"] = r[0]["symbol"]
        self.blocked("PIT_CROSS_MARKET_DUPLICATE", assess, rs=r)

    def test_wrong_market_transfer_mapping_rejected(self):
        r = rows()
        r[1]["market"] = "TWSE"
        self.blocked("PIT_LISTING_MARKET_MISMATCH", assess, rs=r)

    def test_unknown_cfi_rejected(self):
        r = rows()
        r[0]["cfi_code"] = ""
        self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_noncommon_cfi_cannot_claim_eligible(self):
        r = rows()
        r[0]["cfi_code"] = "CEOIES"
        self.blocked("PIT_ELIGIBILITY_CONFLICT", assess, rs=r)

    def test_noncommon_cfi_excluded_with_marker(self):
        r = rows()
        r[0]["cfi_code"] = "CEOIES"
        r[0]["eligible"] = False
        result = assess(rs=r)
        self.assertEqual(result["offline_structural_candidate_symbols_only"], [("TPEX", "6488")])
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")

    def test_suspension_not_automatically_delisting(self):
        r = rows()
        r[0]["lifecycle"] = "SUSPENDED"
        result = assess(rs=r)
        self.assertIn(("TWSE", "2330"), result["offline_suspended_structural_candidates_only"])

    def test_terminated_symbol_cannot_claim_eligible(self):
        r = rows()
        r[0]["lifecycle"] = "TERMINATED"
        self.blocked("PIT_ELIGIBILITY_CONFLICT", assess, rs=r)

    def test_missing_event_id_rejected(self):
        r = rows()
        r[0]["source_event_id"] = ""
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess, rs=r)

    def test_incomplete_universe_rejected(self):
        c = coverage()
        c["TWSE"]["expected_symbols"].append("2317")
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess, cs=c)

    def test_snapshot_never_backfills_history(self):
        self.blocked("BLOCKED_PIT_HISTORY_GAP", assess_forward_snapshot,
                     snapshot_date=T, observed_at_utc="2026-11-23T01:20:00Z",
                     claimed_trading_date="2026-11-20", sha256=H)

    def test_same_day_snapshot_only_observed(self):
        result = assess_forward_snapshot(snapshot_date=T,
                                         observed_at_utc="2026-11-23T01:20:00Z",
                                         claimed_trading_date=T, sha256=H)
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
        self.assertEqual(result["production_permit"], "NOT_ISSUED")

    def test_snapshot_date_forgery_rejected(self):
        self.blocked("PIT_SNAPSHOT_DATE_UNATTESTED", assess_forward_snapshot,
                     snapshot_date="2026-11-22", observed_at_utc="2026-11-23T01:20:00Z",
                     claimed_trading_date=T, sha256=H)


    def test_incomplete_es_cfi_rejected(self):
        for code in ("ES", "ESV", "ESVU", "ESVUF"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_overlength_es_cfi_rejected(self):
        r = rows()
        r[0]["cfi_code"] = "ESVUFRX"
        self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_lowercase_cfi_rejected(self):
        for code in ("esvufr", "EsVUFR"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_numeric_cfi_rejected(self):
        r = rows()
        r[0]["cfi_code"] = "ESVU1R"
        self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_whitespace_cfi_rejected(self):
        for code in ("ESVUF ", " ESVUF", "ESVUFR "):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_unicode_cfi_lookalike_rejected(self):
        r = rows()
        r[0]["cfi_code"] = "ESＶUFR"
        self.blocked("PIT_CFI_UNKNOWN", assess, rs=r)

    def test_unknown_cfi_group_rejected(self):
        for code in ("QQQQQQ", "EXVUFR", "EPVUFR"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                self.blocked("PIT_CFI_GROUP_UNQUALIFIED", assess, rs=r)

    def test_unknown_es_attribute_positions_rejected(self):
        for code in ("ESQUFR", "ESVQFR", "ESVUQR", "ESVUFQ", "ESXUFR", "ESZZZZ"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                self.blocked("PIT_CFI_ATTRIBUTE_UNQUALIFIED", assess, rs=r)

    def test_invalid_etf_cfi_attributes_rejected(self):
        r = rows()
        r[1]["cfi_code"] = "CEVUFR"
        self.blocked("PIT_CFI_ATTRIBUTE_UNQUALIFIED", assess, rs=r)

    def test_valid_noncommon_fixture_cannot_claim_common(self):
        r = rows()
        r[1]["cfi_code"] = "CEOIES"
        r[1]["eligible"] = True
        self.blocked("PIT_ELIGIBILITY_CONFLICT", assess, rs=r)

    def test_valid_full_es_variants_still_not_authority(self):
        for code in ("ESVUFR", "ESVUFB", "ESNUFR", "ESRTOR"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                result = assess(rs=r)
                self.assertIn(("TWSE", "2330"), result["offline_structural_candidate_symbols_only"])
                self.assertEqual(result["historical_source_authority"], "UNVERIFIED")
                self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
                self.assertEqual(result["production_permit"], "NOT_ISSUED")

    def test_valid_noncommon_fixture_excluded_not_qualified(self):
        r = rows()
        r[1]["cfi_code"] = "CEOIES"
        r[1]["eligible"] = False
        result = assess(rs=r)
        self.assertEqual(result["offline_structural_candidate_symbols_only"], [("TWSE", "2330")])
        self.assertFalse(result["full_market_coverage_qualified"])
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
        self.assertEqual(result["production_credit"], 0)


    def test_five_qualification_layers_are_explicitly_separated(self):
        result = assess()
        self.assertEqual(result["qualification_scope"],
                         "SYNTHETIC_STRUCTURAL_FIXTURE_ONLY")
        self.assertEqual(result["CFI_FORMAT_VALID"], "PASS_LIMITED_OFFLINE_STRUCTURE")
        self.assertEqual(result["CFI_POSITION_DOMAIN_VALID"], "PASS_LIMITED_OFFLINE_STRUCTURE")
        self.assertEqual(result["CFI_FULL_COMBINATION_VALID"], "UNVERIFIED")
        self.assertEqual(result["CFI_INSTRUMENT_ASSIGNMENT_VALID"], "UNVERIFIED")
        self.assertEqual(result["PIT_UNIVERSE_VERIFIED"], "BLOCKED")

    def test_legacy_eligible_output_not_exported(self):
        result = assess()
        self.assertNotIn("eligible_fixture_symbols", result)
        self.assertNotIn("eligible_symbols", result)
        self.assertNotIn("official_eligible_symbols", result)
        self.assertIn("offline_structural_candidate_symbols_only", result)
        self.assertEqual(result["offline_structural_candidate_symbols_only"],
                         [("TPEX", "6488"), ("TWSE", "2330")])

    def test_position_valid_does_not_promote_full_combination(self):
        for code in ("ESVUFR", "ESVUFB", "ESNUFR", "ESRTOR"):
            with self.subTest(code=code):
                r = rows()
                r[0]["cfi_code"] = code
                result = assess(rs=r)
                self.assertEqual(result["CFI_POSITION_DOMAIN_VALID"],
                                 "PASS_LIMITED_OFFLINE_STRUCTURE")
                self.assertEqual(result["CFI_FULL_COMBINATION_VALID"], "UNVERIFIED")
                self.assertEqual(result["CFI_INSTRUMENT_ASSIGNMENT_VALID"],
                                 "UNVERIFIED")

    def test_instrument_assignment_never_inferred_from_isin_and_event_id(self):
        r = rows()
        r[0]["isin"] = "TW0002330008"
        r[0]["source_event_id"] = "synthetic-positive-event"
        result = assess(rs=r)
        self.assertEqual(result["CFI_INSTRUMENT_ASSIGNMENT_VALID"], "UNVERIFIED")
        self.assertEqual(result["historical_source_authority"], "UNVERIFIED")

    def test_pit_universe_not_qualified_by_complete_synthetic_history(self):
        result = assess()
        self.assertEqual(result["PIT_UNIVERSE_VERIFIED"], "BLOCKED")
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
        self.assertFalse(result["full_market_coverage_qualified"])
        self.assertNotIn("PIT_UNIVERSE_VERIFIED_PASS", result)

    def test_structural_candidate_cannot_issue_production_permit_or_credit(self):
        result = assess()
        self.assertEqual(result["production_permit"], "NOT_ISSUED")
        self.assertEqual(result["production_credit"], 0)
        self.assertEqual(result["cer081_credit"], 0)
        self.assertFalse(result["fallback_used"])

    def test_noncommon_candidate_stays_structural_only(self):
        r = rows()
        r[1]["cfi_code"] = "CEOIES"
        r[1]["eligible"] = False
        result = assess(rs=r)
        self.assertEqual(result["offline_structural_candidate_symbols_only"],
                         [("TWSE", "2330")])
        self.assertEqual(result["CFI_FULL_COMBINATION_VALID"], "UNVERIFIED")
        self.assertEqual(result["CFI_INSTRUMENT_ASSIGNMENT_VALID"], "UNVERIFIED")
        self.assertEqual(result["PIT_UNIVERSE_VERIFIED"], "BLOCKED")

    def test_forward_snapshot_has_no_inherited_cfi_qualification(self):
        result = assess_forward_snapshot(
            snapshot_date=T, observed_at_utc="2026-11-23T01:20:00Z",
            claimed_trading_date=T, sha256=H)
        self.assertEqual(result["qualification_scope"], "SYNTHETIC_OBSERVATION_ONLY")
        for key in ("CFI_FORMAT_VALID", "CFI_POSITION_DOMAIN_VALID",
                    "CFI_FULL_COMBINATION_VALID", "CFI_INSTRUMENT_ASSIGNMENT_VALID"):
            with self.subTest(key=key):
                self.assertEqual(result[key], "UNVERIFIED")
        self.assertEqual(result["PIT_UNIVERSE_VERIFIED"], "BLOCKED")
        self.assertEqual(result["production_permit"], "NOT_ISSUED")
        self.assertEqual(result["production_credit"], 0)
        self.assertEqual(result["cer081_credit"], 0)

    def test_no_fixture_result_contains_official_validity_marker(self):
        r = assess()
        self.assertEqual(r["structural_model_status"], "PASS_OFFLINE_FIXTURE")
        serialized = repr(r)
        self.assertNotIn("OFFICIAL_VALID", serialized)
        self.assertNotIn("PIT_UNIVERSE_VERIFIED': 'PASS", serialized)
        self.assertEqual(r["CFI_FULL_COMBINATION_VALID"], "UNVERIFIED")


class F01RecoveryTests(unittest.TestCase):
    """Explicit synthetic D0 state and transition oracles; no source authority."""

    def setUp(self):
        self.fixture = Batch1AR1CorrectiveTests()
        self.baseline = self.fixture.baseline()

    def chain(self, *kinds):
        events = []
        market = "TWSE"
        for i, kind in enumerate(kinds):
            e = self.fixture.event()
            target = ("TPEX" if market == "TWSE" else "TWSE") if kind == "TRANSFERRED" else None
            e.update(event_id="synthetic-" + str(i), event_type=kind, from_market=market,
                     to_market=target, supersedes=events[-1]["event_id"] if events else None)
            events.append(e)
            if target is not None:
                market = target
        return events

    def run_fixture(self, events):
        return self.fixture.pit(baseline=self.baseline, events=events)

    def rejected(self, events, reason="PIT_EVENT_TRANSITION_CONFLICT"):
        with self.assertRaisesRegex(V2Blocked, "^" + reason + "$"):
            self.run_fixture(events)

    def test_legal_suspend_resume(self):
        result = self.run_fixture(self.chain("SUSPENDED", "RESUMED"))
        self.assertEqual(result["offline_lifecycle_states_only"]["TW0002330008"], "ACTIVE")
        self.assertEqual(result["pit_coverage_status"], "BLOCKED_PIT_HISTORY_GAP")
        self.assertEqual(result["production_credit"], 0)

    def test_first_resume_rejected(self):
        self.rejected(self.chain("RESUMED"))

    def test_repeated_suspend_rejected(self):
        self.rejected(self.chain("SUSPENDED", "SUSPENDED"))

    def test_repeated_resume_rejected(self):
        self.rejected(self.chain("SUSPENDED", "RESUMED", "RESUMED"))

    def test_terminal_state_rejects_every_event(self):
        for kind in ("RESUMED", "SUSPENDED", "TRANSFERRED", "TERMINATED", "CFI_CHANGED"):
            with self.subTest(kind=kind):
                events = self.chain("TERMINATED", kind)
                if kind == "CFI_CHANGED":
                    events[-1]["new_cfi_code"] = "ESVUFR"
                self.rejected(events)

    def test_unknown_d0_rejected(self):
        for state in (None, "UNKNOWN", "RESUMED", "TRANSFERRED", ""):
            with self.subTest(state=state):
                self.baseline["markets"]["TWSE"][0]["lifecycle"] = state
                self.rejected([], "PIT_D0_STATE_UNVERIFIED")

    def test_missing_d0_state_rejected(self):
        del self.baseline["markets"]["TWSE"][0]["lifecycle"]
        self.rejected([], "PIT_BASELINE_SECURITY_SCHEMA")

    def test_d0_suspended_can_resume(self):
        self.baseline["markets"]["TWSE"][0]["lifecycle"] = "SUSPENDED"
        self.assertEqual(self.run_fixture(self.chain("RESUMED"))["offline_lifecycle_states_only"]
                         ["TW0002330008"], "ACTIVE")

    def test_d0_suspended_cannot_suspend(self):
        self.baseline["markets"]["TWSE"][0]["lifecycle"] = "SUSPENDED"
        self.rejected(self.chain("SUSPENDED"))

    def test_d0_terminal_cannot_resume(self):
        self.baseline["markets"]["TWSE"][0]["lifecycle"] = "TERMINATED"
        self.rejected(self.chain("RESUMED"))

    def test_transfer_preserves_suspension(self):
        result = self.run_fixture(self.chain("SUSPENDED", "TRANSFERRED"))
        self.assertEqual(result["offline_lifecycle_states_only"]["TW0002330008"], "SUSPENDED")
        self.assertEqual(result["transfer_pairs_structural_only"], 1)

    def test_resume_after_suspended_transfer(self):
        result = self.run_fixture(self.chain("SUSPENDED", "TRANSFERRED", "RESUMED"))
        self.assertEqual(result["offline_lifecycle_states_only"]["TW0002330008"], "ACTIVE")

    def test_active_transfer_cannot_enable_resume(self):
        self.rejected(self.chain("TRANSFERRED", "RESUMED"))

    def test_transfer_back_preserves_state(self):
        result = self.run_fixture(self.chain("TRANSFERRED", "TRANSFERRED", "SUSPENDED"))
        self.assertEqual(result["offline_lifecycle_states_only"]["TW0002330008"], "SUSPENDED")

    def test_illegal_transfer_markets(self):
        for target in (None, "TWSE", "UNKNOWN"):
            with self.subTest(target=target):
                events = self.chain("TRANSFERRED"); events[0]["to_market"] = target
                self.rejected(events, "PIT_TRANSFER_RECONCILIATION_FAILED")

    def test_wrong_market_after_transfer(self):
        events = self.chain("TRANSFERRED", "SUSPENDED"); events[1]["from_market"] = "TWSE"
        self.rejected(events, "PIT_TRANSFER_RECONCILIATION_FAILED")

    def test_event_replay(self):
        events = self.chain("SUSPENDED"); events.append(dict(events[0]))
        self.rejected(events, "PIT_EVENT_IDENTITY_OR_CUSTODY")

    def test_missing_custody_and_digest(self):
        for field in ("custody_ref", "receipt_sha256"):
            with self.subTest(field=field):
                events = self.chain("SUSPENDED"); events[0][field] = ""
                self.rejected(events, "PIT_EVENT_IDENTITY_OR_CUSTODY")

    def test_unknown_event(self):
        self.rejected(self.chain("UNKNOWN"), "PIT_EVENT_IDENTITY_OR_CUSTODY")

    def test_boundary_equal_cutoff_and_d0(self):
        events = self.chain("SUSPENDED")
        events[0].update(published_at_utc="2026-11-23T00:00:00Z",
                         observed_at_utc="2026-11-23T01:00:00Z")
        self.assertEqual(self.run_fixture(events)["event_structure"], "PASS_OFFLINE_FIXTURE")

    def test_event_before_d0_observation(self):
        events = self.chain("SUSPENDED"); events[0]["published_at_utc"] = "2026-11-22T23:59:59Z"
        self.rejected(events, "PIT_EVENT_CHAIN_CONFLICT")

    def test_observation_order_reversal(self):
        events = self.chain("SUSPENDED", "RESUMED")
        events[0]["observed_at_utc"] = "2026-11-23T00:12:00Z"
        self.rejected(events, "PIT_EVENT_CHAIN_CONFLICT")

    def test_cfi_change_preserves_suspension(self):
        events = self.chain("SUSPENDED", "CFI_CHANGED")
        events[-1]["new_cfi_code"] = "ESVUFR"
        self.assertEqual(self.run_fixture(events)["offline_lifecycle_states_only"]
                         ["TW0002330008"], "SUSPENDED")

    def test_all_d0_transition_boundaries(self):
        allowed = {"ACTIVE": {"SUSPENDED": "SUSPENDED", "TERMINATED": "TERMINATED",
                               "TRANSFERRED": "ACTIVE", "CFI_CHANGED": "ACTIVE"},
                   "SUSPENDED": {"RESUMED": "ACTIVE", "TERMINATED": "TERMINATED",
                                  "TRANSFERRED": "SUSPENDED", "CFI_CHANGED": "SUSPENDED"},
                   "TERMINATED": {}}
        for state, transitions in allowed.items():
            for kind in ("SUSPENDED", "RESUMED", "TERMINATED", "TRANSFERRED", "CFI_CHANGED"):
                with self.subTest(state=state, kind=kind):
                    self.baseline["markets"]["TWSE"][0]["lifecycle"] = state
                    events = self.chain(kind)
                    if kind == "CFI_CHANGED":
                        events[0]["new_cfi_code"] = "ESVUFR"
                    if kind in transitions:
                        self.assertEqual(self.run_fixture(events)["offline_lifecycle_states_only"]
                                         ["TW0002330008"], transitions[kind])
                    else:
                        self.rejected(events)

    def test_one_second_after_cutoff(self):
        events = self.chain("SUSPENDED"); events[0]["observed_at_utc"] = "2026-11-23T01:00:01Z"
        self.rejected(events, "PIT_LATE_OR_FUTURE_EVENT")

    def test_effective_order_reversal(self):
        events = self.chain("SUSPENDED", "RESUMED")
        events[0]["effective_date"] = "2026-11-24"
        for e in events:
            e.update(published_at_utc="2026-11-24T00:00:00Z", observed_at_utc="2026-11-24T00:01:00Z")
        with self.assertRaisesRegex(V2Blocked, "^PIT_EVENT_CHAIN_CONFLICT$"):
            assess_security_baseline_and_events_fixture(d0_date=T, as_of_utc="2026-11-24T01:00:00Z",
                                                        baseline=self.baseline, events=events)


class F03RecoveryTests(unittest.TestCase):
    """Content-bound synthetic receipt prefix, not authenticated market history."""

    def seal(self, receipt):
        import hashlib
        import json
        content = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
        receipt["receipt_sha256"] = hashlib.sha256(json.dumps(
            content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return receipt

    def chain(self, count=3):
        chain = []
        for i in range(count):
            roles = Batch1AR1CorrectiveTests().freshness()
            roles.update(correction_sequence=i, correction_supersedes=chain[-1]["receipt_id"] if chain else None,
                         publication_at_utc=f"2026-11-23T00:{i * 10:02d}:00Z",
                         request_started_at_utc=f"2026-11-23T00:{i * 10 + 1:02d}:00Z",
                         response_completed_at_utc=f"2026-11-23T00:{i * 10 + 2:02d}:00Z",
                         retrieved_at_utc=f"2026-11-23T00:{i * 10 + 2:02d}:00Z",
                         as_of_utc=f"2026-11-23T00:{i * 10 + 3:02d}:00Z")
            chain.append(self.seal(dict(receipt_id=f"synthetic-receipt-{i}",
                previous_digest=chain[-1]["receipt_sha256"] if chain else None,
                product_identity="synthetic-TWSE-daily", data_scope="synthetic-2026-11-23",
                roles=roles)))
        return chain

    def assess(self, chain, **overrides):
        args = dict(roles=chain[-1]["roles"], as_of_utc=chain[-1]["roles"]["as_of_utc"],
                    previous_state_id=chain[-2]["receipt_id"] if len(chain) > 1 else "synthetic-state",
                    product_identity="synthetic-TWSE-daily", data_scope="synthetic-2026-11-23",
                    correction_chain=chain)
        args.update(overrides)
        return assess_product_freshness_fixture(**args)

    def rejected(self, chain, **overrides):
        with self.assertRaisesRegex(V2Blocked, "^V2_CORRECTION_CHAIN_UNVERIFIED$"):
            self.assess(chain, **overrides)

    def test_legal_each_visible_prefix(self):
        chain = self.chain()
        for i in range(1, 4):
            with self.subTest(length=i):
                result = self.assess(chain[:i])
                self.assertEqual(result["time_structure"], "PASS_OFFLINE_FIXTURE")
                self.assertEqual(result["previous_state_authority"], "UNVERIFIED")
                self.assertEqual(result["production_credit"], 0)

    def test_missing_chain(self):
        self.rejected(self.chain(), correction_chain=None)

    def test_empty_chain(self):
        self.rejected(self.chain(), correction_chain=[])

    def test_missing_actual_predecessor(self):
        chain = self.chain(); del chain[1]
        self.rejected(chain)

    def test_ghost_predecessor(self):
        chain = self.chain(); chain[-1]["roles"]["correction_supersedes"] = "ghost"
        self.seal(chain[-1]); self.rejected(chain)

    def test_wrong_previous_state_id(self):
        self.rejected(self.chain(), previous_state_id="ghost")

    def test_missing_previous_state_id(self):
        self.rejected(self.chain(), previous_state_id=None)

    def test_wrong_previous_digest(self):
        chain = self.chain(); chain[-1]["previous_digest"] = H
        self.seal(chain[-1]); self.rejected(chain)

    def test_tampered_receipt_digest(self):
        chain = self.chain(); chain[0]["receipt_sha256"] = H
        self.rejected(chain)

    def test_content_mutation_without_reseal(self):
        chain = self.chain(); chain[0]["roles"]["source_date"] = "2026-11-22"
        self.rejected(chain)

    def test_cross_product(self):
        chain = self.chain(); chain[-1]["product_identity"] = "synthetic-TPEX-daily"
        self.seal(chain[-1]); self.rejected(chain)

    def test_cross_scope(self):
        chain = self.chain(); chain[-1]["data_scope"] = "synthetic-other-day"
        self.seal(chain[-1]); self.rejected(chain)

    def test_missing_identity_or_scope(self):
        for key in ("product_identity", "data_scope"):
            with self.subTest(key=key):
                self.rejected(self.chain(), **{key: None})

    def test_duplicate_sequence(self):
        chain = self.chain(); chain[-1]["roles"]["correction_sequence"] = 1
        self.seal(chain[-1]); self.rejected(chain)

    def test_decreasing_sequence(self):
        chain = self.chain(); chain[-1]["roles"]["correction_sequence"] = 0
        self.seal(chain[-1]); self.rejected(chain)

    def test_replayed_receipt_id(self):
        chain = self.chain(); chain[-1]["receipt_id"] = chain[0]["receipt_id"]
        self.seal(chain[-1]); self.rejected(chain)

    def test_publication_order_reversal(self):
        chain = self.chain(); chain[-1]["roles"]["publication_at_utc"] = "2026-11-23T00:00:00Z"
        self.seal(chain[-1]); self.rejected(chain)

    def test_request_before_predecessor_retrieval(self):
        chain = self.chain(); chain[-1]["roles"].update(
            publication_at_utc="2026-11-23T00:10:00Z", request_started_at_utc="2026-11-23T00:11:00Z")
        self.seal(chain[-1]); self.rejected(chain)

    def test_late_correction_rejected_at_historical_cutoff(self):
        chain = self.chain()
        with self.assertRaisesRegex(V2Blocked, "^V2_FRESHNESS_TIME_ORDER$"):
            self.assess(chain, as_of_utc=chain[0]["roles"]["as_of_utc"])

    def test_future_chain_cannot_contaminate_historical_prefix(self):
        chain = self.chain()
        self.rejected(chain, roles=chain[0]["roles"], as_of_utc=chain[0]["roles"]["as_of_utc"])
        self.assertEqual(self.assess(chain[:1])["time_structure"], "PASS_OFFLINE_FIXTURE")

    def test_conflicting_fork(self):
        chain = self.chain(); chain[-1]["roles"]["correction_supersedes"] = chain[0]["receipt_id"]
        chain[-1]["previous_digest"] = chain[0]["receipt_sha256"]
        self.seal(chain[-1]); self.rejected(chain)

    def test_incomplete_root(self):
        self.rejected(self.chain()[1:])

    def test_missing_receipt_field(self):
        chain = self.chain(); del chain[0]["previous_digest"]
        self.rejected(chain)

    def test_current_roles_must_match_tip(self):
        chain = self.chain(); roles = dict(chain[-1]["roles"], source_date="2026-11-22")
        self.rejected(chain, roles=roles)

    def test_cross_trading_date(self):
        chain = self.chain(); chain[-1]["roles"]["trading_date"] = "2026-11-24"
        self.seal(chain[-1]); self.rejected(chain)

    def test_boundary_retrieval_equals_as_of(self):
        chain = self.chain(); chain[-1]["roles"]["as_of_utc"] = chain[-1]["roles"]["retrieved_at_utc"]
        self.seal(chain[-1])
        self.assertEqual(self.assess(chain)["time_structure"], "PASS_OFFLINE_FIXTURE")

    def test_malformed_predecessor_time_is_unverified_chain(self):
        chain = self.chain(); chain[0]["roles"]["publication_at_utc"] = None
        self.seal(chain[0]); self.rejected(chain)

    def test_reordered_chain_rejected(self):
        chain = self.chain(); chain[0], chain[1] = chain[1], chain[0]
        self.rejected(chain)


if __name__ == "__main__":
    unittest.main()
