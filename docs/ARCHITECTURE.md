# Architecture and trust boundaries

MicroScope separates decision proposals from infrastructure control. The package
layout distinguishes shared infrastructure from two registered workloads. The
financial adapter retains the tested transaction protocol. The incident adapter
adds file-level grants, a diagnostic schema, and a fixed software reproduction.

## Components and execution order

| Module | Responsibility |
|---|---|
| `microscope/orchestrator.py` | Bound the execution loop; validate observations/actions; commit scope only after checks; report and clean up |
| `microscope/workload.py` | Trusted adapter protocol, proposed expansion, and fixed worker registry |
| `microscope/protocol.py` | Bounded JSON parsing shared across workloads and transports |
| `microscope/budget.py` | Immutable task limits, monotonic deadlines, execution/byte accounting |
| `microscope/policy.py` | Strict transaction-action schema, explicit grants, SQL-backed expansion evidence |
| `microscope/verification.py` | Strict summary consistency or targeted evidence checks; coverage metadata |
| `microscope/resource_planner.py` | Allowlisted CPU/RAM plans, caps, allocation reservations |
| `microscope/configuration.py` | Load selected literal `.env` settings without shell evaluation |
| `microscope/backends/local.py` | Bounded trusted subprocess, fresh output, credential filtering, cleanup |
| `microscope/backends/archil.py` | Bounded SDK helper, owned disk, per-execution nonce, deny-egress, deletion verification |
| `demo/financial/broker.py` | Read-only financial snapshot and independent SQL reference totals |
| `demo/financial/worker.py` | Fixed summary computation; no LLM, generated code, or source access |
| `demo/financial/strategies/` | Interchangeable aggregate, single-payment, and optional LLM decisions |
| `demo/financial/workload.py` | Financial observation/action handling, decision state, SQL finish checks |
| `demo/incident/` | File authorization, diagnostic evidence, persisted artifacts, concurrent tests |

For each round the Controller checks workload and resource limits, reserves an
execution, exports the approved snapshot, and runs the worker. It validates the
observation through the workload adapter before passing it to a decision provider.
Expansion proposals need domain-specific evidence, explicit grants, and enough
budget before scope is committed. Financial finish findings match independent SQL
totals; incident results pass independent capacity/trace checks and artifact hashes.
Cleanup runs on normal completion, controlled stops, and failures.

`run_workload` is the shared loop. An adapter supplies `initial_report`,
`source_digest`, `start`, `resource_inputs`, `process`, `finalize`, and `close`.
`process` returns either a terminal outcome or an `Expansion(snapshot, commit)`.
The Controller checks round/scope/resource headroom before invoking `commit`.
Adapters are trusted code; untrusted strategies cannot register workers or change
limits. `run_workspace` remains the compatibility entry point for financial callers.
No shared infrastructure module imports an application's decision strategy.
The incident adapter and shared Controller can be imported without loading the
financial application. Each application's `run.py` constructs its selected
providers; the shared `demo/run.py` only dispatches to that application.

`approved_scope` and `inspected_accounts` describe provisioned histories, not all
accounts that could be authorized. Visible uninvestigated recipients and remaining
round/account/allocation allowances are derived by the Controller. They do not
expose the complete grants catalog or hidden source accounts. A related recipient
can be requested, but a model cannot grant access to it.

## Financial verification and completion

| Check | Strict | Targeted |
|---|---|---|
| Output schema and cited evidence | Enforced | Enforced |
| Expansion permissions and task budgets | Enforced | Enforced |
| Full worker summary recomputation | Yes | No |
| Final independent SQL totals | Yes | Yes |
| Complete edge/aggregate correctness | Same-function consistency; shared bugs remain possible | Not guaranteed for sampled aggregates or omitted edges |
| Objective completeness or explanation truth | Not certified | Not certified |

The Controller separately records agent disclosure and snapshot-derived unresolved
recipients. It may accept a numerical finish with incomplete disclosure, but records
missing leads. Fabricated leads remain invalid. Controller disclosure is not an
instruction to inspect every account: objective exclusions and data minimization
still matter. Non-finish stops have no finish disclosure; their latest verified
stage state remains available.

Incident verification uses a separate fixed schema. It checks approved file hashes,
persisted artifact digests, log evidence, service identity, per-request outcomes,
known CPU answers, and pool-capacity invariants without rerunning the CPU trials.
Only the bounded synthetic reproduction objective can set its
`investigation_complete` to true. This is not a production root-cause guarantee.
See the [incident walkthrough](../demo/incident/README.md) for the exact harness.

## Budgets and resource plans

Default limits are 5 rounds, 10 accounts, 5,000 unique exposed records, 5,000,000
cumulative input bytes, 120 seconds, depth 3, and 10 file resources. Financial
accounts and incident files have separate scope caps. Incident record counts are
approved files plus log lines. Re-exported snapshots count again
against the byte budget. Execution attempts reserve resources before dispatch;
failed attempts still consume the reservation.

| Profile | vCPU | Memory | Planning units |
|---|---:|---:|---:|
| small | 1 | 2048 MiB | 1 |
| medium | 2 | 4096 MiB | 1 |
| large | 4 | 8192 MiB | 2 |

