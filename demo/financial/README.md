# Financial investigation demo

This guide describes the default financial workload. The independent
[software incident workload](../incident/README.md) is selected with `--workload incident`.

This application demonstrates MicroScope infrastructure using synthetic transactions.
It is not a production financial crime or fraud-detection system. A threshold is
an example decision rule, not evidence of criminal activity.

## Entry point and defaults

```bash
python -m demo.run
python -m demo.run --scenario repeated-small
python -m demo.run --cloud
python -m demo.run --agent llm
python -m demo.run --agent llm --cloud
python -m demo.run --replay
python -m demo.run --replay release-validation
```

Both replay commands select the recorded `default_aggregate_cloud` sample from
`release-validation.json`. The output contains the exact `selected_sample`, the
complete `recorded_evidence`, its original revision and checksum, and `executed: false`.
No credentials or compute are used. The recorded aggregate strategy, targeted
verification, resource settings, and cleanup evidence are preserved. Earlier
`dynamic-cloud`, `agent-cloud`, and `adaptive-cloud` choices and their reports are
available only in Git tag `release-evidence-archive`; the current CLI rejects
those names rather than relabeling old evidence.

Execution and strategy are independent. Default execution is local simulation;
default strategy is `aggregate`. Resource planning is adaptive. Verification is
strict locally and targeted in cloud. Cleanup is always attempted. The default
source contains 100,002 synthetic rows; the rule-based request parser accepts
`investigate account 1024` or `investigate customer 1024`.

| Strategy | Behavior | Model key |
|---|---|---|
| `aggregate` | Follow a sender-recipient pair totaling at least $1,000 | None |
| `deterministic` | Historical single-payment threshold of $1,000 | None |
| `llm` | Structured natural-language planning and objective-aware proposals | Required |

Both rules are objective-agnostic; selecting aggregate is a reproducible demo
default, not a claim that it minimizes access optimally. LLMs have known early-stop
and misleading-completion limitations. No LLM failure silently becomes a rule-based run.

`--request` selects the starting account for rules, or the full objective for LLMs.
`--allowed-accounts` supplies trusted demo grants; an observed transfer does not
itself authorize the recipient's history. Defaults grant 1024, 2088, and 3000.

## Small examples

```bash
# Thirty $200 payments accumulate to $6,000, followed by a downstream payment
python -m demo.run --scenario repeated-small

# An observed 9999 recipient is not authorized; expect policy_denied and exit 1
python -m demo.run --scenario unauthorized

# Expect allocation_unit_limit_reached before the third baseline execution
python -m demo.run --max-allocation-units 2

# Historical benchmark strategy, explicitly selected
python -m demo.run --agent deterministic --scenario repeated-small
```

Other fixtures are `simple` and `branches`. `--rows` applies only to the baseline
source. Budget options include `--max-rounds`, `--max-accounts`, `--max-records`,
`--max-payload-bytes`, `--max-depth`, and `--max-runtime-seconds`. Resource caps are
`--max-vcpu`, `--max-memory-mib`, and `--max-allocation-units`. Use `--help` for details.
Exit 0 means numerical completion or successful historical replay; controlled
stops and failed investigations return 1, invalid CLI/configuration returns 2.

## Read the report

- `agent` identifies the actual strategy; `execution_environment` distinguishes
  local simulation from cloud. Replay has `executed: false` and the original
  report under `recorded_evidence`; it cannot apply new execution settings.
- `stages` record actual scope, exported rows/bytes, verification, resource plans,
  Controller decision state, and proposed actions.
- `policy_events` separate proposed expansions from approved/denied decisions.
- `numerical_verified`, `disclosure_complete`, and `investigation_complete` are
  different concepts. The last remains null in Controller reports.
- `finish.unresolved_leads` preserves the model/rule's disclosure.
  `controller_disclosure` independently shows visible uninspected recipients.
  Missing leads remain visible even when the agent omits them; fabricated leads
  are rejected. A finish explanation is recorded, not certified as correct.
- `source_unchanged` and `cleanup` describe source integrity and workspace lifecycle.

Do not treat `status: completed` as certified investigation completeness. The
archived [fixture evaluator](../../benchmarks/README.md#archived-development-experiments) applies
an explicitly defined account-history coverage rubric.

## Walk through the code

1. Shared `demo/run.py` dispatches to `financial/run.py`, which selects the backend and strategy; only explicit `--agent llm` loads
   model settings and transport. Only `--cloud` loads Archil configuration.
2. `scenarios.py` builds a temporary source. `broker.py` exports approved rows
   from a read-only snapshot, never salaries or source credentials.
3. `worker.py` computes financial summaries. It is self-contained for upload.
4. `strategies/aggregate.py` and `deterministic.py` propose rule-based actions.
5. Optional `task_planner.py`, `prompts.py`, `strategies/llm.py`, and
   `strategies/llm_client.py` provide structured model proposals on the Controller.
6. `workload.py` owns financial decision state, evidence checks, and
   final SQL verification. `microscope.orchestrator.run_workload` enforces common
   dispatch/expansion budgets and cleanup for financial and incident adapters.

The model prompt is frozen at `phase3-agent-v5-decision-state`. Model settings are
listed in the root `.env.example`; the transport uses the standard library.
All included sources are synthetic. A provider-specific external data-sharing
policy for real records is not implemented; source access permission alone does
not authorize sending real records or derived evidence to an external model.
