# Phase 3.1 and 3.2: bounded dynamic workspaces

The controller now supports variable rounds and multi-hop data discovery using a
fixed deterministic worker. It does not use an LLM. Phase 3.3–3.6, including natural
language planning and adaptive resource allocation, are not implemented here.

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
5. `worker.py:analyze_dynamic`: propose one new account or final findings.
6. `infrastructure/`: fixed-code subprocess and Archil execution backends.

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
recipient is the requested account, and amount is at least 100,000 cents. The
recipient must separately have an explicit grant. The broker derives depth from
verified parents; it never trusts a worker-supplied depth or reason. All checks use
one read-only SQLite transaction. Denial stops this first dynamic implementation;
it does not silently grant access, replan, or retry indefinitely.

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
| `finish` | `findings` | Compare all supplied totals with independent source SQL |
| `escalate` | `reason` | Stop with `human_approval_required`; no approval is inferred |
| `request_compute` | `vcpu`, `memory_mib`, `reason` | Stop with `compute_changes_not_implemented`; no resource change |

Finish findings contain `target`, `outgoing_cents`, and
`outgoing_by_account_cents`, keyed by the exact approved account set. Correct totals
verify the reported authorized computation, not whether a future agent discovered
all relevant evidence. A worker can choose to finish early; investigation-quality
evaluation belongs to Phase 3.6.

Reports distinguish `completed`, `budget_exceeded`, `policy_denied`,
`invalid_action`, `escalated`, `execution_failed`, `verification_failed`, and
`cleanup_failed`. They include attempted rounds, scope/depths, budget usage,
policy decisions, SQL verification, source integrity, and cleanup status.

## Execution and cleanup

The local backend actually kills and waits for the worker subprocess on timeout.
It forwards only a small environment allowlist, excluding controller API keys.
It executes fixed repository code and is still **not a security sandbox**.

The optional cloud command is:

```bash
.venv/bin/python microscope.py --dynamic --cloud --out cloud-report.json
```

It uses the shared project `.env` loader, a dedicated task disk, fixed 1-vCPU/2-GiB
resources, and deny-egress for every execution. Only scoped JSON and `worker.py`
are uploaded. The controller's Archil SDK runs in a separate trusted helper
process, killed at the remaining wall-clock deadline; credentials stay in that
controller helper, never in the remote worker's environment. Each remote command
also receives `timeout_seconds` derived from the remaining deadline.

Each cloud execution writes a unique `result-<execution_id>.json` with the same
ID inside its JSON envelope. The controller reads only that execution's path and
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

The [Phase 3 cloud validation](../benchmarks/results/phase3/README.md) passed three
real scenarios: normal completion (three executions), round-limit denial (one),
and account-permission denial (two). Each used a new dedicated disk and verified
its deletion with HTTP 404. Upload counts confirm there was no next-round export
after either denial. The normal run matched independent SQL totals; source
integrity held in all three. These checks do not test remote cancellation after
timeout or actual billing. Offline tests additionally cover stale/missing results,
invalid envelopes, helper timeouts, and cleanup failures. The local timeout test
checks the OS process handle, without assuming Python starts or writes a PID file
before its deadline.
The SDK behavior used here is documented in the official
[Python SDK](https://docs.archil.com/sdks/python) and
[serverless execution](https://docs.archil.com/compute/serverless-execution) pages.
