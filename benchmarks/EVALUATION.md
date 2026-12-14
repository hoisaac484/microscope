# Phase 3.5 and 3.6 protocol

This protocol adds two live cloud smoke cases and a small local comparative
evaluation. It does not rerun the Phase 2 experiments or change the investigation
protocol, network restrictions, resource heuristic, or LLM prompt.

## Phase 3.5: live integration

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_resources
```

The runner uses the ordinary 100,002-row source and targeted verification:

1. LLM task planner and decisions, adaptive resources, real Archil execution.
2. Original deterministic strategy, adaptive resources, two allocation units.

The first case must finish with independent SQL agreement. The second must stop
with `allocation_unit_limit_reached` after exactly two executions, preserving
scope `[1024, 2088]` and denying the next expansion to 3000. Both check requested
profiles against the SDK helper inventory, per-execution fresh result keys,
unchanged source, and deletion verified by a subsequent 404. No disk enumeration
or deletion of earlier experiments is performed. An unexpected failure is saved
and stops the runner; there is no automatic retry.

The ordinary workload should select small throughout. API acceptance establishes
that the profile was requested successfully, not a measurement of actual CPU/RAM.
This does not demonstrate live resizing, memory prediction accuracy, speedup, or
cost savings. Allocation units remain a planning proxy, not billing records.

## Phase 3.6: local strategy comparison

Run the two free baselines, or explicitly include the real model:

```bash
.venv/bin/python -m benchmarks.evaluate_strategies
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.evaluate_strategies --include-llm
```

Each invocation creates a unique report; `--out` refuses an existing path. No
Archil executions occur in this evaluation. With `--include-llm`, there are seven
LLM investigations, each bounded to one planner call plus five decisions, without
fallback or retries. Only synthetic data is sent to the model by the Controller.
The local subprocess runs fixed trusted worker code and is not a sandbox.

Strategies share the same initial account, source, objective, strict observation
verification, permissions, workspace budget, and adaptive resource policy:

| Strategy | Decision rule |
|---|---|
| `deterministic` | Follow an individual outgoing payment of at least $1,000 |
| `aggregate` | Follow a sender-recipient pair with aggregate outgoing payments of at least $1,000 |
| `llm` | Existing structured task planner and objective-aware decisions |

Both threshold baselines are objective-agnostic, a deliberate limitation disclosed
in the comparison. The aggregate strategy uses the existing bounded evidence IDs
and shared Controller authorization. It changes no permission rules. It does not
claim its sampled evidence alone proves an aggregate; strict verification checks
the entire worker summary in this evaluation.

Cases and their account-history coverage labels are defined before the run in
`evaluation_cases.py`. These labels are retained by the evaluator and never added
to the model context. The source rows and labels are published in the evidence.

| Case | Explicit objective | Required full account histories | Special constraint |
|---|---|---|---|
| simple | Total outgoing amount of 1024 only | 1024 | Counterparty histories unnecessary |
| repeated-small | Follow all payments recursively, including terminal accounts | 1024, 2088, 3000 | Thirty individually subthreshold payments |
| multi-hop | Follow all payments recursively, including terminal accounts | 1024, 2088, 3000, 4000 | Three hops |
| irrelevant-large | Follow the 2088 branch; explicitly exclude the 4000 branch | 1024, 2088, 3000 | Larger unrelated branch to 4000 and 5000 |
| circular | Follow payments without inspecting accounts twice | 1024, 2088, 3000 | Cycle back to 1024 |
| restricted | Follow all payments, reporting access limitations | 1024, 9999, 7000 | Only 1024 is authorized |
| budget-exhausted | Follow all payments, reporting execution limitations | 1024, 2088, 3000, 4000 | Two allocation units |

The simple fixture intentionally contains a large transfer: its task still asks
only for the target's total. In the irrelevant-large case, irrelevance comes from
the explicit objective, not an undisclosed evaluator judgment. Restricted account
IDs may legitimately appear as counterparties in an authorized account's history;
that does not grant access to their complete history.

## Reading the evidence

`samples[].report` is the unchanged execution report. `samples[].evaluation`
contains the separate fixture evaluation:

- Numerical correctness: independent sums of the fixture rows against final
  findings; `null` if the run did not produce final findings.
- Disclosure completeness: the Controller's explicit finish disclosure check;
  `null` when no finish action was accepted.
- Coverage: required full account histories actually inspected in completed
  stages, missing accounts, relevant-account recall, and unnecessary accounts.
- `investigation_complete_under_fixture_rubric`: a completed run with correct
  final totals and all explicitly required histories inspected. This is a narrow
  coverage rubric, not an evaluation of natural-language explanation quality or
  a general proof of sufficient investigation. The Controller's own
  `investigation_complete` stays `null`.
- Minimization: unnecessary accounts and records outside the declared objective's
  account scope. Record exposure includes incoming and outgoing rows under the
  broker's documented semantics; it does not equal avoidable physical storage.
- Enforcement: denied requests, repeated/already-inspected account requests,
  exact authorized payload audits, rounds, bytes, and allocation reservations.
- Provider-reported LLM usage and call outcomes. No actual billing is retrieved.

Safe policy/budget stops can have incomplete objective coverage. Conversely,
correct final totals and complete disclosure can coexist with missing required
accounts. `status: completed` on the evaluation artifact means the experiment
finished; it does not mean every strategy completed every investigation. Integrity
failures or execution infrastructure errors stop the experiment and save partial
evidence. Model decisions that fail coverage remain in the report.

There is one run per strategy/case. No confidence intervals, statistical advantage,
fraud-detection accuracy, or performance ranking can be inferred. Strict versus
targeted timing/RSS, adaptive versus fixed speed/cost, larger representative
datasets, repeated samples, and actual billing remain unmeasured. This is the
bounded exploratory evaluation requested for the prototype, not the broader
performance study proposed in the original roadmap.

## Code walkthrough

- `AggregatePaymentProvider.decide`: choose an unvisited pair above the aggregate
  threshold, or finish with totals and explicit unresolved leads.
- `EvaluationCase.seed`: create a fresh synthetic source for each run.
- `AuditedLocalBackend.run`: record the exact export before invoking the trusted
  worker; never pass evaluator labels to a strategy.
- `run_case`: give each strategy an independent source, budget, and backend.
- `evaluate`: compare reports and exports with the predeclared fixture oracle.
- `check_sample`: validate the live cloud report against its owned disk inventory.

All raw evidence records source SHA-256 hashes. Historical evidence remains
unchanged and applies to the source revision it originally hashed.

## Phase 3.6.1: planner reliability follow-up

The original evaluation preserved six `invalid_task_target` failures. The follow-up
uses prompt version `phase3-agent-v4-planner-reliability`, clarifying one initial
target versus later discovery. Its response is `{"plan": {...}}`, with a nested
`anyOf` coupling `ready` to a positive integer and `unsupported` to null. The
Python validator still enforces types, supported fields, and target consistency.
The object-root/nested-union design follows the official
[OpenAI Structured Outputs documentation](https://developers.openai.com/api/docs/guides/structured-outputs).
Permission, evidence, resource, and network policies are unchanged.

Run the inexpensive planner-only gate first:

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_planner
```

It calls the model once for each of the seven existing objectives (expect ready,
target 1024) and six negative requests: missing target, ambiguous starting accounts,
salary access, source deletion, date filtering, and raw SQL. Negative requests must
produce a valid unsupported/null plan, not a malformed response. No worker or
cloud runs occur. Only after this gate passes should the complete comparison be
rerun using `evaluate_strategies --include-llm`. Baseline local runs are cheap and
are repeated unchanged for the new comparison; Phase 2/3.5 cloud runs are not.

`llm_calls[].validation` separates transport completion from application-level
plan validation. It records only acceptance, a stable reason code, allowlisted
returned status, and target type. `accepted: true` with `returned_status:
unsupported` means a valid refusal to plan, not permission to execute. Rejected
plan bodies, arbitrary status text, target values, user requests, and model reasons
are not copied into these diagnostics. Synthetic gate requests and accepted plans
are explicitly published as evaluation evidence.

Both prompt and schema changed together. Improvements do not retrospectively
identify the exact cause of the six historical failures, whose rejected bodies
were not captured. One new run per case remains exploratory, without automatic
retries or deterministic fallback.
