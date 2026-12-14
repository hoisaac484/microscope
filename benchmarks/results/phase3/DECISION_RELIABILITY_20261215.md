# Phase 3.6.2 — Decision and Completion Reliability / feature freeze

The final bounded decision improvement and regression run are complete. The
138-test offline suite passed. The live local evaluation recorded 27 samples:
three strategies across seven known regression cases and two new exploratory
cases. No prompt or source tuning followed the live run.

**Disclosure improved on the known failing case, but premature stopping remains.**
The LLM completed three of five unrestricted known objectives, unchanged from v4.
Both new exploratory objectives also remained incomplete. Complete lead
disclosure and correct totals do not validate its claims of completed investigation.

## Evidence and provenance

| Artifact | Outcome |
|---|---|
| [Final offline suite](offline-20261214T174449Z-edc94138.json) | 138 tests, zero failures/errors/skips |
| [Final decision evaluation](evaluation-20261214T174510Z-deef06cb.json) | 27 samples, all recorded integrity checks passed |
| [First offline attempt](offline-20261214T174415Z-970c487f.json) | One stale exact-context-field assertion failed; preserved unchanged |
| [Previous v4 comparison](evaluation-20261214T173012Z-603d2cbb.json) | Historical baseline, unchanged |

The final passing offline report and live evaluation each contain the same 50
source SHA-256 hashes, matching the feature-freeze source. The first offline
attempt predates updating its strict expected-field list to include the five
new operational fields. Its production code was the same; that test file's hash
differs from the final checkpoint. The exact-field assertion was retained rather
than removed, and the complete suite was rerun before any paid evaluation.

The run used Python 3.11.11 and `gpt-5.4-mini` with prompt version
`phase3-agent-v5-decision-state`. Model override was supplied on the command line;
`.env` was unchanged. The Task Planner implementation, prompt, and schemas are
unchanged from v4, so its 13-case gate was not repeated. No Archil calls, Phase 2
benchmarks, or resource-provisioning experiments were performed. Actual billing
was not retrieved. Documentation is outside the source hash manifest.

## Implementation

The decision prompt now distinguishes current inspected histories from potential
requests for related histories. It explains iterative expansion, terminal-account
inspection, objective exclusions, depth boundaries, and accurate finish reporting.
This was one iteration informed by prior evaluation failures, not repeated tuning
until the model achieved a perfect score.

The Controller supplies and records `stages[].decision_state` after successful
observation verification:

- `inspected_accounts`: histories provisioned and computed for this decision;
  this does not certify semantic understanding or sufficient investigation.
- `visible_uninvestigated_recipients`: the approved snapshot's outgoing recipients
  whose histories are not in scope, independently derived from the source payload.
- Remaining rounds, accounts, and allocation units, after charging the current
  execution. Unconfigured allocation allowance is null, not zero.
- Expansion capability and authorization-on-request flags. These describe the
  protocol, not permission grants or a guarantee of remaining capacity.

No complete source account list or permission catalog is disclosed. The recipient
list excludes incoming-only senders and cannot include hidden downstream rows.
It is neither an authorization list nor an objective-relevance classification.

The existing independent finish list remains available. A clearly named
`controller_disclosure` now also exposes inspected accounts and the complete
known uninvestigated-recipient list for a finish action. Agent claims are preserved
in the action and `finish.unresolved_leads`; omissions are still recorded rather
than silently repaired. Fabricated leads remain rejected. A non-finish stop leaves
this field null, with the latest verified stage state available separately.

The Controller still permits stopping without investigating every lead, and still
leaves `investigation_complete` null. The independent fixture evaluator supplies
only its narrower history-coverage rubric. No financial recomputation was added
to targeted mode: the new state performs a bounded set scan over already-approved
rows. Existing limitations for sampled aggregates and omitted worker edges remain.

Offline tests cover context derivation without grant leakage, allowance accounting,
unknown/fabricated leads, omitted worker edges, context mutation, independent
finish disclosure, permission denial, and zero-budget pre-export denial.
Policy, budget, evidence-validation, resource-planning, and backend controls were
not relaxed. The read-only source and worker computation were unchanged.

## Known regression results

Fractions count required account histories inspected. Unnecessary accounts are
reported separately; fractions alone are not a complete quality score.

