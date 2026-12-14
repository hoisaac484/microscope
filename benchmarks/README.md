# Phase 2 cloud experiments

The investigation stays at two rounds with a 100,000-cent threshold. The scripts
here measure the infrastructure around the original `microscope.demo()` and
`worker.py`; they do not introduce an LLM or adaptive resource allocation.

## Reproduce

Install the pinned dependency in the project virtual environment. The following
scripts accept `ARCHIL_API_KEY` and `ARCHIL_REGION` from the environment or the
project's ignored `.env`. Only those two settings are parsed; no shell code is
executed and the key is never passed into a worker.

```bash
.venv/bin/python -m pip install -r requirements-cloud.txt
# Optional functional smoke test (retains its disk):
.venv/bin/python -m benchmarks.test_archil
# Isolation and benchmarks (clean up their own disks):
.venv/bin/python -m benchmarks.test_isolation --out benchmarks/results/new-isolation.json
.venv/bin/python -m benchmarks.benchmark --repetitions 3 --out benchmarks/results/new-source-sizes.json
.venv/bin/python -m benchmarks.benchmark_resources --repetitions 3 --records 100000 --out benchmarks/results/new-resources.json
```

These are opt-in paid cloud operations. The optional smoke test makes 3 calls.
The isolation and benchmark defaults perform 4 isolation calls,
24 source-size calls, and 9 resource-size calls. Larger resource profiles may be
billed as multiple calls. Actual billed units and cost are not collected.

## What each experiment establishes

- `test_isolation.py`: a second disk has a marker verified by its own execution.
  The main task receives only 41 approved records and bounded probes. With the
  same 1-vCPU/2-GiB profile, HTTPS requests are attempted before, during, and after
  a deny-egress execution. Both hostname-based HTTPS and a pinned public IPv4
  HTTPS route are tested. The test also attempts reads at selected source,
  credential, and other-workspace paths, checks record fields and scope, and
  detects exact propagation of controller secrets in environment variables.
- `benchmark.py`: three complete two-round investigations for each of 1,000,
  10,000, 100,000, and 1,000,000 random source rows, plus the two seeded transfers.
  Each run uses a new disk and the unchanged SQL verifier and policy logic.
- `benchmark_resources.py`: the same 100,000-record synthetic worker input for
  1-vCPU/2-GiB, 2-vCPU/4-GiB, and 4-vCPU/8-GiB profiles. Order rotates across three
  repetitions. The worker runs stage two and is checked against independent
  arithmetic totals. This workload is separate from source database scaling.

`benchmark_probe.py` wraps the original worker to collect its elapsed time,
process peak RSS, observed CPUs, CPU affinity, total VM memory, optional cgroup
limits, and cross-execution state. The controller measures upload, execution,
download, and provisioning separately. Non-streaming exec exposes SDK timing;
its queue time includes VM startup and mounts, and the SDK may estimate timing
when it falls back to polling. This differs from the original streaming demo.

For source-size runs, `end_to_end_s` includes disk creation, extraction, both
executions, transfers, and independent verification; it excludes source seeding
and cleanup, which are measured separately. For resource runs, `total_s` includes
upload, one execution, and download, but excludes the reused disk's creation.
Neither should be directly compared with the original demo's sum of selected
operation timers as though they measured the same interval.

## Evidence and limitations

Raw redacted JSON lives in `results/`. Reports include samples, code hashes,
versions, region, failures, and cleanup outcomes. The original successful cloud
demo is preserved in `results/cloud-demo.json` with its disk ID removed.

Three samples are exploratory. Report median, minimum, and maximum; do not draw
stable p95 or cost conclusions. Image caching is uncontrolled, and no run is
labelled definitively cold or warm. Resource profiles change CPU and RAM together;
this does not isolate their individual effects. The current worker is a single
Python process, so extra vCPUs are not expected to guarantee a speedup. Peak RSS
includes the wrapper as well as the worker.

Passing network probes establishes the tested HTTPS routes were blocked. It does
not establish that all protocols, addresses, or exfiltration paths are blocked.
The public `example.com` endpoint is not operated by this project. Workspace
checks establish absence at tested filesystem paths, not cross-tenant API
authorization or resistance to sandbox escapes. SQLite has no source password;
credential tests use the real controller API key's hash and a synthetic source
credential's hash. Plaintext credentials are never uploaded.

## Resource ownership and cleanup

`benchmarks.cloud_test_support.DiskPool` records each newly created disk in an ignored local
`.venv/phase2-resources-*.json` inventory. On ordinary success or failure it deletes
only disks from that run and requires a subsequent lookup to return HTTP 404.
Cleanup failures fail the experiment and remain in its report. A process kill or
an ambiguous creation timeout can leave resources requiring manual reconciliation
using the private inventory. There is no automatic retry of a whole experiment.

The earlier smoke test and original `microscope.py --cloud` demo intentionally
retain their disks. These new experiments never enumerate or delete existing
account disks. Automatic cleanup has not been added to those original scripts.

## Historical source layout

