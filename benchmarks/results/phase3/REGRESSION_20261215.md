# Pre-Phase-3.5 targeted regression

Verified on 2026-12-15 Hong Kong time. This is functional regression evidence,
not a strict-versus-targeted performance benchmark.

- [Offline execution JSON](offline-20261214T165002Z-773037cb.json): **97 tests passed**,
  zero failures/errors/skips, with per-test/subtest results and source hashes.
- [Real LLM execution JSON](agent-20261214T165017Z-5a5e957f.json): one strict local
  LLM investigation followed by one targeted Archil LLM investigation, using
  `gpt-5.4-mini` and prompt `phase3-agent-v3-verification-coverage`.

| Run | Verification | Rounds | Scope | Disclosed unresolved leads | SQL / disclosure | Cleanup |
|---|---|---:|---|---|---|---|
| Deterministic local baseline | strict | 1 | 1024 | 2088 | Passed / complete | Verified |
| Real LLM local | strict | 2 | 1024, 2088 | 3000 | Passed / complete | Verified |
| Real LLM Archil | targeted | 2 | 1024, 2088 | 3000 | Passed / complete | Disk deletion verified by HTTP 404 |

Six model calls completed: one planner and two decisions per LLM run. The two
MicroVM executions exited zero, produced fresh outputs, and used the existing
1-vCPU/2-GiB configuration and deny-egress. No LLM key was sent to a MicroVM.
`numerical_verified` and `disclosure_complete` are true; `investigation_complete`
remains null in every run. Source files remained unchanged. The model's completion
reason is a claim, not an independently evaluated conclusion; the history of
account 3000 was not requested even though the reason describes downstream work.

The offline matrix exercises both verification modes for honest finish disclosure,
omitted leads, fabricated leads, incorrect totals, fabricated/out-of-snapshot
evidence, wrong evidence amounts, unauthorized expansion, and round-budget denial.
Separate tests show targeted verification can miss omitted edges and manipulated
sampled aggregates; reports disclose that coverage limit. Permission, action
evidence, budget, final SQL, credential separation, and no-fallback tests pass.

Reproduction commands (the second uses real credits):

```bash
.venv/bin/python -m benchmarks.run_offline_tests
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_agent \
  --verification strict --cloud-verification targeted
```

The local/default mode and cloud override are recorded in each new report. Earlier
raw evidence remains unchanged. Phase 2 source-size/resource/isolation experiments
and the earlier Phase 3.1/3.2 cloud suite were not rerun. No comparative timing,
memory, adaptive-resource, or cost benchmark was performed. Actual billing, remote
cancellation under faults, and broad investigation-quality evaluation remain open.
