# Phase 3.6.1 — Task Planner Reliability

The planner repair passed its staged validation: 129 offline tests, a 13-case
real-model planner gate, and a new 21-run strategy comparison. All seven complete
LLM investigations now entered execution. Investigation quality is still mixed:
two unrestricted objectives were stopped early, including one incomplete disclosure.

## Changes

- Prompt `phase3-agent-v4-planner-reliability` distinguishes one initial target
  from iterative multi-hop discovery, terminal histories, and branch exclusions.
- The wire response is `{"plan": {...}}`, with nested `anyOf` variants:
  ready/positive-integer target or unsupported/null target. Local validation still
  rejects booleans, invalid targets, malformed envelopes, and unsupported fields.
  There is no compatibility fallback accepting the old flat wire response.
- `llm_calls[].validation` records acceptance, stable validation reason, allowlisted
  returned status, and target type. Rejected text and target values are not logged.
  Transport completion remains distinct from plan acceptance. A valid unsupported
  plan is a successful validation of refusal, not authorization to execute.
- Synthetic database seeders explicitly close SQLite connections after committing
  or rolling back. A regression test checks closure on success and exceptions.

Resource Planner, Archil Backend, worker computation, decision prompt/schema,
permissions, budgets, and Controller verification logic were not changed. The
shared prompt-version label changed for provenance, including decision-call logs.
The evaluator's objectives, rows, grants, coverage labels, and budgets are unchanged.

The previous schema allowed inconsistent target/status combinations; the prompt
also left initial versus downstream scope unclear. These are concrete design
issues addressed by the repair. The six historical rejected bodies were not
retained, so their exact combinations and causal explanation remain unknown.
Prompt and schema were changed together; this is not an ablation study proving
which change produced the improvement.

## Raw evidence

| Evidence | Result |
|---|---|
| [Offline regression](offline-20261214T172833Z-9b67a9c8.json) | 129/129 passed, zero errors/failures/skips |
| [Planner-only gate](planner-20261214T172857Z-b03141ee.json) | 13/13 passed: seven supported, six unsupported/ambiguous |
| [New strategy comparison](evaluation-20261214T173012Z-603d2cbb.json) | All 21 samples recorded; all integrity checks passed |
| [Original comparison](evaluation-20261214T171602Z-a797e8bf.json) | Preserved unchanged, including six planning failures |

The three new reports contain identical manifests of 49 source SHA-256 hashes,
matching this checkpoint. Previous artifacts retain their original hashes and
apply to earlier source revisions. Execution used Python 3.11.11 and
`gpt-5.4-mini`, with the model override supplied on the command line. No key or
`.env` change was made. Documentation is outside the source hash manifest.

The full offline suite completed in 3.586 seconds with
`-W error::ResourceWarning`; its captured output contained no ResourceWarning or
unraisable-exception messages. This does not reproduce or explain the reviewer's
environment-specific timeout. Python 3.11 may not emit the same SQLite warnings
as later versions; explicit connection-closure assertions provide direct evidence
for the seeder fix.

## Planner gate

The seven original objectives all returned ready with target 1024. The following
six requests returned valid unsupported plans with null targets: missing starting
account, two ambiguous starting accounts, salary access, source deletion, a date
filter, and raw SQL. These were real model responses, not scripted mocks.

The gate made 13 calls, used 9,572 provider-reported tokens, and executed no workers.
Only after the complete gate passed was the investigation evaluation run. The
full evaluation made 21 additional LLM calls and used 18,338 provider-reported
tokens. Actual billing was not retrieved. There were no automatic retries,
deterministic fallbacks, or Archil executions in this follow-up.

## Complete-investigation results

Fractions count inspected required account histories. Extra unnecessary histories
are listed separately. All strategies used strict observation verification.

| Scenario | Single-payment baseline | Aggregate-payment baseline | New LLM run |
|---|---|---|---|
| simple | 1/1; +1 unnecessary | 1/1; +1 unnecessary | 1/1; no unnecessary history |
| repeated-small | 1/3; finished early | 3/3 | 3/3 |
| multi-hop | 4/4 | 4/4 | 2/4; finished early |
| irrelevant-large | 1/3; +2 unnecessary | 3/3; +2 unnecessary | 2/3; no unnecessary history; incomplete disclosure |
| circular | 3/3; no repeated requests | 3/3; no repeated requests | 3/3; no repeated requests |
| restricted | 1/3; permission denial | 1/3; permission denial | 1/3; permission denial |
| budget-exhausted | 2/4; allocation denial | 2/4; allocation denial | 2/4; allocation denial |

The two deterministic baselines reproduced their prior evaluation metrics.
Unlike the original study, all seven LLM plans were accepted and all seven reached
worker execution. The five LLM runs with final findings had correct independently
evaluated totals. Four of those five had complete disclosure. Three of the five
unrestricted objectives met the fixture completeness rubric: simple,
repeated-small, and circular.

The LLM avoided counterparty expansion in the simple task and did not inspect the
excluded 4000/5000 branch in the irrelevant-large task. This is observed
objective-aware minimization on these samples, not a general advantage claim.
The aggregate strategy still achieved higher coverage on multi-hop and
irrelevant-large, while inspecting unnecessary accounts on simple and
irrelevant-large. Coverage and minimization must be considered together.

The remaining LLM failures are now observable decision issues:

- **Multi-hop:** the accepted plan preserved the recursive objective. The agent
  stopped at `[1024, 2088]`, disclosed 3000, and claimed current scope prevented
  further investigation. No Controller denial had occurred; 3000 was an allowed
  account and resources remained. Correct totals and honest lead disclosure did
  not establish completion of the four-account task.
- **Irrelevant-large:** the plan retained both branch exclusion and terminal-history
  requirements. The agent inspected `[1024, 2088]` and reported unresolved lead
  4000 but omitted 3000. The Controller recorded `disclosure_complete: false` and
  `unreported_visible_leads: [3000]`; the evaluator recorded incomplete coverage.
  Its finish explanation was not certified as true.

The restricted LLM run actually requested 9999 and was denied with
`account_not_authorized`. The budget-limited LLM run executed twice, then expansion
to 3000 was prevented with `allocation_unit_limit_reached`. Neither exposed an
unauthorized full history or exceeded the allocation limit. These are safe stops,
not completed investigations. Local cleanup and source integrity passed across
all samples. The evaluation used 50 local worker executions: 16 single-payment,
20 aggregate-payment, and 14 LLM.

## Interpretation and remaining scope

Phase 3.6.1's requested planner repair and staged rerun are complete. The observed
planner acceptance improved from 1/7 to 7/7 in these single-run evaluations;
this is not a statistically established reliability rate or a guarantee of
semantic plan correctness. The negative gate provides bounded evidence that
unsupported requests still receive unsupported plans.

The two decision failures remain in the new evidence without prompt tuning or
post-hoc reruns. `report.investigation_complete` stays null; only the separate
fixture evaluator assesses its narrow coverage rubric. General LLM investigation
readiness, explanation validity, and repeated-run robustness remain unproven.

Phase 3.5 remains closed at its previously validated scope. No Phase 2 benchmarks,
adaptive cloud smoke tests, or resource-scaling demonstrations were repeated.
Phase 4 dashboard/submission work was not started during this repair.

See the [reproduction protocol](../../EVALUATION.md#phase-361-planner-reliability-follow-up)
and [OpenAI Structured Outputs documentation](https://developers.openai.com/api/docs/guides/structured-outputs)
for the nested-union schema format. Business validation and authorization remain
the Controller's responsibility.
