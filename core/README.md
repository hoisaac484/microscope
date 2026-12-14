# Phase 3.1 and 3.2: bounded dynamic workspaces

The controller supports variable rounds and multi-hop data discovery. The
deterministic default now shares computed observations with the optional
[Phase 3.3/3.4 LLM planner and decision provider](../agents/README.md). The optional
[Phase 3.5 resource planner](../agents/RESOURCE_PLANNER.md) adds bounded sizing;
investigation-quality evaluation remains future work.

## Run locally

From the repository root:

```bash
python3 microscope.py --dynamic --rows 100000 --out report.json
python3 microscope.py --dynamic --max-rounds 1 --out report.json
python3 microscope.py --dynamic --allowed-accounts 1024,2088 --out report.json
python3 -m unittest discover -s tests -v
```

The first command follows `1024 -> 2088 -> 3000` and finishes in three rounds.
The second stops at the round budget; the third denies the request for account
3000. A controlled stop still writes a report but exits with code 1. Completed,
verified, cleaned-up runs exit with code 0. Invalid CLI options exit with code 2.

Without `--dynamic`, the original two-round workflow remains available unchanged.
The old `analyze()` and `demo()` functions remain the Phase 2 benchmark path.
Historical evidence still refers to the code at its recorded baseline tags.

## Read the implementation

1. `core/budget.py`: immutable limits and controller-owned usage accounting.
2. `core/policy.py`: strict action schemas, explicit grants, and evidence checks.
3. `core/broker.py`: read-only SQL, candidate snapshots, and independent totals.
4. `core/orchestrator.py`: execute, validate, approve/deny, finish, and cleanup.
   `core/verification.py` separates observation checks from worker computation.
5. `worker.py:summarize`: compute totals and payment-group evidence.
6. `agents/`: choose the next action on the controller; the legacy worker action
   entry point remains available for compatibility.
7. `infrastructure/`: fixed-code subprocess and Archil execution backends.

## Budget definitions

| Limit | Default | Meaning |
|---|---:|---|
| `max_rounds` | 5 | Attempted worker executions, including finish and failed executions |
| `max_accounts` | 10 | Total approved accounts, including the initial target |
| `max_records` | 5,000 | Unique records in the monotonically expanding source snapshot |
| `max_payload_bytes` | 5,000,000 | Cumulative UTF-8 JSON input bytes charged before dispatch |
| `max_runtime_seconds` | 120 | Controller execution deadline, including provisioning and transfers |
| `max_depth` | 3 | Maximum verified hop distance; the target starts at depth 0 |

Every field has a corresponding CLI option, such as `--max-payload-bytes 20000`.
Positive integer limits reject booleans; depth may be zero; runtime must be a
finite positive number. These are configurable demo limits, not standards.

Record limits concern transaction exposure. A record seen again in a later round
does not count as a new record. Bytes count every snapshot, including repeated
records and JSON scope metadata. The byte limit covers input data, not worker
code, result downloads, or all billable network traffic. Reserving a round charges
its full input even if execution later fails; it is an upper bound on attempted
exposure, not an actual transfer meter.

The broker checks account/depth limits, reads at most `max_records + 1` rows, and
checks the full JSON size before a backend receives anything. Oversized snapshots
are rejected, never silently truncated. A scope expansion commits only when its
complete next snapshot and another round fit the budget. Source seeding, final
file-integrity postflight, and cleanup are outside the workspace execution budget.

## Trusted permission and evidence policy

Default dynamic grants are explicitly `{1024, 2088, 3000}`. A trusted operator can
replace them with `--allowed-accounts`; worker JSON cannot modify grants or budgets.
The exported columns stay `id`, `sender`, `recipient`, and `amount_cents`.

An expansion requires every supplied evidence ID to have been visible in the last
export and to identify a real source transaction whose sender is already in scope,
recipient is the requested account. Amount is not an evidence-eligibility rule. The
recipient must separately have an explicit grant. The broker derives depth from
verified parents; it never trusts a worker-supplied depth or reason. All checks use
one read-only SQLite transaction. Denial stops this first dynamic implementation;
it does not silently grant access, replan, or retry indefinitely.

The 100,000-cent rule belongs to the deterministic strategy. It remains in the
worker input as baseline computation metadata, but no longer controls permission
or relationship eligibility. This separation allows an LLM to propose related
small-payment evidence without bypassing any grants or budgets.

The worker skips visited accounts, including circular transfers. Requests that
repeat an approved account are rejected by the controller too. Initial account
authorization is checked before dispatch. A counterparty ID in an allowed record
is still visible under the demo policy; that does not authorize its full history.

## Structured action protocol

