# Phase 3.3 and 3.4: task planning and decisions

Implemented: an optional structured LLM task planner and controller-side decision
provider using an OpenAI-compatible Chat Completions API. Deterministic and LLM
CLI modes share computation, permissions, evidence checks, budgets, and cleanup.
The API client uses Python's standard library; no agent framework or OpenAI SDK
is required. [Real-model local/cloud validation](../benchmarks/results/phase3/AGENT_VALIDATION.md)
passed with `gpt-5.4-mini` on the repeated-small fixture. Both LLM runs expanded
to 2088 and then finished; neither requested 3000 history. Offline mocks exercise
control behavior, and this single live fixture does not establish general model quality.
The latest 138-test suite passed locally, including a real helper round-trip against a
loopback HTTP mock server. That test needs permission to bind a loopback socket;
it does not contact an external provider or consume credits.

## Run

Add these values to the ignored project `.env` (environment variables take priority):

```dotenv
OPENAI_API_KEY=your-local-key
OPENAI_MODEL=your-supported-model
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_RESPONSE_FORMAT=json_schema
```

Choose a model supporting Chat Completions structured outputs. The live run used
`OPENAI_MODEL=gpt-5.4-mini` as an environment override; the original `.env` value
`gpt-5-mini` was unavailable to this account and was not modified. The provider URL
is operator configuration; a model cannot change it. HTTPS is required, with HTTP
allowed only on loopback for local compatible servers. Redirects are rejected.
For a provider lacking strict structured outputs, explicitly select `json_object`;
local schema and policy checks still apply. There is no automatic format fallback,
retry, or deterministic fallback. An unavailable model or API fails visibly.

```bash
# Existing deterministic behavior, no API calls.
.venv/bin/python microscope.py --dynamic --out report.json

# Real LLM planner + decisions, computation in local subprocesses.
.venv/bin/python microscope.py --dynamic --agent llm \
  --scenario repeated-small \
  --request "Investigate account 1024 for repeated small payments and downstream movement" \
  --out report.json

# Same controller and LLM; computation on Archil with deny-egress.
.venv/bin/python microscope.py --dynamic --agent llm --cloud \
  --scenario repeated-small \
  --request "Investigate account 1024 for repeated small payments and downstream movement" \
  --out cloud-report.json

# Save new redacted evidence: deterministic local, real LLM local, real LLM cloud.
.venv/bin/python -m benchmarks.validate_agent
# Real LLM local only, without requiring an Archil SDK/key.
.venv/bin/python -m benchmarks.validate_agent --local-only
```

These LLM commands send the request and approved computed summaries to the
configured provider and consume its API credits. Cloud mode also consumes Archil
credits. The validation fixture is synthetic. Never use production records without
an appropriate policy for disclosure to that provider.

Access permission and external data-sharing permission are separate decisions.
Validating a summary against an approved snapshot does not itself authorize
sending it to OpenAI or another configured provider. The current CLI generates
synthetic data; a provider-specific data-sharing policy gate for real records is
not implemented. Before supporting real records, that gate must cover the request
and objective as well as evidence, account identifiers, and derived aggregates.

Network restrictions are not relaxed to enable model access: LLM HTTP calls run
only in the trusted controller helper, while MicroVMs perform scoped computation
with deny-egress and no LLM credentials. Selecting `--agent llm` never falls back
to deterministic decisions. Model failures remain failed LLM runs, with `agent`
and call-status metadata retained; the validator rejects them instead of counting
rule-based output as model success.

## Walk through the code

1. `microscope.py:main` selects the strategy and creates the shared backend.
2. `TaskPlanner.plan` sends only the user request and a small catalog. The model
   returns a `plan` envelope containing either a ready plan with a positive integer
   target or an unsupported plan with a null target. After validation, the method
   returns the inner plan: target, objective, fields, time window, and tool profile.
3. `validate_plan` rejects unsupported shapes, extra fields, writes, code tools,
   other tables, and unsupported time windows. An `unsupported` plan stops for
   review. The controller checks the proposed target's permission before exporting.
4. `ScopedBroker.snapshot` exports the approved four-column transaction subset
   under the same limits used by the deterministic mode.
5. `worker.summarize` computes outgoing totals and sender/recipient payment groups.
   It makes no investigation decision. Each group contains count, aggregate cents,
   maximum cents, up to 32 earliest evidence IDs, and an explicit sampling flag.
