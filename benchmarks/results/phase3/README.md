# Phase 3 dynamic cloud validation

The three requested functional scenarios passed on 2026-12-14, from 15:38:54 to
15:39:52 UTC. [Raw redacted evidence](dynamic-20261214T153854Z-a24e72f8.json) includes
the source SHA-256 hashes, complete controller reports, backend execution counts,
upload sizes, and checks. No Phase 2 benchmark was rerun or historical report changed.

Environment: local Python 3.11.11, Archil SDK 0.27.0, `aws-us-east-1`, image
`python:3.13`, requested 1 vCPU / 2 GiB, and deny-by-default network egress.

| Scenario | Status / reason | Worker executions | Uploaded records by round | Input bytes | CLI wall time | Cleanup |
|---|---|---:|---|---:|---:|---|
| Normal | `completed` / `worker_finished` | 3 | 21 → 41 → 61 | 9,300 | 25.961 s | Verified 404 |
| `--max-rounds 1` | `budget_exceeded` / `round_limit_reached` | 1 | 21 | 1,628 | 15.236 s | Verified 404 |
| `--allowed-accounts 1024,2088` | `policy_denied` / `account_not_authorized` | 2 | 21 → 41 | 4,729 | 16.405 s | Verified 404 |

Normal execution matched independent SQL totals. All three source databases were
unchanged. The round limit prevented a second export/execution; the permission
limit denied account 3000 and prevented a third export/execution. Backend inventory
counts agree with controller reports. Each of the six executions exited zero and
produced its own result file with a matching execution ID. All three newly created
task disks were deleted and subsequent lookups returned HTTP 404. The validator
exited zero; the two intentionally stopped demo commands exited one as expected.

## Reproduce

From the project root, with the existing local Archil configuration:

```bash
.venv/bin/python -m benchmarks.validate_dynamic
```

This consumes Archil credits. Each invocation creates new evidence instead of
overwriting this run. CLI logs and disk inventories remain private under `.venv/`.
The offline suite uses no credits:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

All 45 offline tests passed, including actual local process termination without
a PID-file startup assumption, the real worker's execution-specific envelope,
and rejection of missing, stale, mismatched, or malformed cloud results.

## Limits of this evidence

- One run per scenario establishes functional behavior, not latency distributions.
  CLI wall time includes source seeding, integrity checks, and cleanup; it is not
  MicroVM provisioning time or the report's workspace-budget elapsed time.
- No remote cancellation or queue-timeout fault was injected. Killing a local
  SDK helper is not evidence that a remote VM immediately stops.
- Egress policy was configured and accepted; network probes were not repeated.
- Actual billed units and cost were not retrieved. Six executions is not a billing claim.
- The earlier retained smoke/demo disks were not enumerated or modified.
- SQL verification establishes totals for the approved scope, not investigation
  completeness. The existing $1,000 threshold remains in the worker and policy.
  LLM integration and strategy/policy separation are future work.
