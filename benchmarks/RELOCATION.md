# Phase 2 baseline and v0.2.0 relocation

The annotated `phase2-baseline` Git tag preserves the verified source tree before
repository reorganization. The original four JSON reports under `results/` are
byte-for-byte unchanged, including their historical `code_sha256` fields. Verify
those hashes against `git show phase2-baseline:<recorded-path>`, not the relocated
and subsequently edited working tree. Hash equality links evidence to code; it
does not independently authenticate a cloud execution.

| Historical path | v0.2.0 path |
|---|---|
| `benchmark.py` | `benchmarks/benchmark.py` |
| `benchmark_resources.py` | `benchmarks/benchmark_resources.py` |
| `benchmark_probe.py` | `benchmarks/benchmark_probe.py` |
| `cloud_test_support.py` | `benchmarks/cloud_test_support.py` |
| `test_archil.py` | `benchmarks/test_archil.py` |
| `test_isolation.py` | `benchmarks/test_isolation.py` |
| `isolation_probe.py` | `benchmarks/isolation_probe.py` |
| `example-report.json` | `examples/example-report.json` |

The application and offline tests retain their locations. `configuration.py`
provides one standard-library-only `.env` loader for cloud entry points. Explicit
environment settings win over the project-root `.env`; values are parsed as text,
never executed. Local investigation runs do not load cloud credentials.

Future evidence hashes Python sources in the root, `benchmarks/`, and `tests/`
using project-relative path names. Virtual environments and private inventories
are excluded. Existing historical reports are never rewritten to reflect moves.

## Release verification

The original eight offline tests plus five new configuration/path checks pass.
All four paid experiment entry points import and support `--help` without making
cloud calls. Investigation function ASTs match the baseline. One full cloud demo
is rerun for the release; the 37 historical experiment calls are not repeated.
The release run is recorded separately in `results/v0.2.0-smoke.json`.
It completed with exit code 0, 21 then 41 scoped records, matching SQL baselines,
and an unchanged source. Its new disk was deleted and a subsequent lookup returned
404. The two earlier retained disks remain untouched.

## Deliberately deferred to Phase 3

- The original application and functional smoke test still retain their disks.
  The release verifier deletes only its own newly created disk after recording
  evidence; it does not change that CLI behavior or delete earlier demo disks.
- Shared lifecycle management, hard controller deadlines, and recovery after a
  local inventory write failure remain follow-up work.
- Actual account billing has not been retrieved or audited.
- General sandbox security and cross-tenant API authorization remain unproven.

The v0.2.0 release preserves the original two-round investigation, policy grants,
100,000-cent threshold, and result verification. No Phase 3 agent logic is added.
