# Four-source Runtime preparation — Architecture D

Authorization: `AUTHORIZE_RATE_V11_FOUR_SOURCE_RUNTIME_MINIMUM_ENGINEERING`.
Base: `9e191a271459734ba79ca83e08827e19d64c8b07`.
The accepted G01–G05 parser, projection and ten-chapter registry remain unchanged.

## Selected direction, not deployed architecture

Google Cloud Scheduler → Private Cloud Run Trigger / Admission Service → Cloud
Run Jobs → Evidence / Idempotency Store → Independent Read-only Verifier.

This follows the Owner's Architecture D clarification. The named original design
reports were not found in this checkout and are not claimed as independently
reviewed. No second scheduler, cron, Cloud Resource or provider selection is added.
The slot remains **19:30 Asia/Taipei**, with **19:45 delivery deadline**, through
the existing `Slot`, `StartEvidence`, `Calendar` and `assess_start` definitions.
No 21:05 or 22:30 candidate timing is adopted.

## Interfaces

`TriggerReceiver.receive` is the private Admission input adapter. An injected
`TriggerAuthenticator` must cryptographically validate Google OIDC tokens; decoding
claims is insufficient. The receiver checks issuer, expected audience, exact
service-account principal, verified email, expiry and authenticated Scheduler
headers. It prepares occurrence binding only: it does not dispatch or enable a Job.
Cloud Run IAM/OIDC and Job invocation wiring require the later Runtime binding.

`occurrence_binding` uses exactly these fields:

1. `schedule_job_id`
2. `nominal_schedule_time` (canonical UTC)
3. `trading_date` (canonical ISO date)
4. `cadence`
5. `contract_version`

The SHA-256 of the canonical JSON binding is the occurrence/idempotency key. Job
attempt/run IDs do not create new occurrences. Contract 1.0.0 and the exact configured
schedule job are required. `process_trigger` consumes an authenticated admission
envelope plus runtime start evidence, checks the calendar, and atomically claims
the occurrence before any acquisition or Work I/O. Trigger authentication, grant
authorization, receiver receipts and independent proofs are separate trust domains;
production keys must be independently provisioned, never taken from request bodies.

**Every duplicate returns prior evidence without acquisition, generation or
publication**, even after a crash, timeout or ambiguous receiver outcome. There is
no automatic retry, lease expiry reclamation or replay with a changed run ID. An
unknown outcome remains unknown; read-only receiver/verifier reconciliation may
resolve it. Retrying side effects would require a separately authorized recovery
contract rather than silently clearing the claim.

`EvidenceStore` is a provider-neutral protocol for linearizable single-use request
consumption, immutable receipt pins, retention records, atomic occurrence claims,
owner-fenced immutable stage results and terminal statuses. **No Firestore, Cloud
SQL, Cloud Storage or other durable metadata provider is selected.** The only
implementation included is `tests.four_source_runtime_doubles.MemoryEvidenceStore`,
an explicitly process-local, non-durable Test Double. Real adapters must persist
across process restarts and share one consistency domain across all workers. A live
grant cannot use the test-only store. No runtime database is created by import.

## HTTP acquisition and independent byte binding

`SourceHTTPTransport` fixes the four accepted URLs. HTTPS uses default certificate
verification and no proxy/redirect following. Each request has a socket timeout,
elapsed-time budget and streamed size limit (20 MB). Redirects, non-200 statuses,
compression, empty responses, declared-length mismatches and oversize bodies fail
that source. Request budgets are consumed before I/O and cannot be retried under
the same single-use grant, including an ambiguous timeout.

Default `Grant()` denies requests. A future externally signed, time-bounded grant
must bind the target date, exactly four IDs, private root, per-source retention
days (1–90), external automatic-access and retention evidence references. Test
grants require injected fake connections; live grants reject those connections
and the test store. This batch includes no live grant issuer or permission file.

