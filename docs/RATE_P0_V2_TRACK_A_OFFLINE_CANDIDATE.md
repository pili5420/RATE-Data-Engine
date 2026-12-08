# RATE V11 P0 V2 | Track A minimal offline candidate

Owner authorization: AUTHORIZE_RATE_V11_P0_V2_TRACK_A_OFFLINE_ENGINEERING_AND_TRACK_B_GCP_READ_ONLY_PREFLIGHT
Scope: V2_SOURCE_AND_PIT_OFFLINE_CANDIDATE_ONLY
Frozen main parent: 0334d18bde3bbc8ba0176ab2a51a5d07881e2bd7
Unchanged reference PR #224: 199a1f525c2afe2b3ada0453db28bf84f6150e0e
Unchanged reference PR #225: 6df415257ab9a1204d87d8255f80230c126b74ae
NO_AUTO_NEXT: TRUE

## Strict non-production boundary

This candidate is a structural offline model. It performs no real official-source requests and no official-calendar validation. Caller-supplied bytes, timestamps, proof-shaped digests, market calendars and event completeness fields are **UNTRUSTED FIXTURES**. A passing model result is NOT official historical truth, Source-of-Record approval, Clock/Custody qualification or Production.

- DC01 = BLOCKED; SC01 = ACCEPTED_ENGINEERING_ONLY; SC02_RUNTIME = NOT_QUALIFIED.
- P0_D_ADMISSION = BLOCKED; PRODUCTION_CREDIT = 0; CER081_CREDIT = 0.
- The V1 STALE_OR_FUTURE_CATALOGUE gate remains unchanged and binding, including original failures.
- Frozen V1 Freshness, full-market policy and trading-day gate are neither overwritten nor waived.
- Route B 09:30/12:00 public-official PARTIAL_VALID restrictions remain: no current-price trigger, intraday Top30 reranking, Stage/MHE, or AI paper-execution upgrade.
- Two-symbol synthetic test universe is for negative-test behavior, never a Top30 or full-market substitute.
- Source/update date equality, by itself, is neither V1 override nor V2 admission authority.

## Isolated candidate modules

1. src/p0_v2_date_semantics.py: build_source_receipt retains source_update_date_raw exactly as supplied, parses source-update and trading dates separately, requires allowlisted endpoint, HTTP 200, complete byte count, no redirect/fallback, UTC timestamp, and a deterministic fixture digest. Source provenance explicitly remains UNVERIFIED_OFFLINE_FIXTURE; effective_from and publication_time are never inferred from observation.
2. assess_calendar_fixture: structural two-exchange OPEN model with digest-shaped receipts. Neither opening status nor emergency closure is authenticated by the model.
3. src/p0_v2_pit_universe.py: assess_pit_model verifies both-market fixture coverage, synthetic effective intervals, CFI ES ordinary/common equity and normal listing, event ID, synthetic receipt hash, duplicate and transfer conflicts, non-common exclusion, suspension-not-delisting and terminal status. A model PASS always has pit_coverage_status BLOCKED_PIT_HISTORY_GAP and production_permit NOT_ISSUED: synthetic completeness cannot prove historical Source-of-Record completeness.
4. assess_forward_snapshot: a claimed effective date earlier/later than its nominal observed Taipei date is rejected. A same-day fixture yields OBSERVED_ONLY_OFFLINE and never PIT PASS.

No module connects to V1 live admission, production Source/State/Ledger, Scheduler or Cloud resources. No prior 19:30 failure is reclassified.

## Negative test matrix

- Source Date mismatch and equality both withheld from official authority.
- Incomplete HTTP response, failure, redirect, fallback and unallowlisted endpoint rejected.
- Missing classification date, future nominal update date and naive observed timestamp rejected.
- Missing/closed/unknown exchange calendar blocked.
- Missing synthetic history, market coverage, effective interval and event ID blocked.
- Cross-market duplicate/transfer, CFI unknown, non-common passed as common, delisting outside the target interval, incomplete symbol list blocked.
- Suspension does not silently imply termination.
- Prospective observation cannot backfill retrospective eligibility.
- Every successful fixture still emits no Production permit or CER-081 credit.

