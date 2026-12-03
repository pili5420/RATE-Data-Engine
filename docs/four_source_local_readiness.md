# Four-source first-live local readiness

Authorization: AUTHORIZE_RATE_V11_FOUR_SOURCE_FIRST_LIVE_READINESS_ONLY.
Base: dce1348ee418f7c04d43c9299eb1c43fee631788.

This candidate adds a SQLite EvidenceStore and a single-host qualification entry
point. SQLite is NOT the selected Architecture D Production Store. There is no
new scheduler, cloud resource, deployment, live permission issuer or remote Work
HTTP receiver. Accepted CSV validation, transport and handoff projection are reused.

## Entry point

Run from the repository using Python 3.12:

```text
python -B -m src.four_source_first_live --target YYYY-MM-DD --raw-root PRIVATE_RAW_ROOT --db-path PRIVATE_METADATA_DIR/evidence.sqlite --outbox PRIVATE_OUTBOX_DIR
```

Without an explicit execution flag, this exits 2 without HTTP or store creation.
Actual execution additionally requires `--execute-single-live --permit PERMIT.json
--access-evidence ACCESS.json` and a trusted, externally provisioned authority key
in `RATE_FOUR_SOURCE_AUTHORITY_KEY_B64`. No live key or permit is provided here.
The CLI accepts LIVE_SINGLE_USE only; tests inject OFFLINE_TEST and mock transport.

The signed permit extends the existing Grant fields with `metadata_path`,
`outbox_root`, `access_evidence_sha256` (SHA-256 of canonical encoded evidence
payload), and `occurrence`. The occurrence contains the existing five fields:
schedule_job_id=`local-qualification/four-source`, nominal_schedule_time (19:30
Asia/Taipei), trading_date, cadence=`19:30`, contract_version=`1.0.0`.
This label is a manual qualification identity, not proof of a Cloud Scheduler run.

Separately signed access evidence contains mode, reference, automatic_access_allowed,
sources (exact four ID-to-URL map from SOURCES), not_before, expires_at, private_root,
retention_evidence_ref and per-source retention_days. These must match the permit;
the permit validity must fit within the evidence validity. Signing is an external
authority attestation, not this program independently determining legal rights.
The key, permit, evidence and local account must be protected by the owner.

Only 11549/11370/11672/11369 are fetched. Each attempt consumes its budget before
HTTP. There is no retry, redirect, fallback or alternate source. A failed source
remains in the projected result while independent sources continue. The only
delivery is no-overwrite `work_handoff_YYYYMMDD.json` in the private local outbox.
No CSV bodies are included. No accepted December 3 report is regenerated.
Report generation, Work ACK and independent delivery proof remain null. Outbox
creation is NOT delivery completion, and no custom Work receiver is assumed.

## Durability and recovery boundary

SQLite WAL, FULL synchronization, BEGIN IMMEDIATE, uniqueness and immutable
payload triggers implement atomic claims and restart persistence. A batch permit
is atomically bound to one occurrence, in addition to per-source consumption.
The database pins test/live mode and raw root; the permit pins the database and
outbox paths. Owner tokens fence stage updates. Receipt payload hashes remain
immutable while lifecycle states move WRITING -> READY -> PURGED.

After any committed claim, restart cannot reacquire, regenerate or republish the
occurrence, even if the process crashed before HTTP. An uncommitted transaction
rolls back. WRITING records are ineligible for reads and remain in retention
inventory. A crash between file publication and outbox recording may leave an
outbox file without a terminal record; this is an unknown outcome, not success.
There is deliberately no automatic takeover or resume. Inspect existing evidence
read-only; any reconciliation requires a separate scoped decision.

Keep one owner-protected database per mode and qualification campaign. Do not
copy, restore an earlier DB, delete it or share it over a network filesystem.
SQLite triggers do not protect against an administrator replacing the DB or
changing its schema. Raw, metadata and outbox directories must be outside Git;
the raw directory and metadata/outbox directories must be distinct.

Expiry is capped at 90 days (or the smaller signed per-source limit); expired
raw data cannot be loaded. Existing RuntimeStore purges only its receipt-owned
UUID files when invoked, including interrupted writes. No historical filenames
are included. This candidate does NOT enable a background cleanup schedule:
an owner must arrange authorized cleanup before expiry even if the program is
never run again. Inventory and expiry enforcement alone are not proof of timely
physical deletion. No original was deleted in this readiness batch.

## First Live Qualification prerequisites

- Separate single-use live permit and valid automatic-access/retention attestations
  for all four fixed official URLs, target date, time window and exact paths.
- Current owner-approved private raw root, separate private metadata/outbox
  directories, inherited ACL review and an execution context authorized to write.
- Trusted external key provisioning; do not put keys, permits, private originals,
  SQLite databases or receipt inventories in Git.
- Owner-controlled retention expiry handling, including offline/crashed-machine
  cases, limited to newly receipt-owned files. No broad historical purge.
- Execute once in the existing 19:30 to 19:45 window. No automatic next run.
- Work Report Factory consumes the derivative JSON through an existing supported
  route; remote automatic receiving and independent delivery proof remain future
  integration conditions, not implied by local outbox success.

For this batch: SOURCE_HTTP_REQUESTS=0; LIVE_PERMIT=NOT_ISSUED;
PRODUCTION_STORE=NOT_SELECTED; RAW_CSV_UPLOAD=FALSE;
PRODUCTION_STATE_MUTATION=FALSE; PRODUCTION_CREDIT=0; CER081_CREDIT=0;
NO_AUTO_NEXT=TRUE.