```json
{
  "action": "request_data",
  "table": "transactions",
  "account": 2088,
  "evidence_transaction_ids": [100001],
  "reason": "Follow a high-value outgoing transfer"
}
```

Supported actions have strict fields; extra fields and duplicate JSON keys fail
closed. IDs must be positive integers, not booleans or strings. A request has 1–32
unique evidence IDs; reasons are nonempty strings of at most 1,000 characters.
Returned JSON is limited to 64 KiB and non-finite numbers are rejected.

| Action | Required fields beyond `action` | Controller behavior |
|---|---|---|
| `request_data` | `table`, `account`, `evidence_transaction_ids`, `reason` | Independently validate, budget-check, then expand |
| `finish` | `reason`, `unresolved_leads`, `findings` | Validate disclosed leads and independently compare totals with SQL |
| `escalate` | `reason` | Stop with `human_approval_required`; no approval is inferred |
| `request_compute` | `vcpu`, `memory_mib`, `reason` | Stop with `compute_changes_not_implemented`; no resource change |

Finish findings contain `target`, `outgoing_cents`, and
`outgoing_by_account_cents`, keyed by the exact approved account set. Correct totals
verify the reported authorized computation, not whether a future agent discovered
all relevant evidence. A worker can choose to finish early; investigation-quality
evaluation belongs to Phase 3.6.

Every dynamic finish now requires a nonempty operational `reason` (at most 1,000
characters) and `unresolved_leads` (at most 5,000 unique positive account IDs,
or `[]`). A disclosed lead must be an outgoing recipient visible in the approved
snapshot and outside the current scope. It need not have an access grant: naming
an already-visible counterparty does not request or authorize further data.

The report's `finish` object preserves these agent claims and independently adds
`visible_uninvestigated_leads` and `unreported_visible_leads`. An omitted visible
lead is surfaced rather than treated as proof of completeness. These lists cover
visible outgoing counterparties, not a ground-truth set of suspicious accounts.
`explanation_evaluated` remains false: the controller validates evidence membership
and totals, not the adequacy of the completion explanation. Remaining leads do
not automatically trigger another execution or change the budget.

This is the v2 dynamic finish protocol; custom action backends must provide both
new fields. Historical reports retain their original shape. The existing live
LLM evidence used the v1 prompt. The separate [regression](../benchmarks/results/phase3/REGRESSION_20261215.md)
verifies the new finish protocol with real strict-local and targeted-cloud runs.

Final dynamic reports expose three independent evaluation fields:

| Field | Meaning |
|---|---|
| `numerical_verified` | SQL totals matched (`true`) or differed (`false`); `null` before verification. Mirrors `baseline_match` for compatibility. |
| `disclosure_complete` | Reported leads exactly match visible, uninvestigated outgoing counterparties (`true`); omissions or fabricated/scoped IDs produce `false`; `null` before assessment. |
| `investigation_complete` | Always `null` until an objective-specific evaluator is implemented, including when no visible leads remain. |

`unreported_visible_leads` is also available at the report's top level (`null`
before assessment), while the existing `finish` detail remains available. An
honest finish with unresolved leads is accepted if totals match. A finish with
omitted leads may also have `status: completed`, but `disclosure_complete: false`
and the omissions are explicit. Fabricated or already-scoped leads remain
`invalid_action`; numerical verification is not performed for that action.
Incorrect totals produce `verification_failed` independently of disclosure.
Completion is an execution outcome, not a claim that the user's investigative
objective has been fully satisfied. None of these fields forces more exports.

Reports distinguish `completed`, `budget_exceeded`, `policy_denied`,
`invalid_action`, `escalated`, `execution_failed`, `verification_failed`, and
`cleanup_failed`. They include attempted rounds, scope/depths, budget usage,
policy decisions, SQL verification, source integrity, and cleanup status.

## Execution and cleanup

### Observation verification modes

```bash
python3 microscope.py --dynamic --verification strict --out report.json
python3 microscope.py --dynamic --verification targeted --out report.json
```

Both modes also work with `--agent llm` and/or `--cloud`. `strict` remains the
default, and the cloud validation scripts explicitly select and check it. Mode
selection is a trusted controller option; worker/model output cannot change it.
Failures never cause an automatic downgrade to another verification mode.

| Check | `strict` | `targeted` |
|---|---|---|
| Bounded output and exact schema/types | Required | Required |
| Recompute `worker.summarize(data)` | Yes, full comparison | No |
| Reported transaction IDs and edge relationships | Covered by full comparison | Checked against the approved snapshot |
| Amounts for cited evidence | Covered by full comparison | Read from approved rows; checked against reported maximum and complete evidence-list totals |
| Per-round account totals | Same-function consistency | Independent source SQL |
| Sampled edge count/total/maximum | Same-function consistency | Not fully verified; only cited evidence and lower bounds are checked |
| Omitted edges / earliest evidence ordering | Covered by full comparison | Not checked |
| Action permissions, source evidence, budgets | Required | Required |
| Final findings against independent SQL | Required | Required |
| Objective-specific investigation completeness | Not established | Not established |

