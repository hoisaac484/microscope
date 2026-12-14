# Phase 3.3 / 3.4 real LLM validation

Passed on **2026-12-15, 00:09:02–00:09:40 Hong Kong time** (2026-12-14
16:09:02–16:09:40 UTC in the JSON). The run used `gpt-5.4-mini`, strict JSON schema
responses, local Python 3.11.11, and Archil SDK 0.27.0 in `aws-us-east-1`.
[Raw redacted evidence](agent-20261214T160902Z-f27897d8.json) contains complete
controller reports, source hashes, API usage metadata, and cleanup checks.

| Mode | Result | Worker executions | Approved scope | Records per round | Input bytes | CLI wall time | Model calls / reported tokens |
|---|---|---:|---|---|---:|---:|---|
| Deterministic local | Completed | 1 local | 1024 | 30 | 2,192 | 0.093 s | 0 / 0 |
| LLM local | Completed | 2 local | 1024, 2088 | 30 → 31 | 4,472 | 8.836 s | 3 / 2,066 |
| LLM cloud | Completed | 2 MicroVMs | 1024, 2088 | 30 → 31 | 4,472 | 28.784 s | 3 / 2,076 |

Each LLM run used one planning call and two decision calls. All six successful
model calls returned complete structured responses. The cloud used the fixed
Python image, 1-vCPU/2-GiB configuration, and deny-egress policy. Both remote
executions exited zero and returned fresh, execution-specific observations.
The one new task disk was deleted and a subsequent lookup returned HTTP 404.
All three modes matched independent SQL totals, preserved the source database,
and verified cleanup. Prior retained demo disks were not enumerated or modified.

## What the model actually did

The fixture has thirty $200 payments from 1024 to 2088, followed by a $6,000
payment from 2088 to 3000. The deterministic strategy stopped at 1024 because no
single outgoing payment crossed its $1,000 threshold. In both LLM runs, the model
requested 2088 using the thirty real payment IDs. Policy independently validated
the evidence and grant, then allowed expansion.

The model then chose `finish`. It **did not request account 3000's full history**.
The transfer to 3000 was visible within the approved 2088 snapshot. This establishes
real model-driven expansion below the baseline threshold and valid scoped totals.
It does not establish complete downstream investigation, higher recall, or overall
superiority over deterministic rules. The finish action contains computed findings,
not an explanation of why the model stopped; no hidden reasoning was requested
or recorded. Full quality evaluation remains Phase 3.6 work.

## Configuration failure retained

Two earlier attempts stopped in task planning, before Archil resource creation:

- [Initial failed run](agent-20261214T160713Z-86f084ac.json): `llm_http_error`.
- [Diagnostic failed run](agent-20261214T160746Z-1ae9563e.json): HTTP 404,
  `model_not_found` for the configured `gpt-5-mini`.

The account model list did not contain `gpt-5-mini`. After the user selected the
listed `gpt-5.4-mini`, the successful run used an environment override. The user's
`.env` model value was left unchanged. HTTP diagnostics now expose only numeric
status and allowlisted error codes, never the raw error body or credentials.
The current offline suite passes **76 tests**, including these diagnostics and a
real helper round-trip against a loopback mock provider.

## Reproduce

With local keys configured, use the selected model explicitly:

```bash
OPENAI_MODEL=gpt-5.4-mini .venv/bin/python -m benchmarks.validate_agent
```

This creates new evidence and consumes provider and Archil credits. Model decisions
can vary; exact account coverage is recorded rather than forced to match this run.
There are no automatic retries. The historical Phase 2 and Phase 3.1/3.2 JSON files
remain unchanged. Each report's hashes identify its own code revision; the first
failure predates the safe HTTP diagnostic change.

Single runs are not latency benchmarks. Reported token usage is API metadata,
not retrieved billed cost. Model API calls happen on the controller; MicroVMs
receive no model credentials. Network probes were not repeated. Remote cancellation,
comprehensive isolation, and actual billing remain unverified.