6. `run_workspace` validates the returned summary using the selected verification
   mode before any model sees it. Strict mode repeats the summary; targeted mode
   checks schema, referenced evidence, and independent SQL account totals while
   disclosing unverified aggregate/omission coverage. `DecisionProvider.decide`
   receives the objective, target, approved scope/depths, allowed action names,
   and those observations. The Controller also supplies inspected accounts,
   visible uninvestigated outgoing recipients, remaining rounds/accounts/allocation
   units, and flags explaining that expansion is supported but checked on request.
   These fields are recorded under `stages[].decision_state`; grants are not exposed.
7. `DeterministicProvider` follows the original first high-value outgoing transfer.
   `LLMDecisionProvider` asks the model to choose `request_data`, `finish`, or
   `escalate` using the same context and action protocol. It does not override the
   model with a hardcoded small-payment rule.
8. `PermissionPolicy.expansion_depth` verifies every evidence ID against read-only
   source SQL and the last visible snapshot. The sender must be in scope and the
   recipient must equal the requested, separately authorized account. Amount is
   no longer a permission/evidence eligibility criterion.
9. The controller checks the next snapshot and remaining budget before expanding.
   Finish totals must match independent SQL. Cleanup runs on success or failure.

`base.py` defines the provider protocol and strict JSON decoder. `prompts.py` holds
versioned prompts and schemas. `llm_client.py` owns configuration, bounded HTTP
transport, and usage metadata. Its trusted helper subprocess uses the API key from
stdin, never command-line arguments; neither local nor cloud computation workers
receive that key. `NoRedirect` prevents forwarding credentials to another URL.

The backends retain their old action mode for the earlier programmatic API.
`run_workspace(..., provider=DeterministicProvider())` uses the new shared
observation mode automatically when it constructs its own local backend. If a
caller supplies a backend alongside a provider, use `compute_only=True`. Calling
`run_workspace` without a provider retains the earlier action-backend contract.
All `--dynamic` CLI modes use controller-side providers.

## Policy and strategy

The $1,000 threshold remains only baseline strategy metadata. It is not a rule
for deciding whether authentic, related evidence is eligible for access review.
A set of $200 payments may now support an expansion, but still cannot authorize
an account, fabricate a relationship, change the budget, or expose salary data.
The Phase 2 two-round implementation and its threshold are unchanged.

The catalog supports a single initial account, the four transaction fields, all
available dates, and a fixed transaction-summary tool. It does not support date
filters, arbitrary SQL, generated Python, database writes, model-controlled compute,
multiple initial targets, or general schema discovery. One initial account can
lead to iterative multi-hop investigation, terminal-account inspection, or
objective-specific branches. Other mentioned IDs can be leads or exclusions.
Prompts ask the model to
escalate unsupported/ambiguous requests; validation cannot prove a model correctly
understood every natural-language objective.

## Bounds and reporting

The current prompt version is `phase3-agent-v5-decision-state`. Every `finish`
includes `reason`, `unresolved_leads`, and `findings`. Reasons are short operational
statements, not hidden reasoning or a verified justification. Providers disclose
unvisited outgoing counterparties even when they fall below a strategy threshold
or lack an access grant. The deterministic provider reports that no unvisited
account meets its high-value rule and lists remaining visible counterparties.

The controller rejects unknown/already-scoped lead IDs and records its own
`visible_uninvestigated_leads` plus any `unreported_visible_leads` alongside the
agent's disclosure. It sets `explanation_evaluated: false`; SQL correctness does
not certify investigation completeness. A model returning `[]` cannot erase the
controller's visible-lead list. The preserved live run used v1 and did not return
these fields. The v2 finish disclosure and v3 verification coverage are covered
by offline tests and the [real LLM regression](../benchmarks/results/phase3/REGRESSION_20261215.md):
strict local and targeted Archil runs both disclosed 3000, matched SQL totals,
and verified cleanup. Investigation completeness remains unknown.