The four original JSON reports and their recorded hashes are unchanged. Their
source paths refer to the `phase2-baseline` tag, before the experiment files moved
into this package. New reports use project-relative source paths and include
Python files in the root, `benchmarks/`, `core/`, `infrastructure/`, `agents/`, `examples/`, and `tests/`, excluding virtual
environments. See [RELOCATION.md](RELOCATION.md) for the mapping.

Use a new `--out` filename for each rerun, as shown above, to preserve the recorded
historical JSON. The CLI default filenames still refer to the original report
locations for compatibility and would overwrite them if used for a fresh run.

Run modules from the project root. Default evidence output paths are anchored to
the project root; an explicit `--out` path remains relative to your working
directory unless you supply an absolute path. `python -m unittest discover -s
tests -v` runs only offline checks. Do not rerun paid cloud experiments merely to
verify imports after a file move.

## Phase 3 dynamic cloud validation

```bash
.venv/bin/python -m benchmarks.validate_dynamic
```

This separate opt-in command uses Archil credits: three scenarios, six expected
worker executions, and three new task disks. It runs the actual dynamic CLI for
normal completion, `--max-rounds 1`, and `--allowed-accounts 1024,2088`. It checks
reported decisions against the backend's recorded upload counts and execution
results, then verifies deletion of each owned disk. Expected budget and permission
stops have CLI exit code 1; the validator succeeds only when they match expectations.

The default creates a unique `results/phase3/dynamic-<timestamp>-<id>.json` report.
An explicit `--out` must also be a new path. Reports contain redacted evidence and
source hashes; private CLI logs and inventories stay under ignored `.venv/`.
There are no automatic full-run retries. These are single functional checks,
not latency benchmarks, remote cancellation fault tests, or billing measurements.
Phase 2 evidence and previously retained disks are left untouched.

## Phase 3.3 / 3.4 real LLM validation

```bash
.venv/bin/python -m benchmarks.validate_agent --local-only
# Or validate local first, then Archil, in a single run:
.venv/bin/python -m benchmarks.validate_agent
```

Configure the ignored `.env` as described in [agents/README.md](../agents/README.md).
This opt-in command uses real model credits; the second form also uses Archil.
It compares deterministic local behavior with LLM behavior on the synthetic
repeated-small-payment fixture. It records discovered accounts without making
model superiority a pass criterion. SQL totals, source integrity, action mode,
API-call status, and cleanup must pass. Cloud runs additionally check the private
execution inventory. The new default `results/phase3/agent-<timestamp>-<id>.json`
never overwrites earlier evidence. Failures save partial reports and do not retry.

The agent validator accepts `--verification strict|targeted` and an optional
`--cloud-verification` override, checks the actual mode and finish metrics, and
records per-stage coverage. Defaults remain strict. The older dynamic validator
explicitly uses strict. Earlier raw reports are not rewritten or relabelled.
`python -m benchmarks.run_offline_tests` saves per-test JSON evidence without
external API calls. See the [pre-Phase-3.5 regression](results/phase3/REGRESSION_20261215.md).
No targeted cloud performance comparison has been performed.

## Phase 3.5 / 3.6 resource integration and strategy evaluation

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_resources
.venv/bin/python -m benchmarks.evaluate_strategies
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.evaluate_strategies --include-llm
```

The first command uses real Archil and model calls for exactly two smoke cases;
the comparison commands run workers locally, with real model calls only when
explicitly requested. Unique reports preserve previous evidence.

Read the [protocol](EVALUATION.md) before interpreting the metrics and the
[observed results](results/phase3/PHASE35_36_20261215.md) for all outcomes: 122
offline tests passed, both cloud smoke cases passed, and the 21-sample comparison
completed. Six of seven LLM cases failed target validation at planning time;
those cases did not exercise LLM decisions. No retries, prompt tuning, billing
claims, or performance superiority claims were introduced.

## Phase 3.6.1 planner reliability follow-up

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_planner
# Continue only after all supported and unsupported cases pass:
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.evaluate_strategies --include-llm
```

The [new evidence](results/phase3/PLANNER_RELIABILITY_20261215.md) records 129
offline tests, 13/13 planner-only cases, and 7/7 accepted plans in the full
comparison. The LLM still stopped early on two unrestricted objectives and omitted
one lead. Both old and new outcomes remain available; no cloud experiments were
rerun. See [the protocol](EVALUATION.md#phase-361-planner-reliability-follow-up)
for schema changes and safe rejected-plan diagnostics.

## Phase 3.6.2 final decision regression and feature freeze

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.evaluate_strategies --include-llm --decision-regression
```

This adds two predeclared exploratory cases to the seven known regression cases.
The [feature-freeze evidence](results/phase3/DECISION_RELIABILITY_20261215.md)
records 138 passing offline tests and 27 live/local samples. Eight LLM finishes
had correct totals and complete lead disclosure, but premature stopping persisted
on four unrestricted objectives. Known cases are regression validation; the two
new cases are not blind holdouts. No post-run prompt tuning, planner-gate rerun,
or cloud experiments were performed. See the [protocol](EVALUATION.md#phase-362-final-decision-regression-before-feature-freeze)
for operational-state and Controller-disclosure semantics.
