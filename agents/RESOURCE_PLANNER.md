# Phase 3.5: conservative adaptive resource planning

The trusted Controller can select a compute profile before each approved worker
execution. Selection uses only the scoped payload's byte size and record count.
The mother database's size and model-generated reasons do not increase resources.
The fixed baseline remains the default; adaptive selection is explicit:

```bash
python3 microscope.py --dynamic --verification targeted --resource-policy adaptive --out report.json
# Add --cloud for real Archil execution, or --agent llm for model decisions.
# Keep the existing fixed profile for comparisons:
python3 microscope.py --dynamic --resource-policy fixed --out report.json
```

The existing registered workload is a single-process `transaction_summary`.
Default data limits fit the small profile. More CPUs are not assumed to improve
that workload; a larger coupled profile is selected only to satisfy the memory
estimate. Other workloads must be registered with an appropriate model before
use. There is no learned resource predictor or model-selected compute override.

## Profiles and controller ceilings

| Profile | Requested vCPU | Requested memory | Planning allocation units |
|---|---:|---:|---:|
| small | 1 | 2,048 MiB | 1 |
| medium | 2 | 4,096 MiB | 1 |
| large | 4 | 8,192 MiB | 2 |

`ComputeProfile` and `ResourceLimits` are immutable. The CLI accepts trusted
`--max-vcpu`, `--max-memory-mib`, and `--max-allocation-units` ceilings; defaults are
4, 8,192, and 10. Profile names must exactly match the allowlisted CPU/RAM pair.
No model response can change the catalog, ceilings, image, network policy, or keys.

Allocation units are a conservative reservation proxy normalized to 2 vCPU /
4,096 MiB: `max(1, ceil(vcpu / 2), ceil(memory_mib / 4096))`. They are not retrieved
billing records, token costs, CPU time, or a promise of cost savings. Storage,
model usage, network transfer, and account pricing are outside this counter.
Archil documents these sizing parameters and the default normalization in its
[serverless execution documentation](https://docs.archil.com/compute/serverless-execution).
The integration was also checked against the installed SDK 0.27.0 signature.

## Selection and enforcement

The initial heuristic is:

```text
estimated bytes = 256 MiB + 12 × payload bytes + 256 × record count
```

The planner rounds this estimate up to MiB and picks the smallest permitted
profile whose memory is at least the estimate with 25% of requested memory left
as headroom. These coefficients are deliberately conservative starting values,
not measured RSS, calibrated predictions, or a security boundary. Fixed mode
uses only small and rejects an estimate that no longer fits, rather than silently
changing resources. Adaptive mode re-evaluates every approved snapshot.

Before committing an expansion, the controller checks that the candidate snapshot
can obtain a permitted profile within the remaining allocation budget. Failure
stops with `budget_exceeded`, keeps the previous scope, and prevents the next
export. Immediately before dispatch, the controller rechecks and reserves the
allocation. Failed dispatched attempts still consume the reservation. No automatic
retry, OOM-driven escalation, or undersized-profile fallback is implemented.

`ArchilBackend.configure_resources()` passes the selected profile through its
trusted helper job. The helper validates the profile again before disk creation
or upload, then supplies `vcpu_count` and `mem_size_mib` to `disk.exec()`. It retains
the task disk across rounds and leaves the image, deny-egress policy, command
deadline, output freshness, and owned-disk cleanup behavior intact. Requested
profile metadata is recorded in the private execution inventory.

Local mode evaluates the same plans but does **not** enforce CPU/RAM isolation on
the host. It explicitly reports `planning_only_local` and
`host_resources_enforced: false`. Cloud reports say `archil_exec_request` and
`actual_allocation_measured: false`; these are requested settings, not runtime
hardware measurements. The legacy `request_compute` action still escalates for
review instead of allowing a model claim to bypass resource policy. The LLM
provider continues to expose only request-data, finish, and escalate actions.

## Walkthrough and evidence

- `ResourcePlanner.plan`: estimate the approved workload, select a profile, and
  check caps without charging a reservation.
- `ResourcePlanner.reserve`: recheck the decision and charge an execution attempt.
- `run_workspace`: preflight resources before scope commit, configure the backend,
  reserve resources, then execute under the existing data/runtime budgets.
- `resource_plan` and `resource_application` in each stage record the decision and
  what the backend did; `resource_planning` reports limits and cumulative usage.

The [pre-Phase-3.5 regression](../benchmarks/results/phase3/REGRESSION_20261215.md)
was committed as `e77c41b` before this implementation. It includes one real LLM
strict-local run and one targeted-Archil run using the original small profile.
It does not validate this newly added adaptive provisioning path.

The initial Phase 3.5 checkpoint was verified **local/offline**:

- [111-test execution evidence](../benchmarks/results/phase3/offline-20261214T165553Z-44667cc1.json)
  covers profile selection, immutable limits, invalid types, exact budget limits,
  denial before the next export, failed-attempt accounting, local enforcement
  disclosure, SDK parameter forwarding, and unchanged network restrictions.
- [Local CLI evidence](../benchmarks/results/phase3/resource-planner-local-20261214T165555Z.json)
  records fixed and adaptive executions. Both completed three rounds with
  21 → 41 → 61 records, 9,300 cumulative input bytes, SQL match, unchanged source,
  and cleanup. Both correctly selected small for all three rounds, reserving
  three planning units. No artificial scale-up was introduced.

The offline SDK contract test changes small → medium → large on the same fake
disk and checks that only CPU/RAM settings change. It is not live cloud evidence.
No Phase 2 experiments were rerun.

The subsequent [live validation and comparative evaluation](../benchmarks/results/phase3/PHASE35_36_20261215.md)
passed both adaptive cloud smoke cases, with three executions on small and two
owned disks deleted and verified with 404. The LLM smoke finished after one round;
the deterministic two-unit case stopped before the third account expansion.
Requested profiles matched the helper inventory, and fresh results were checked.

Basic adaptive cloud provisioning is now validated. Live profile resizing,
memory-estimate calibration, actual CPU/RAM allocation, Controller/MicroVM peak
RSS, latency comparisons, and actual costs remain unmeasured. The local quality
comparison records six rejected LLM task plans; it does not demonstrate a general
agent advantage or a quality/resource tradeoff improvement.
