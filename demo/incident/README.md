# Software failure investigation

The task is to investigate a synthetic payment service that rejects concurrent
requests with pool-acquisition timeouts. This second workload uses the same
`run_workload` Controller as the financial adapter. No LLM integration is enabled.

## Run

```bash
python -m demo.run --workload incident --out incident-report.json
python -m demo.run --workload incident --cloud --out incident-cloud-report.json
python -m demo.run --workload incident --incident-case healthy
python -m demo.run --workload incident --diagnostic-trials 1
```

Local execution uses Python's standard library and POSIX process groups (macOS or
Linux). Cloud execution uses the existing optional Archil SDK and credentials.
No OpenAI key is needed; incident-specific LLM requests are rejected explicitly.
The default `python -m demo.run` still runs the financial workload.

## What each stage does

| Stage | Approved data | Computation | Default requested profile |
|---|---|---|---|
| Inspect | Payment logs | Identify timeout evidence and referenced component | 1 vCPU / 2048 MiB |
| Diagnose | Logs + source + configuration | Check the registered service and pool capacity | 1 vCPU / 2048 MiB |
| Reproduce | Prior files + bounded diagnostic specification | Two CPU-heavy concurrent burst trials and a counterfactual | 2 vCPU / 4096 MiB |

The source contains a separate synthetic customer record with a private canary.
The file catalog cannot grant it, and it is never provisioned to the worker.
Source/config requests need visible timeout evidence. The diagnostic request
needs the verified capacity hypothesis. Missing permissions, fabricated evidence,
path traversal, symlinks, shell actions, and unregistered source are rejected.
Healthy logs stop after the first stage without exporting source or configuration.

The registered service uses a bounded semaphore as its connection pool, with
zero acquisition wait. The harness launches 12 threads per burst and holds all
successful acquisitions until every request has attempted one. This makes the
capacity check reproducible without relying on thread scheduling order. Accepted
requests perform 50,000 PBKDF2 iterations of fixed synthetic CPU work. Trials run
in separate processes, so two parallel trials provide an actual CPU-parallel
workload rather than an arbitrary larger-VM flag.

A two-slot pool yields two admissions and ten timeouts per burst. The isolated
12-slot counterfactual admits every request. The source configuration is never
modified. The test covers this controlled failure mechanism, not database/network
latency, real customer traffic, or a production incident.

## Persistence and verification

Each invocation stores `incident-inspect.json`, `incident-diagnose.json`, or
`incident-reproduce.json` in its workspace. Later invocations must read earlier
files there and match the SHA-256 digests remembered by the Controller. Payloads
contain expected digests, not copies of previous result bytes. A missing or altered
artifact fails the next execution. Archil stages share one task disk; workers run
as separate executions. Local mode simulates this with separate subprocesses.

The Controller checks the observation schema, approved source hashes, log evidence,
artifact hashes, request IDs, admission/timeout counts, and fixed CPU known answers.
It derives expected admissions independently as `min(pool_size, concurrent_requests)`;
it does not repeat the CPU-heavy trials. These are consistency checks on a trusted
registered harness, not cryptographic execution attestation.

`diagnostic_verified: true` and `investigation_complete: true` apply only to the
registered synthetic reproduction/counterfactual objective. A healthy log sample
instead reports `no_timeout_observed`, with objective completeness left unknown.
Financial reports retain their existing semantics and never infer objective
completion from SQL agreement alone.

## Limits and compute

Use `--max-resources` for file count, plus the shared round, depth, record, payload,
runtime, and allocation limits. Incident record accounting is approved file count
plus log-line count; input bytes are charged again on every export. Proposed
scopes pass all limits before commitment or dispatch.

`--diagnostic-trials` accepts 1, 2, or 4. The resource planner requires a requested
vCPU per parallel trial and checks memory headroom and allocation units. With one
trial every stage stays small. With two trials and `--max-vcpu 1`, reproduction is
denied before the diagnostic file joins the committed scope. `--resource-policy
fixed` similarly needs one trial. This demonstrates workload-driven requests; it
does not establish optimal sizing, measured hardware allocation, speedup, or cost.

Local mode cannot enforce CPU/RAM quotas and is not a security sandbox. Its timeout
terminates the incident worker process group, including diagnostic children.
Archil keeps the same deny-egress network policy and bounded executions. Only the
run's owned task disk is deleted. Incident cleanup has a separate 30-second grace
period; inability to verify deletion is reported as `cleanup_unverified`.

## Code walkthrough

1. `scenario.py` creates logs, a pinned service, configuration, diagnostic spec,
   and inaccessible customer records in a temporary Controller source directory.
2. `broker.py` checks exact file grants and builds read-only approved snapshots.
3. `workload.py` implements the common adapter contract: start, resource inputs,
   verified decisions, proposed expansion, and final report.
4. `strategy.py` proposes data requests from observations, or stops/escalates.
5. `worker.py` persists artifacts and runs the registered service in bounded tests.
6. `verification.py` independently checks evidence and diagnostic invariants.
7. `microscope/orchestrator.py` reserves budgets, dispatches the registered backend,
   checks proposed expansion headroom, commits scope, and always attempts cleanup.

The shared backends select a fixed `financial` or `incident` worker ID. Neither a
strategy nor an input file may supply a Python path, source to execute, or a shell
command. The synthetic service is imported only after its exact registered digest
matches. New adapters and workers are trusted code changes, not dynamic plugins.

## Validation

```bash
python -m unittest discover -s tests -v
python -m benchmarks.validate_release --workload incident
python -m benchmarks.validate_release --workload incident --cloud
```

The existing validator writes fresh evidence to ignored `benchmarks/runs/`, keeps
private logs/inventories in `.venv/`, and does not retry experiments automatically.
The historical financial evidence is unchanged; `--replay` still shows its recorded
aggregate sample and does not simulate an incident execution.

Observed validation on 2026-12-15: all 165 offline tests passed, including 19
incident cases. A real three-stage Archil run passed with 1/1/2-vCPU requests,
both prior artifacts verified, correct diagnostic results, and owned-disk deletion
verified by 404. The original financial local/replay checks also passed.

An earlier incident run completed computation but reported `cleanup_unverified`.
A separate lookup confirmed that disk was already deleted (404). That failed
report was preserved; incident cleanup's confirmation window was then increased
from 10 to 30 seconds and a fresh run passed. This remains a single integration
validation, not a cleanup-reliability or performance benchmark. The corresponding
local evidence files are `release-20261215T043814Z-0ea0ab9c.json`,
`incident-cleanup-reconciliation.json`, and `release-20261215T044016Z-d628f274.json`
under ignored `benchmarks/runs/`.
