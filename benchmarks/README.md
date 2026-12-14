# Benchmarks and evidence

Five experiment groups support the prototype's claims. Historical results are
preserved byte-for-byte; their source hashes describe the original source
revisions, not the relocated release packages. [index.json](results/index.json)
records original filenames, commits, and artifact checksums. All earlier reports,
including failures, remain available under Git tag `v0.3.0`.

## 1. Data scope and scalability

[Source-size evidence](results/source-sizes.json) covers three repetitions per
source size in the original two-round workload. Its largest source contains
1,000,002 transactions; the final scoped subset contains 409. This is row-scope
reduction, not measured physical storage savings or a comparison with optimized
SQL or other sandbox systems.

```bash
python -m benchmarks.benchmark --repetitions 3 --out benchmarks/runs/source-sizes-new.json
```

`benchmark.py` uses `legacy.py` and the measured cloud wrapper. Legacy investigation
logic is isolated from the current public CLI. `benchmark_probe.py` runs alongside
the uploaded standalone worker to measure execution details.

## 2. Isolation and access control

[Isolation evidence](results/isolation.json) records matched allowed/denied HTTPS
probes and bounded tests of workspace, source data, and credential exposure.
These results establish behavior in the tested cases, not universal isolation or
production-grade security. Controlled probe settings are distinct from the demo's
unchanged deny-egress execution policy.

```bash
python -m benchmarks.test_isolation --out benchmarks/runs/isolation-new.json
```

The supporting remote probe is `isolation_probe.py`.

## 3. Compute resource evaluation

[Resource evidence](results/resources.json) compares a fixed synthetic workload
across resource configurations, with three repetitions per group. The measurements
are exploratory. Requested CPU/RAM, measured process RSS, operation timings, and
billing are different quantities. Smaller configurations do not establish lower
billed cost. The current adaptive sizing formula remains uncalibrated.

```bash
python -m benchmarks.benchmark_resources --repetitions 3 --records 100000 --out benchmarks/runs/resources-new.json
```

## 4. Real dynamic and adaptive cloud execution

| Historical artifact | What it records |
|---|---|
| [dynamic-cloud.json](results/dynamic-cloud.json) | Dynamic completion, bounded stops, source integrity, owned-disk cleanup |
| [agent-cloud.json](results/agent-cloud.json) | Actual model-driven local/cloud execution with strict/targeted verification |
| [adaptive-cloud.json](results/adaptive-cloud.json) | Adaptive small-profile requests, allocation denial, fresh results, two disks deleted |

These are matching historical reports, not new aggregate-default executions.
The adaptive smoke did not demonstrate live profile resizing or actual hardware
allocation. Model completion reasons were recorded, not certified as correct.

```bash
python -m benchmarks.validate_dynamic
OPENAI_MODEL=gpt-5.4-mini python -m benchmarks.validate_agent --cloud-verification targeted
OPENAI_MODEL=gpt-5.4-mini python -m benchmarks.validate_resources
```

These opt-in commands use real service credits and create new evidence under
ignored `benchmarks/runs/`. They do not overwrite curated files. The dynamic and
agent validators explicitly retain their historical single-payment/fixed settings;
the resource validator explicitly selects adaptive mode.

## Decision evaluation

[Strategy evidence](results/strategy-evaluation.json) contains all 27 samples:
three strategies across seven known regression cases and two new exploratory
cases. [Historical offline evidence](results/offline-tests.json) records the
138-test suite at that source revision. Rejected or incomplete investigations
are retained, not replaced by successful retries.

```bash
# Two local deterministic baselines; no model or Archil calls
python -m benchmarks.evaluate_strategies --decision-regression

# Optional real model investigations, still with local computation
OPENAI_MODEL=gpt-5.4-mini python -m benchmarks.evaluate_strategies --include-llm --decision-regression
```

For the seven unrestricted objectives in this small study:

| Metric | Single-payment | Aggregate-payment | LLM |
|---|---:|---:|---:|
| Required account histories inspected | 16/21 | 20/21 | 16/21 |
| Objectives complete under the fixture rubric | 4/7 | 6/7 | 3/7 |
| Unnecessary account histories | 5 | 5 | 0 |

The two additional restricted/budget-limited cases intentionally prevent full
coverage. Both rule strategies reached actual permission/allocation denials.
The LLM requested an unauthorized account and was denied; in the final budget
case it stopped at two units without requesting another execution. Non-exceedance
is not the same as exercising the denial path.

Aggregate is the release demo default because it is predictable, key-free, and
had stronger coverage on these fixtures. It remains objective-agnostic and can
inspect unnecessary histories. LLMs minimized additional access but stopped early
and sometimes incorrectly claimed completion. All eight LLM finish actions had
correct totals and complete visible-lead disclosure; five still represented
incomplete objectives when the budget case is included.

### Method and limitations

`evaluation_cases.py` defines objectives, rows, grants, budgets, and evaluator-only
required-history labels before execution. Those labels are not sent to strategies.
`evaluate_strategies.py` runs a fresh source/workspace per strategy, audits actual
exports, independently sums fixture rows, and separates numerical correctness,
disclosure completeness, history coverage, minimization, and enforcement.

All strategies use the same strict verification and adaptive resource policy.
The two rules are objective-agnostic; the optional LLM also uses a task planner.
Controller `investigation_complete` remains null. Only the separate evaluator
applies the narrow fixture rubric; `status: completed` is not certified task success.

There is one sample per strategy/case. Seven cases informed the final prompt
iteration and are regression validation. The two additions are hand-authored
exploratory cases, not blind holdouts. No statistical superiority, general fraud
accuracy, performance advantage, or real-data readiness is established. Lower
execution counts can reflect incomplete investigations. Actual billing was not
retrieved. No post-run prompt tuning occurred before the feature-freeze checkpoint.

## Release validation and reproduction safety

The release changes package paths, entry points, and defaults, not investigation
prompts or policy rules. The targeted release check runs key-free local aggregate,
truthful replay, and optionally one real local LLM demo and one real aggregate
Archil demo:

```bash
python -m benchmarks.run_offline_tests
python -m benchmarks.validate_release
OPENAI_MODEL=gpt-5.4-mini python -m benchmarks.validate_release --llm --cloud
```

[Release offline evidence](results/release-offline-tests.json) and
[release integration evidence](results/release-validation.json) describe the new
layout and carry current source hashes. Historical benchmark experiments were
not rerun as part of cleanup. New executions under `benchmarks/runs/` are ignored
by Git until deliberately reviewed and curated. An explicit output path must be
new. Raw private logs and cloud inventories stay under ignored `.venv/`.

Observed release results: **151 offline tests passed**, and all four integration
checks passed. Default local aggregate completed three rounds with strict
verification and no model calls. Historical replay preserved the recorded evidence
without executing a task. Optional LLM local completed one worker round using two
real model calls. Default aggregate cloud completed three rounds with targeted
verification, with OpenAI settings explicitly disabled in its process environment;
SQL matched, result keys were fresh, requested profiles matched the inventory,
and its one owned disk was deleted and verified with 404. All new cloud requests
used small; no resizing or billing advantage is inferred.

The full offline suite preserves all earlier security/correctness/lifecycle tests,
plus entry-point and credential tests. One HTTP test binds a loopback mock server;
it does not contact a real provider. Optional API integrations are tested locally
with mocks as well as the explicitly selected live release checks.

Cloud scripts track and delete only resources they create. They verify deletion
with a subsequent 404; ambiguous creation/cleanup is reported as unverified. Do
not infer that a failed request created no resource, and do not delete older
account disks by enumeration. No automatic experiment retries are performed.

The original development walkthroughs, intermediate failures, and legacy smoke
reports can be read without restoring them to the release tree:

```bash
git show v0.3.0:benchmarks/results/phase3/DECISION_RELIABILITY_20261215.md
git show v0.3.0:benchmarks/results/phase3/evaluation-20261214T171602Z-a797e8bf.json
```