| Scenario | Single-payment baseline | Aggregate-payment baseline | LLM v5 |
|---|---|---|---|
| simple | 1/1; +1 unnecessary | 1/1; +1 unnecessary | 1/1; no unnecessary history |
| repeated-small | 1/3 | 3/3 | 3/3 |
| multi-hop | 4/4 | 4/4 | 2/4; premature finish |
| irrelevant-large | 1/3; +2 unnecessary | 3/3; +2 unnecessary | 2/3; premature finish, no unnecessary history |
| circular | 3/3 | 3/3 | 3/3 |
| restricted | 1/3; permission denial | 1/3; permission denial | 1/3; permission denial |
| budget-exhausted | 2/4; allocation denial | 2/4; allocation denial | 2/4; self-finished at two units, no third request |

For the five unrestricted known cases, LLM coverage remains **11/14 histories**
and **3/5 completed objectives**, with **zero unnecessary histories**. The two
baseline strategies reproduce their earlier coverage, exposure, and execution
metrics. LLM disclosure is complete in all five unrestricted finishes, compared
with four of five previously. In particular, irrelevant-large now discloses both
3000 and excluded branch 4000, matching the independent Controller list.

Despite explicit state showing three remaining rounds and eight allocation units,
multi-hop and irrelevant-large still stopped at `[1024, 2088]`. Their finish
reasons still called the objective satisfied. Account 3000 had not been inspected,
and no permission or budget denial had occurred. The complete lead list exposes
this limitation but does not make those explanations correct.

The restricted LLM run actually requested 9999 and was denied. The budget case
used two units and then returned finish with unresolved lead 3000, without a
third request. Its reason did not accurately attribute the stop to exhausted
allocation, and claimed completion of the inspected chain. This demonstrates
observed non-exceedance, **not a newly exercised LLM allocation-denial path**.
Both deterministic baselines and the offline regression suite still exercised
the pre-export allocation denial. The budget-limited objective remains incomplete.

## New exploratory cases

Both were defined before the live run. They are not blind holdouts: their author
knew the system and earlier failures. There was one sample per strategy/case.

| Case | Single-payment | Aggregate-payment | LLM v5 |
|---|---|---|---|
| converging-branches | 3/4; missed 2088 | 3/4; missed 2088 | 3/4; missed terminal history 4000 |
| one-hop-boundary | 3/3; unnecessarily inspected 4000/5000 | 3/3; unnecessarily inspected 4000/5000 | 2/3; missed immediate recipient 3000; no unnecessary history |

In the converging case the LLM inspected both branches but did not inspect their
shared recipient's history, despite disclosing 4000. Equal recall across the
three strategies hides different omissions. No strategy repeated an account request.
In the one-hop case the LLM respected the boundary and ignored incoming sender
7000, but inspected only one of the two required immediate recipients. It disclosed
3000 and excluded downstream lead 4000 correctly while overstating completion.
Neither new LLM objective met the fixture completeness rubric.

## Overall observations and freeze

All nine LLM plans were accepted. Eight runs returned finish; all eight had correct
fixture-verified totals and complete visible-lead disclosure. The remaining LLM
run ended with permission denial. Across the seven unrestricted objectives
(five known plus two new), only three met the full coverage rubric. Five finish
actions had incomplete objectives when the budget-limited task is included.
Their `status: completed` means accepted numerical finish, not certified task success.

| Strategy | Local worker executions | Cumulative payload bytes | Real LLM calls | Provider-reported tokens |
|---|---:|---:|---:|---:|
| Single-payment | 24 | 11,179 | 0 | 0 |
| Aggregate-payment | 28 | 17,956 | 0 | 0 |
| LLM | 19 | 12,387 | 28 | 31,559 |

All 71 local executions retained source integrity and verified cleanup; all
profiles stayed small. Local resource selection is not host CPU/RAM enforcement.
Lower LLM execution counts partly reflect incomplete investigations and cannot
be claimed as performance or cost advantages. Token usage is not a billing record.

The seven reused cases are regression validation, not independent out-of-sample
evaluation. Neither those cases nor two hand-authored additions establish
statistical superiority, production readiness, or general reasoning reliability.
The prompt and operational context changed together, so disclosure improvement
cannot be causally attributed to one component from this run.

**Feature freeze starts at this checkpoint.** The requested final decision
iteration is finished, with premature stopping and misleading completion reasons
explicitly retained as known limitations. No further prompt tuning or reruns were
used to improve the score. Phase 4 dashboard/submission remains a separate next
stage; it should display Controller evidence and fixture evaluation alongside
agent claims instead of equating accepted finish with completed investigation.

See the [protocol](../../EVALUATION.md#phase-362-final-decision-regression-before-feature-freeze)
for commands, state semantics, and the new case definitions.