Targeted validation: python -m unittest tests.test_p0_v2_offline -v

## Open authority gaps and independent review

- Official TWSE/TPEx definition and authoritative effective interpretation of the ISIN Date Stock Updated label.
- Complete date-effective event history covering listing, delisting, market transfers, CFI changes and suspensions/resumptions.
- Independently authenticated historical observation, event completeness, correction/revision cutoff and exchange closure authority.
- Trusted acquisition clock, immutable raw receipts, Store and independent verification.
- Formal Owner Change Control before any replacement of Frozen V1 or adoption of Source Authority V2.

Track A completion is READY_FOR_INDEPENDENT_P0_V2_TRACK_A_ENGINEERING_REVIEW only after PR exact-head Linux/Windows CI success. The independent reviewer must check this candidate's fail-closed limits; no auto-merge or Production.

NO_AUTO_NEXT=TRUE — stop at one bounded offline engineering batch.

## Batch 1A isolated extension (local candidate)

Authorization: AUTHORIZE_RATE_V11_PR226_BATCH1A_ISOLATED_OFFLINE_ENGINEERING_ONLY.
Starting head: 51618f906e18364f581f693602f525719337e16f. This
extension stays in the two candidate modules, the existing offline test file,
and this document. It does not change the frozen main or PR #226 remotely.

The additional calendar version model requires two market event chains and a
separate as-of cutoff, including dates across a year boundary. It rejects
missing revisions, unknown/closed status, late publications and conflicting
supersession. The PIT event model requires a complete fixture chain from LISTED,
valid transitions, distinct event IDs, source-shaped digests and no cross-market
active duplicate. It cannot prove official event completeness. Prospective D0
accepts only a caller-supplied fixture digest and refuses historical or state
initialization authority.

Seven time roles stay separate: trading date, source update date, publication
time, retrieval time, effective-from, effective-to-exclusive and observation
time. The freshness receipt checker validates structural fields, pinned URL,
bytes/hash shape and as-of ordering; it rejects late receipts, unknown
publication and corrections without independent authority. A structural PASS
always retains UNVERIFIED authority, NOT_ISSUED Production permit and zero credit.

Work A B1–B8 original documents were not present in the supplied context or
located workspace. The eight user-specified Batch 1A engineering subjects are
mapped provisionally in the external Owner report; this is not a claim of
byte-exact B1–B8 source-text traceability. Python 3.12 local tests passed;
Python 3.11 runtime was not installed locally, so execution compatibility on
3.11 remains unverified pending a permitted offline interpreter environment.

## Batch 1A R1 targeted B2/B3/B4 correction (local candidate only)

Starting local commit: cb7c11d848785347408957f86b2e8cacdda6c542.
The verified Work A B1–B8 package governs this correction. No source product
was fetched; fixture URLs, digest shapes, asserted event completeness and
custody references are synthetic claims and never authoritative receipts.

`assess_market_calendar_evidence_fixture` requires distinct TWSE and TPEx stock
system identity, year/version/URL and observed annual receipt for the target
year. It accepts only exchange-host-shaped fixture URLs, requires explicit
event-coverage assertion, orders amendments/emergency events by publication,
observation and supersession, and rejects closed/unknown/settlement-only days.
The exchange-specific emergency inventory is still externally unverified.

`assess_security_baseline_and_events_fixture` requires a same-D0 security-level
two-market ordinary-share/CFI baseline with receipt and custody reference. It
checks duplicate identities, event IDs, effective and observed cutoffs,
correction sequence/supersession, CFI changes and market-transfer direction.
These structure checks do not establish full historical or prospective PIT
coverage; outputs retain BLOCKED_PIT_HISTORY_GAP and zero credit.

