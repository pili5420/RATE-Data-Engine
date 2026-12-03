# Four-source offline integration

Base: `43ac22c03f03a5a5735ccf15af48daccfab29296`.
Authorization: `AUTHORIZE_RATE_V11_FOUR_SOURCE_AUTOMATION_OFFLINE_INTEGRATION`.

## G01–G05

- G01: `acquisition_plan` fixes datasets 11549/11370/11672/11369, exact
  TWSE/TPEx CSV endpoints, 20 MB per source, private root
  `D:\RATE-P0-V2\T1-Evidence`, no overwrite, and a maximum 90-day retention
  (shorter source terms prevail). `MockTransport` is an in-memory implementation;
  there is deliberately no HTTP implementation or raw persistence writer.
- G02/G03: `collect_local` reads explicit filenames under a private root outside
  Git repositories. It checks UTF-8 CSV schema, ROC dates, hashes, source URL
  metadata, duplicate keys, finite numeric values, missing markers, OHLC bounds,
  index differences and market breadth. It is separate from Synthetic Replay.
  `REAL_LOCAL` has `synthetic=false`; generated mock packets are `TEST_FIXTURE`.
- G04: project current-date indices, the established 2330/6488 samples and TPEx
  breadth. Preserve nulls; never turn ex-rights/ex-dividend text into zero.
  Exclude TPEx summary amount/volume fields whose scale units are not evidenced.
  Missing sample quotes do not become fabricated observations. Security row
  counts are not company counts or full-universe coverage claims.
- G05: `write_local_handoff` revalidates originals and writes only derivatives
  to a private outbox, using exclusive create. Its compatible keys include
  `target_date`, `target_cadence`, `validated_at`, `classification`, `sources`,
  `current_observations`, the safety flags and credits from the accepted handoff.
  `report_factory_input` reuses the existing ten `19:30` section groups. Only
  Close Validation receives observations; decision chapters remain unavailable.
  This prepares inputs, not a newly generated or delivered report.

Each source fails independently with a stable reason and no private exception
payload. A stale source has no current observations. URL and local SHA-256 are
evidence of the inspected capture, not independent certification of official
authenticity. `acquired_at` and `published_at` remain null when unknown. Capture
metadata is never replaced by a requested target date or file timestamp.

## Offline entrypoint

Create an external JSON manifest mapping the four IDs to existing CSV basenames.
Keep the manifest, raw files and outbox outside this repository. Windows browser
`Zone.Identifier` HostUrl metadata is required; the portable test harness uses
equivalent generated sidecars. Missing metadata blocks that source, not all four.

```text
python -B -m scripts.build_four_source_handoff --source-root PRIVATE_ROOT --manifest PRIVATE_MANIFEST --target-date YYYY-MM-DD --outbox PRIVATE_OUTBOX
```

The outbox must already exist and differ from the raw directory. An existing
handoff is not overwritten. No CLI mode performs network acquisition. Do not
rerun the accepted 2026-12-03 report as part of this integration.

## Test boundary

Tests generate tiny, clearly named fixtures; no private originals or accepted
market report values are committed. Mock tests block socket creation. The
real-local boundary test uses generated temporary files to verify entrypoint
semantics only, and does not claim official acquisition. CI checks the exact
commit on Linux and Windows and runs the existing report, timing, scheduler,
catalogue and source-adapter regression suites.

## Remaining G06 / Runtime work

1. Obtain the separate Runtime/source-access authorization and confirm source
   terms, endpoint behavior, retention deadline enforcement and private storage.
2. Implement an authorized HTTP transport with timeouts, redirect rejection,
   byte limits and actual acquisition timestamps; preserve official publication
   time only if evidenced. Add no-overwrite private storage with retention expiry.
3. Bind the private derivative outbox to the real Work consumer and validate its
   receiver acknowledgment/idempotency. Local output is not delivery proof.
4. Authorize deployment, actual 19:30 triggering and independent 19:45 delivery
   receipts separately. Confirm formal source/calendar/universe authority before
   promoting observational data to any Production gate.

No merge, deployment, schedule activation, Production mutation or credit is
provided here. `PRODUCTION_CREDIT=0`, `CER081_CREDIT=0`, `NO_AUTO_NEXT=true`.