The HTTP receipt records URL/status, request start, completion/acquisition time,
actual byte count, original SHA-256 and selected response headers. HTTP `Date` is
not promoted to an official publication timestamp; `published_at` stays null.
Raw bytes are saved under random store-owned names using exclusive create and
no-overwrite link publication. Receipt intent precedes the file write, so failed
or interrupted writes remain subject to retention. A later read uses the persisted
receipt hash, never a newly computed hash as its own expected pin. Source/date/hash
or byte-count mismatch blocks that source. This binds the captured bytes but does
not confer independently certified exchange authority.

`RuntimeStore` is a private filesystem archive facade over the supplied metadata
protocol. Raw roots must be outside repositories and operator-restricted by ACL.
File permissions use 0600 where applicable; Windows privacy relies on approved
directory ACLs. Metadata must remain separately protected from raw artifacts.
`purge_expired` deletes only receipt-owned UUID paths, including unfinished writes;
unmanaged historical originals are not touched. Reads reject data at expiry even
if purge has not run. Actual retention scheduling/operations must be bound later;
stopping all processes cannot itself execute expiry deletion.

`acquire_handoff` composes the accepted parser and projection; it keeps four-source
failure isolation, current/stale/missing/unverifiable classification and raw-free
derivatives. Real HTTP data is not synthetic. Test responses remain `TEST_FIXTURE`.

## Work, report generation and proof boundaries

`WorkHTTPClient` implements a configured, permit-gated HTTPS JSON protocol with
three stage-specific idempotency keys: accepted input, generated report, and
delivery acknowledgment. No Work endpoint, token, receiver key or cloud resource
is assumed to exist. The real receiver must implement this contract and retain
idempotency records; tests emulate it without making any remote request.

Only bounded derivative packages are sent; raw capture/attachment keys are rejected.
The existing ten-chapter `report_factory_input` is passed to the generator. No new
report renderer, ranking, portfolio decision or accepted 12/03 report is generated.
Authenticated receiver receipts bind outcome, receiver ID, occurrence key, package
SHA-256 and stage timestamps. Generation additionally binds ten chapter IDs and a
report SHA-256; delivery binds the same report plus a delivery ID. HTTP 200 alone
does not establish success. Failed or malformed ACKs never become delivery PASS.

The following times remain distinct:

- nominal schedule time;
- private trigger receipt time;
- Cloud Run Job/runtime start and worker start;
- HTTP acquisition start/completion;
- derivative package preparation;
- Work input acknowledgment;
- report generation;
- receiver-reported delivery;
- independent observation and verification of delivery.

The worker returns receiver acknowledgment, with independent delivery proof
**UNKNOWN**. `verify_independent_delivery` is a read-only proof-validation interface
using a separate verifier identity/key and evidence reference. It binds package,
report and delivery ID, independently attested delivery time, observation time and
verification time. Test proof stays TEST_PROOF_ONLY; no proof is fabricated from a
local clock or a Work ACK. The 19:45 deadline is assessed independently of the time
the verifier eventually inspected the evidence.

## What remains before a single live qualification

- Confirm source automatic-access terms and approved private ACL/retention boundary;
  issue the separate single-use HTTP grant. None is issued by this engineering work.
- Select/bind a durable `EvidenceStore` adapter with atomic claims and immutable
  evidence; selection is not needed to complete this offline interface work.
- Bind approved private storage, lifecycle execution and evidence trust keys.
- Bind private Cloud Run IAM/OIDC admission, Cloud Run Jobs invocation and real Work
  receiver/generator protocol, without treating those bindings as already deployed.
- Bind the independent read-only verifier and preserve unknown proof until observed.
- Obtain separate provisioning/deployment/schedule/merge permissions when needed.

ARCHITECTURE_D=SELECTED_DIRECTION_ONLY; DURABLE_STORE_PROVIDER=NOT_SELECTED;
CLOUD_PROVISIONING=NOT_AUTHORIZED; LIVE_HTTP_PERMIT=NOT_ISSUED;
PRODUCTION_STATE_MUTATION=FALSE; PRODUCTION_CREDIT=0; CER081_CREDIT=0;
RAW_CSV_UPLOAD=FALSE; NO_AUTO_NEXT=TRUE.