The initial estimate is `256 MiB + 12 × payload bytes + 256 × record count`.
Adaptive mode selects the smallest permitted profile with 25% memory headroom.
Fixed mode uses small or rejects the workload. Default caps are 4 vCPU, 8192 MiB,
and 10 planning units. Units are a Controller proxy, not billing records. This is
an uncalibrated heuristic. Financial summaries stay small. Incident reproduction
also requests at least one vCPU per registered CPU trial (1, 2, or 4), so its next
execution can request a larger profile as the approved workload changes. This is
not live resizing of an existing VM; actual CPU/RAM, peak RSS, cost savings, and
speedup are not established.

## Backend boundaries

Local execution is a simulation. It strips Controller credentials from the worker
environment, enforces subprocess deadlines, and removes temporary files, but does
not provide a sandbox or actual CPU/RAM quotas. Incident local execution requires
POSIX process groups so a timeout terminates diagnostic child processes too.

Archil rounds use one dedicated task disk and fresh execution-specific result
keys. A fixed registry selects the uploaded financial or incident worker; no input
can supply an executable path. The trusted helper validates the requested compute profile and supplies it
to `disk.exec`, using `python:3.13` and deny-egress with an empty allowlist. An
execution-id envelope prevents stale results from being accepted. Source databases,
management credentials, and model keys are not uploaded.

The Controller bounds SDK-helper runtime; remote executions also receive deadlines.
Owned disks are deleted and checked for a 404 response. An ambiguous creation
failure is not treated as proof that no resource exists; private inventories under
ignored `.venv/` retain reconciliation information. Prior account disks are never
enumerated or deleted. Incident cleanup allows a separate 30-second confirmation
window; financial cleanup retains its existing default. Remote cancellation under
faults is not fully validated.

LLM requests use a separate trusted Controller subprocess. Selecting LLM mode
requires explicit model configuration; no fallback converts failed LLM output to
rule-based success. Requests and summaries in this demo are synthetic. Real-data
external-sharing consent and policy enforcement need additional implementation.

## Regression coverage

The preserved suite protects unauthorized/out-of-scope/fabricated requests,
credential exclusion, source integrity, all task/resource budgets, timeouts,
persistence, fresh results, cleanup, SQL correctness, strict/targeted differences,
disclosure omissions, multi-hop/circular behavior, planner rejection, and no fallback.
Release entry-point tests add key-free defaults, optional configuration, replay
identity, and protection against overwriting curated evidence. Legacy tests remain
small safeguards for the retained benchmark implementation. One transport test
uses a local HTTP mock.

The suite is organized into ten modules: infrastructure, resources, security,
verification, orchestration, agents, demo, legacy, cloud tools, and incident. Eight tests
specific to the retired evaluator/validators are archived with their code.
Seven product regressions from the former evaluator test module remain in
orchestration/agent tests, including repeated-payment aggregation, circular
networks, permission and allocation denial, bounded evidence, fixture cleanup,
and decision-context isolation. Backend tests retain stale-result, timeout,
profile enforcement, and owned-disk cleanup coverage.
Incident tests add file grants/traversal/symlinks, persistent-artifact loss, pinned
code, independently rejected false results, conditional stopping, bounded CPU
parallelism, process-group timeout, and the real worker through a mocked Archil
transport. The transport mock starts separate local processes; it is not cloud evidence.

## Layout migration and history

The complete source immediately before benchmark slimming, including removed
validators, evaluator tests, and all release reports, is in Git tag
`release-evidence-archive`. The earlier Phase 3 checkpoint remains in `v0.3.0`.
`benchmarks/results/index.json` maps each curated report to its original filename,
recorded commit, and unchanged SHA-256. Historical source hashes refer to those
original revisions and paths, not the current package layout. Archive retrieval:

```bash
git show v0.3.0:benchmarks/results/phase3/DECISION_RELIABILITY_20261215.md
git show v0.3.0:benchmarks/results/phase3/evaluation-20261214T171602Z-a797e8bf.json
git show release-evidence-archive:benchmarks/evaluate_strategies.py
git show release-evidence-archive:benchmarks/results/strategy-evaluation.json
```

Core modules moved from `core/` and `infrastructure/` to `microscope/` and
`microscope/backends/`. Resource planning and configuration moved there too.
The financial broker, standalone worker, fixtures, planners, prompts, and strategies
now live under `demo/financial/`. Historical two-round functions moved from root `microscope.py` to
`benchmarks/legacy.py`; the shared source generator lives in `demo/financial/scenarios.py`.
The public CLI is `python -m demo.run`, without `--dynamic`.
Financial programmatic imports use `demo.financial.*`; the former top-level
`demo.*` module paths are removed. Both registered worker files retain their
contents; their upload locations are resolved by the updated fixed registry.
Recorded validation hashes are immutable. New validation runs carry hashes for
the relocated files and the shared protocol module.

No financial investigation prompt was tuned for the second workload. Financial
policy/verification remain compatibility APIs; the shared loop delegates domain
logic to adapters. Worker registration is explicit, and two workloads do not imply
support for arbitrary applications or untrusted plugins. Dashboard is deferred.