`assess_product_freshness_fixture` separately requires trading/source dates,
publication/effective dates, request-start/body-completion/retrieval UTC,
explicit as-of, correction sequence and predecessor reference. It rejects
unknown publication, future source/effective dates, late observations and
unlinked corrections. A caller-supplied predecessor ID is not verified State.
No publication SLA, official product freshness or historical PASS is inferred.

All three interfaces are offline fixture validators. They make no call into
Frozen V1 or Production State/Ledger. Python 3.12 isolated test module contains
the original 67 tests plus R1 boundary tests. Python 3.11 execution awaits an
independently permitted CI run; workflow remains unchanged.

Final local Python 3.12 module result: 90/90 (67 inherited, 23 R1). One
intermediate negative-test run failed because the expected CFI reason code was
the wrapper label instead of the existing attribute validator's code; its log
is preserved and the test expectation was corrected. This did not change the
underlying CFI rejection behavior.

## F01/F03 isolated recovery candidate (2026-12-08)

Permit: RATE_V11_PR226_F01_F03_RECOVERY_20261208_01. Starting snapshot:
40c17131e261a01bccd0d4f1cbd9bd1e8facc77e, tree
a44899c2383785ce44bdf6e4b8d9776c3fc2076e. No Git operations or commit creation.
The candidate tree is computed offline from Git object bytes and is not a commit.

F01 requires each B3 baseline security to carry an explicit `lifecycle` of
ACTIVE, SUSPENDED or TERMINATED. Missing/unknown D0 fails closed. RESUMED and
TRANSFERRED are events, not inferred D0 states. ACTIVE may suspend, terminate,
transfer or change CFI. SUSPENDED may resume, terminate, transfer or change CFI.
TERMINATED accepts no subsequent event. Transfer retains suspension and changes
only the market; resumption produces ACTIVE. All receipt, custody, identity,
supersession and CFI checks remain required. Publication cannot precede the D0
observation, and effective/observation order cannot move backwards. Returned
`offline_lifecycle_states_only` is synthetic state, never an official PIT universe.

The original 90 test methods and their expectations are preserved. The B3
positive baseline helper now explicitly declares ACTIVE rather than leaving its
initial state unstated. New negative tests reject that missing state and unknown
states; this additional fixture evidence is not a waiver of the D0 requirement.

F03 correction calls must supply `product_identity`, `data_scope` and a
`correction_chain` list containing the complete visible receipt prefix, including
the current receipt. Each receipt has exactly `receipt_id`, `receipt_sha256`,
`previous_digest`, `product_identity`, `data_scope` and `roles`. The SHA-256 binds
UTF-8 JSON of all fields except `receipt_sha256`, with sorted keys and compact
separators (Python json.dumps defaults otherwise). These are synthetic content
bindings; they do not authenticate external custody or official source issuance.

The root has correction sequence zero and no predecessor/digest. Every later
receipt links to the actual preceding ID and digest, strictly increases the
sequence, retains product/scope/trading date, and cannot reverse publication,
retrieval/request or as-of order. The requested roles must equal the tip, and
`previous_state_id` must identify its actual predecessor. Missing, tampered,
forked, replayed or incomplete chains fail with V2_CORRECTION_CHAIN_UNVERIFIED.
Existing input/time errors retain their reason codes. A non-correction legacy
call without a chain remains an UNVERIFIED structural fixture, not verified State.

Historical callers provide the prefix visible at their explicit as-of; this
validator does not select versions or silently remove future evidence. Late
corrections cannot validate an earlier request. Existing Logical Event ID,
Version ID, Correction Sequence, Previous Version Reference and visible-version
contracts are not redefined; F02's original disposition is unchanged. The seven
date/time roles and Date Stock Updated observation-only boundary remain intact.

Before-fix reproduction, the single formal regression log, complete inventories,
diff, file manifests and offline tree identity are delivered outside source in
the permit-specific evidence package. No official source, network, Production,
CER-081, G05/G06/G07 or final Batch1A acceptance is implied. Formal commit/PR/CI
binding and independent Work A review remain separately authorized work.