Targeted checks do not regroup or sort the full dataset. They build an ID index of
the already-approved snapshot, examine reported evidence IDs, and run account-total
SQL queries. They still use Controller CPU and memory; the snapshot remains fully
materialized, and SQL queries can be expensive. No latency, RAM, or cost savings
have been measured. This is workload-specific verification, not a general proof
system for arbitrary computations. Strict mode can share bugs with the worker;
full equality is consistency evidence, not independent correctness of every field.

Reports record `verification_mode` and each stage's `verification` coverage and
`elapsed_seconds`. Targeted coverage is also passed to the decision provider as
`observation_verification`, so unverified sampled aggregates are not represented
as guarantees. Missing edges can influence decisions; the controller's finish
disclosure check still uses its own approved snapshot and can expose omitted leads.
Independent SQL continues to verify any final totals the model submits.

The legacy programmatic action-backend path has no observations to verify and
reports `verification_mode: legacy_actions`; it rejects a targeted-mode request.
The modes passed offline regression and real LLM strict-local / targeted-Archil
validation; see the linked regression report. This is functional evidence, not a
performance comparison. Earlier cloud/LLM reports remain unchanged.

The local backend actually kills and waits for the worker subprocess on timeout.
It forwards only a small environment allowlist, excluding controller API keys.
It executes fixed repository code and is still **not a security sandbox**.

The optional cloud command is:

```bash
.venv/bin/python microscope.py --dynamic --cloud --out cloud-report.json
```

It uses the shared project `.env` loader, a dedicated task disk, default 1-vCPU/2-GiB
resources, and deny-egress for every execution. `--resource-policy adaptive` enables
Controller-owned profile selection within explicit ceilings; it never changes
network policy. Local mode records plans without enforcing host CPU/RAM limits. Only scoped JSON and `worker.py`
are uploaded. The controller's Archil SDK runs in a separate trusted helper
process, killed at the remaining wall-clock deadline; credentials stay in that
controller helper, never in the remote worker's environment. Each remote command
also receives `timeout_seconds` derived from the remaining deadline.

Each cloud execution writes a unique `result-<execution_id>.json` with the same
ID inside its JSON envelope. Computation mode uses an `observation` field; the
legacy action mode uses `action`. The controller reads only that execution's path and
validates the ID, envelope, and 64-KiB output limit before accepting an action.
Exit code zero without a new result fails; an older round's output cannot satisfy
the read. The local backend removes its previous `result.json` before execution.

Cleanup has a separate 10-second grace period. Only the disk owned by this backend
is deleted, and HTTP 404 is required to confirm deletion. A private, ignored
`.venv/phase3-resources-*.json` inventory survives failures. An ambiguous creation
or failed cleanup is reported as unverified and needs reconciliation; no account
resource listing or unrelated deletion is performed. Remote queue cancellation
and deadline behavior still require live validation, especially when a controller
is killed before a remote start returns. Server-side command timeouts do not alone
prove an absolute remote wall-clock deadline.

The private inventory also records per-execution upload counts, input bytes,
result paths, exit codes, and validation status. Public validation reports retain
the counts and statuses while omitting disk and execution identifiers.

The [Phase 3.1/3.2 cloud validation](../benchmarks/results/phase3/README.md), preserved
at commit `95caf18`, passed three
real scenarios: normal completion (three executions), round-limit denial (one),
and account-permission denial (two). Each used a new dedicated disk and verified
its deletion with HTTP 404. Upload counts confirm there was no next-round export
after either denial. The normal run matched independent SQL totals; source
integrity held in all three. These checks do not test remote cancellation after
timeout or actual billing. Offline tests additionally cover stale/missing results,
invalid envelopes, helper timeouts, and cleanup failures. The local timeout test
checks the OS process handle, without assuming Python starts or writes a PID file
before its deadline. That historical run does not validate the new Phase 3.3/3.4
computation and provider path. A separate [real LLM validation](../benchmarks/results/phase3/AGENT_VALIDATION.md)
now verifies normal local/cloud execution and owned-disk cleanup with `gpt-5.4-mini`;
remote fault cancellation and billing remain unverified.
The SDK behavior used here is documented in the official
[Python SDK](https://docs.archil.com/sdks/python) and
[serverless execution](https://docs.archil.com/compute/serverless-execution) pages.