Use `--verification targeted` to avoid full Controller summary recomputation;
the default is `strict`. Both modes preserve policy, budget, and final SQL checks.
Targeted mode adds explicit `observation_verification` coverage to the provider
context. See [the verification matrix](../core/README.md#observation-verification-modes)
for what is checked and what remains unproven. This does not replace an external
data-sharing policy gate, and no performance or memory savings have been measured.

Final reports separately expose `numerical_verified`, `disclosure_complete`, and
`investigation_complete`, plus top-level `unreported_visible_leads`. Numerical and
disclosure results are `null` until checked; investigation completeness remains
`null` because the Controller does not certify objective completeness. A separate
synthetic fixture evaluator reports its narrower account-history coverage rubric.
`completed` may coexist
with `disclosure_complete: false`: the run stopped with correct totals but omitted
visible leads. Honest disclosure does not require requesting every account, and
neither an empty lead list nor accurate arithmetic proves a complete investigation.

`controller_disclosure` provides a separately named, snapshot-derived list of
inspected accounts and visible uninvestigated recipients for every finish action,
including a finish whose fabricated leads are subsequently rejected. The original
agent disclosure is never replaced: it remains in the action and, for valid leads,
`finish.unresolved_leads`. The Controller list is not a judgment of relevance or
sufficient investigation. Non-finish stops leave it null; the latest verified
`stages[].decision_state` can still be displayed. A failed worker or failed
observation verification does not receive an inspected-state record.

The v5 decision prompt distinguishes current history access from permission to
request expansion, and disallows claiming a history was inspected just because
an incoming payment was seen. It respects explicit exclusions and limited-depth
tasks instead of requiring every visible lead to be investigated. No authorization,
budget, or finish rejection checks were relaxed. The planner is unchanged from v4.

Planning, computation, and decisions consume the same 120-second default workspace
runtime. A planning call precedes data export and consumes no execution round.
Each decision follows one charged worker execution. The production client allows
at most `max_rounds + 1` calls per run, at most 60 seconds per call (also bounded by
remaining runtime), 2,048 output tokens per call, and 64 KiB of serialized context.
There are no retries. Parent subprocess deadlines bound DNS/TLS/body stalls too.
Remote provider work or charges may continue after a local timeout.

Worker output remains limited to 64 KiB; too many summary edges fail instead of
silently omitting branches. The 32-ID sample per edge is explicit; aggregates
cover all visible payments. SQL policy checks operate on the actual evidence IDs.
`max_payload_bytes` still counts cumulative worker inputs, not model traffic or
cost. `llm_calls` records model, prompt version, context bytes, elapsed time, status,
and returned token usage when available. It does not include keys, full prompts,
raw API error bodies, or hidden model reasoning. HTTP failures record only a numeric
status and an allowlisted provider error code, when available. Task plans and short action
reasons are visible in reports; inspect them before publishing non-synthetic runs.

## Demonstration scenarios and evidence limits

| Fixture / test | What it establishes |
|---|---|
| `baseline` | Existing 1024 → 2088 → 3000 high-value baseline |
| `repeated-small` | Thirty $200 payments can support evidence-based expansion |
| `branches` | A provider can choose a repeated-payment branch before a larger single payment |
| `simple` | Finish is allowed without unnecessary expansion |
| `unauthorized` | A relevant counterparty still needs an explicit grant |
| Round-budget test | No second export after the round limit |
| Fabricated-evidence test | Unknown or unrelated evidence is rejected |

Offline tests use scripted model responses. They establish that the controller
supports different strategies and rejects invalid actions. They do not establish
that a real model notices patterns, outperforms rules, or finds all relevant
accounts. The live validator reports discovered downstream accounts without
assuming an advantage. The subsequent [Phase 3.6 exploratory comparison](../benchmarks/results/phase3/PHASE35_36_20261215.md)
adds an aggregate-payment baseline and seven explicit objectives. Its original six
planning failures remain preserved. The [planner reliability follow-up](../benchmarks/results/phase3/PLANNER_RELIABILITY_20261215.md)
passed a 13-case planner gate and accepted all seven plans in a new evaluation.
Two decision-stage coverage failures remain, including one omitted lead; these
results do not establish general investigation readiness.

The [final decision regression](../benchmarks/results/phase3/DECISION_RELIABILITY_20261215.md)
adds Controller-derived state and explicit independent disclosure. All eight LLM
finishes disclosed visible leads, but only three of seven unrestricted objectives
met the fixture coverage rubric. This includes two new exploratory cases; neither
completed fully. Phase 3 is feature-frozen with the remaining premature stopping
and inaccurate completion explanations recorded, without further prompt tuning.

Historical Phase 3.1/3.2 cloud evidence is tied to commit `95caf18` and does not
validate this new computation/provider path. The separate linked real LLM run
validates normal execution and cleanup on that path. Remote cancellation, actual billing,
and comprehensive isolation remain unverified. Existing retained demo disks are
not touched by the new validator.

API implementation references: [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
and [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

## Resource planning

[Phase 3.5](RESOURCE_PLANNER.md) adds an optional Controller-owned adaptive resource
planner. It uses scoped workload measurements and conservative estimates, with
allowlisted profiles and independent allocation ceilings. LLM output cannot
change those limits. Default sizing remains small; both live adaptive smoke cases
passed, including pre-expansion allocation denial and verified disk cleanup.
Actual CPU/RAM and live resizing remain unmeasured. See the
[protocol](../benchmarks/EVALUATION.md) for reproducible commands and limitations.
