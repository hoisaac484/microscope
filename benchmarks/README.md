# Benchmarks and evidence

Four evidence groups support the prototype's infrastructure claims. The four
retained reports are byte-identical to their original commits; [index.json](results/index.json)
records those revisions, original filenames, and checksums. Their source hashes
refer to the recorded code, not the current repository layout.

## 1. Data scope and scalability

[Source-size evidence](results/source-sizes.json) covers three repetitions per
source size in the original two-round workload. Its largest source contains
**1,000,002 transactions; the final scoped subset contains 409**. This is row-scope
reduction, not measured physical storage savings or a comparison with optimized
SQL or other sandbox systems.

```bash
python -m benchmarks.benchmark --repetitions 3 --out benchmarks/runs/source-sizes-new.json
```

`benchmark.py` uses `legacy.py` and the measured cloud wrapper. Legacy investigation
logic is isolated from the current public CLI. `benchmark_probe.py` runs alongside
the uploaded worker to measure execution details.

## 2. Isolation and access control

[Isolation evidence](results/isolation.json) records matched allowed/denied HTTPS
probes and bounded tests of workspace, source data, and credential exposure.
These establish behavior in the tested cases, not universal isolation or production
security. Controlled probe settings are distinct from the demo's deny-egress policy.

```bash
python -m benchmarks.test_isolation --out benchmarks/runs/isolation-new.json
```

The supporting remote probe is `isolation_probe.py`.

## 3. Compute resource evaluation

[Resource evidence](results/resources.json) compares a fixed synthetic workload
across 1, 2, and 4 vCPU configurations, with three repetitions per group. The
measurements are exploratory. Requested CPU/RAM, measured process RSS, timings,
and billing are different quantities. Smaller configurations do not establish
lower billed cost. The adaptive sizing formula remains uncalibrated.

```bash
python -m benchmarks.benchmark_resources --repetitions 3 --records 100000 --out benchmarks/runs/resources-new.json
```

## 4. Real end-to-end Archil demo

[Release validation](results/release-validation.json) contains the
`default_aggregate_cloud` sample: **100,002 source rows → 21 → 41 → 61 scoped rows**
over three real MicroVM executions. It records aggregate decisions, targeted
verification, independent SQL agreement, unchanged source data, fresh result keys,
matching requested profiles, and deletion of its owned disk verified by 404.
OpenAI settings were explicitly disabled for that process. All requests used the
small profile; no live resizing, measured hardware allocation, or billing benefit
is inferred.

The same historical report also contains local aggregate, historical replay, and
one optional real LLM local check. Its nested replay records an older adaptive
experiment; it remains part of the unchanged historical artifact and is not
presented as the aggregate demo. The default replay selects the exact aggregate
cloud sample while preserving the full original report:

```bash
python -m demo.run --replay
```

Replay makes no model or cloud calls. `executed: false` and the historical label
refer to the replay operation; the selected sample keeps its recorded settings.

## Current validation and reproduction safety

```bash
# Offline regression suite, using only the standard library
python -m unittest discover -s tests -v

# New local aggregate and replay checks; no model or cloud calls
python -m benchmarks.validate_release

# Optional live integrations; uses service credits
OPENAI_MODEL=gpt-5.4-mini python -m benchmarks.validate_release --llm --cloud

# Second workload; local only, or one local and one real Archil run
python -m benchmarks.validate_release --workload incident
python -m benchmarks.validate_release --workload incident --cloud
```

New evidence goes into ignored `benchmarks/runs/`. Explicit output paths must be
new. Historical reports are not rewritten to claim that new code ran in the
cloud. Private logs and resource inventories stay under ignored `.venv/`.

The ten test modules retain product security, numerical verification, budgets,
lifecycle, strategy, and CLI coverage. Eight checks specific to archived validators
and evaluation metrics are archived with those tools. Seven product regressions
from the former evaluator tests are retained against the current Controller and
strategies. One transport test binds a loopback HTTP mock, without contacting a
real model provider.

Incident validation records file-scope growth, both pool-capacity outcomes,
cross-execution artifact digests, requested profile changes, and cleanup. It uses
the same validator rather than a separate phase-specific script. New incident
results remain in `benchmarks/runs/`; the four curated financial/infrastructure
artifacts and their checksums are unchanged. Historical replay remains financial.
Each artifact includes the actual code hashes used in that run.
The financial module relocation updates worker upload paths, subprocess module
names, and current validation hashes. Curated reports retain their original
content and source hashes; no historical run is relabeled as a run of the new layout.

Cloud tools track and delete only resources they create and verify deletion with
404. Ambiguous creation/cleanup remains unverified. They do not enumerate or delete
prior account disks and do not retry failed experiments automatically.

## Archived development experiments

Git tag `release-evidence-archive` preserves the entire repository before this
cleanup, including the strategy evaluator, fixture labels, phase-specific validators,
offline snapshots, their tests, and reproduction instructions. Negative results
remain accessible; archiving does not discard failed investigations.

```bash
git show release-evidence-archive:benchmarks/README.md
git show release-evidence-archive:benchmarks/results/strategy-evaluation.json
git show release-evidence-archive:benchmarks/evaluate_strategies.py
```

To reproduce a retired experiment, use the complete tagged revision in a separate
checkout so that its code, imports, fixtures, and reports stay together. The older
Phase 3 checkpoint and intermediate failures also remain in `v0.3.0`.

The archived 27-run comparison used nine synthetic cases, one sample per strategy
and case. Rules sometimes over-expanded; LLMs sometimes stopped early or claimed
completion inaccurately. These limitations still apply. Numerical correctness,
disclosure completeness, and objective completion are separate; `completed` is
not proof of a completed investigation. No general superiority or real-data
readiness is established by this prototype.
