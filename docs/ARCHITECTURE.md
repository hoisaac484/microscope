# Architecture and trust boundaries

MicroScope separates decision proposals from infrastructure control. The package
layout distinguishes the product infrastructure from the financial demo, while
retaining the tested transaction protocol. General workload adapters are deferred.

## Components and execution order

| Module | Responsibility |
|---|---|
| `microscope/orchestrator.py` | Bound the execution loop; validate observations/actions; commit scope only after checks; report and clean up |
| `microscope/budget.py` | Immutable task limits, monotonic deadlines, execution/byte accounting |
| `microscope/policy.py` | Strict transaction-action schema, explicit grants, SQL-backed expansion evidence |
| `microscope/verification.py` | Strict summary consistency or targeted evidence checks; coverage metadata |
| `microscope/resource_planner.py` | Allowlisted CPU/RAM plans, caps, allocation reservations |
| `microscope/configuration.py` | Load selected literal `.env` settings without shell evaluation |
| `microscope/backends/local.py` | Bounded trusted subprocess, fresh output, credential filtering, cleanup |
| `microscope/backends/archil.py` | Bounded SDK helper, owned disk, per-execution nonce, deny-egress, deletion verification |
| `demo/broker.py` | Read-only financial snapshot and independent SQL reference totals |
| `demo/worker.py` | Fixed summary computation; no LLM, generated code, or source access |
| `demo/strategies/` | Interchangeable aggregate, single-payment, and optional LLM decisions |

For each round the Controller checks workload and resource limits, reserves an
execution, exports the approved snapshot, and runs the worker. It validates the
observation before passing it to a decision provider. Expansion proposals need
visible evidence, SQL-confirmed relationships, explicit grants, and enough budget
before scope is committed. Finish findings must match independent SQL totals.
Cleanup runs on normal completion, controlled stops, and failures.

`approved_scope` and `inspected_accounts` describe provisioned histories, not all
accounts that could be authorized. Visible uninvestigated recipients and remaining
round/account/allocation allowances are derived by the Controller. They do not
expose the complete grants catalog or hidden source accounts. A related recipient
can be requested, but a model cannot grant access to it.

## Verification and completion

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

## Budgets and resource plans

Default limits are 5 rounds, 10 accounts, 5,000 unique exposed records, 5,000,000
cumulative input bytes, 120 seconds, and depth 3. Re-exported snapshots count again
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
an uncalibrated heuristic; ordinary demo workloads stay small. Live profile
switching, actual CPU/RAM, peak RSS, cost savings, and speedup are not established.

## Backend boundaries

Local execution is a simulation. It strips Controller credentials from the worker
environment, enforces subprocess deadlines, and removes temporary files, but does
not provide a sandbox or actual CPU/RAM quotas.

Archil rounds use one dedicated task disk and fresh execution-specific result
keys. The trusted helper validates the requested compute profile and supplies it
to `disk.exec`, using `python:3.13` and deny-egress with an empty allowlist. An
execution-id envelope prevents stale results from being accepted. Source databases,
management credentials, and model keys are not uploaded.

The Controller bounds SDK-helper runtime; remote executions also receive deadlines.
Owned disks are deleted and checked for a 404 response. An ambiguous creation
failure is not treated as proof that no resource exists; private inventories under
ignored `.venv/` retain reconciliation information. Prior account disks are never
enumerated or deleted. Remote cancellation under faults is not fully validated.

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

The suite is organized into nine modules: infrastructure, resources, security,
verification, orchestration, agents, demo, legacy, and cloud tools. Eight tests
specific to the retired evaluator/validators are archived with their code.
Seven product regressions from the former evaluator test module remain in
orchestration/agent tests, including repeated-payment aggregation, circular
networks, permission and allocation denial, bounded evidence, fixture cleanup,
and decision-context isolation. Backend tests retain stale-result, timeout,
profile enforcement, and owned-disk cleanup coverage.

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
The broker, standalone worker, fixtures, planners, prompts, and strategies moved
to `demo/`. Historical two-round functions moved from root `microscope.py` to
`benchmarks/legacy.py`; the shared source generator lives in `demo/scenarios.py`.
The public CLI is `python -m demo.run`, without `--dynamic`.

No investigation prompt was tuned during release cleanup. The release retains
known reasoning failures and transaction-specific coupling in orchestration,
policy, verification, and worker registration. Dashboard implementation is deferred.
