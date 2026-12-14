# MicroScope

**Just-in-time, least-privilege workspaces for AI agents.**

Give agents the data and compute they need for a task, without giving them access to the entire source infrastructure.

Archil Holiday Hackathon • Prototype v0.2 • Python 3.10+

## Verified cloud results

The deterministic infrastructure baseline was tested on real Archil Cloud with SDK 0.27.0.

| Metric | Recorded result |
|---|---|
| Successful cloud experiment executions | 37/37 |
| Experiment disks reclaimed | 15/15 |
| Largest source database | 1,000,002 transactions |
| Final scoped dataset at that source size | 409 transactions |
| Transaction record scope reduction | 99.959% |
| Median investigation time at that source size | 5.737 seconds (three runs) |
| Independent result verification | All benchmark runs matched |
| Tested HTTPS egress restrictions | Passed matched controls |

These historical results support the feasibility of scoped data provisioning, disposable compute, bounded isolation, and persistent workspaces. They do not establish production-grade security, comparative speed advantages, or cost savings. [Raw evidence and limitations](benchmarks/results/SUMMARY.md) are preserved unchanged. The pre-reorganization source is available at Git tag `phase2-baseline`; see [the relocation record](benchmarks/RELOCATION.md).

## 1. Problem and vision

Enterprise agents often need to analyse a small subset of a large database, run Python or other tools, and retain progress across execution sessions. Direct database access can be controlled with existing permissions, but granting broad access or copying a whole database unnecessarily increases exposure. MicroScope proposes a task-scoped workspace broker: plan a task, validate its data permissions, materialise only approved records, provision disposable compute, and expand the workspace only when new evidence justifies it.

The infrastructure product is domain-independent; synthetic banking investigations are the first demonstration. This is not a production AML or fraud detection system. A large transfer is a demo heuristic, not evidence of criminal activity.

## 2. Current status versus planned scope

| Capability | Status |
|---|---|
| Synthetic relational source database | Implemented: SQLite |
| Request planner | Deterministic parser plus structured LLM planner; real-model local and cloud validation passed |
| Policy-controlled row and column selection | Implemented: demo-specific grants, parameterised SQL |
| Adaptive expansion | Phase 2: one follow-up; Phase 3.1/3.2: budget-controlled multi-hop mode, locally and cloud verified |
| Local worker and baseline check | Implemented and tested; not a security sandbox |
| Archil disk + fresh serverless microVM per stage | Live two-round demo verified with Archil SDK 0.27.0; results match local SQL baselines |
| LLM decisions | Controller-side provider with strict actions and approved summaries; verified with gpt-5.4-mini on a synthetic fixture |
| General data discovery | Planned; catalog remains limited to transactions |
| Dynamic compute sizing | Conservative planner implemented; two live adaptive smoke cases passed; live resizing and actual CPU/RAM unmeasured |
| Comparative evaluation | Final 27-sample regression recorded; all nine LLM plans accepted, but premature stopping remains; Phase 3 feature-frozen |
| Automatic retries | Not implemented |
| Network/data isolation probes | Matched HTTPS controls and bounded data, credential, and workspace-path checks passed; not a production security audit |
| Persistent sandbox replacement, MCP server, dashboard | Planned |
| PostgreSQL adapter | Planned; SQLite chosen for a zero-dependency first version |

[Phase 3.5 / 3.6 evidence](benchmarks/results/phase3/PHASE35_36_20261215.md)
preserves both live resource smoke cases and the original six LLM planning failures.
The [Phase 3.6.1 repair](benchmarks/results/phase3/PLANNER_RELIABILITY_20261215.md)
passed 129 offline tests and a 13-case planner gate. In the new comparison all
seven LLM plans were accepted. The LLM avoided unnecessary branches, but stopped
early on two objectives and omitted one visible lead. The aggregate rule achieved
stronger coverage on those cases while inspecting unnecessary account histories.
The [final Phase 3.6.2 iteration](benchmarks/results/phase3/DECISION_RELIABILITY_20261215.md)
passed 138 offline tests and added explicit decision state plus independent
Controller disclosure. All eight LLM finishes disclosed known leads correctly,
but only three of seven unrestricted objectives (including two new cases) met
the coverage rubric. Phase 3 is now feature-frozen with these limitations recorded.
[Reproduction and evaluation definitions](benchmarks/EVALUATION.md) distinguish
numerical correctness, disclosure, objective coverage, and safe enforcement.

## 3. Architecture

```mermaid
flowchart TD
    U[User request] --> P[Task planner]
    P --> V[Deterministic policy engine]
    V --> B[Read-only data broker]
    M[(Mother database)] --> B
    B --> D[(Dedicated task disk)]
    D --> W[Fresh Archil microVM: task worker]
    W --> R[Result and evidence]
    R --> Q{Additional data needed?}
    Q -->|Yes: scoped request| V
    Q -->|No| F[Verify result, report, release compute]
```

The controller is trusted and owns the database connection and Archil key. The worker receives only the exported task dataset and worker code. Never mount the source database or pass its credentials or the Archil management key into an untrusted task VM. A disk branch of the full source is not a privacy-preserving subset; create a genuinely separate disk. The controller, not the model, enforces authorisation.

## 4. Quick start — local, no keys required

```bash
python -m unittest discover -s tests -v
python microscope.py --rows 100000 --out report.json
```

The CLI creates a temporary seeded database, opens it read-only for the investigation, materialises a JSON subset, executes the worker twice, compares results with independent SQL aggregates and checks the source-file digest. Temporary local files are removed after execution. `examples/example-report.json` is a real local run included with the repository; timings vary by host. No production records or external services are used locally.

### Phase 3.1 / 3.2 — Budget-controlled dynamic execution

```bash
python3 microscope.py --dynamic --rows 100000 --out report.json
python3 microscope.py --dynamic --max-rounds 1 --out report.json
```

The new opt-in mode follows multiple approved hops, validates structured worker actions against source evidence, and enforces round, account, record, cumulative input-byte, runtime, and depth budgets **before export**. Default trusted grants are `1024,2088,3000`; they can be set by the operator using `--allowed-accounts`. A transfer alone never grants access. The deterministic worker can finish in one round or continue across several; denials and escalation stop the run with a report and nonzero exit code.

The 100,000-row local and cloud demonstrations finish in three rounds with 21, 41, and 61 visible records, matching independent SQL totals. See [the local example](examples/dynamic-report.json), [the three live cloud scenarios](benchmarks/results/phase3/README.md), and [the protocol, budget semantics, and timeout limitations](core/README.md). Cloud validation also confirms round-budget and account-permission stops before the next export, with cleanup verified for all three new task disks. Each cloud result uses a unique execution path and a matching ID to reject stale output. Remote cancellation after a timeout and actual billing remain unverified. LLM planning and adaptive resource allocation are not part of 3.1/3.2.

Commands without `--dynamic` retain the Phase 2 behavior. Existing historical JSON and Git tags remain unchanged.

Cloud commands share the same configuration loader: explicit environment variables take priority over the project-root `.env`. Copy `.env.example` to `.env` and insert your key locally, or use the terminal prompts below. The local demo does not load cloud credentials. No command executes shell code from `.env`.

### Phase 3.3 / 3.4 — LLM planning and decisions

Set `OPENAI_API_KEY` and `OPENAI_MODEL` in the ignored `.env`; optionally set an
OpenAI-compatible `OPENAI_BASE_URL`. Then run:

```bash
python3 microscope.py --dynamic --agent llm --scenario repeated-small \
  --request "Investigate account 1024 for repeated small payments and downstream movement" \
  --out report.json
```

Add `--cloud` to perform the same computations on Archil. The LLM runs on the
controller and sees approved summaries; the MicroVM keeps deny-egress and receives
no LLM credentials. Both strategies use the same policy and budgets. The $1,000
heuristic remains in the deterministic strategy, while policy checks actual
relationships and permissions independently of amount. API calls consume credits.

[Setup, code walkthrough, fixtures, and limitations](agents/README.md) describe the
implementation. Offline tests cover planning, repeated small payments, branch
selection, denials, timeout, and malformed responses. [Real-model local and cloud validation](benchmarks/results/phase3/AGENT_VALIDATION.md)
passed with `gpt-5.4-mini`: both runs expanded to account 2088 on repeated $200
payments, then finished without requesting account 3000 history. This demonstrates
different decisions, not investigation completeness or general model superiority.
The previous cloud reports remain historical evidence for commit `95caf18`.

Dynamic `finish` actions now disclose an operational `reason` and
`unresolved_leads`. The controller separately reports visible uninvestigated
counterparties and any omissions; it does not certify the agent's explanation.
The [updated real LLM regression](benchmarks/results/phase3/REGRESSION_20261215.md)
verified finish disclosure in strict-local and targeted-Archil runs. The earlier
v1 model report remains unchanged.
Final reports distinguish `numerical_verified`, `disclosure_complete`, and
`investigation_complete` (currently `null`). A completed run can have disclosure
omissions; these are explicit in `unreported_visible_leads` and do not trigger
automatic additional data access.

### Computation verification

```bash
python3 microscope.py --dynamic --verification strict --out report.json
python3 microscope.py --dynamic --verification targeted --out report.json
```

`strict` remains the default and repeats the worker summary for consistency.
`targeted` skips that recomputation, checks reported evidence against the approved
snapshot, and verifies account totals using independent SQL. Both retain action
permissions, evidence checks, budgets, and final SQL verification. Reports record
the mode and per-round coverage/timing; targeted mode explicitly leaves sampled
edge aggregates and omitted edges incompletely verified. Controller CPU/RAM costs
remain, and savings have not been measured. [Verification details](core/README.md#observation-verification-modes).
Both modes passed offline regression; a real LLM targeted-Archil run also passed
SQL, disclosure, and owned-disk cleanup checks. No performance comparison was run.

### Phase 3.5 — Adaptive resource planner

```bash
python3 microscope.py --dynamic --resource-policy adaptive --verification targeted --out report.json
```

The Controller selects the smallest permitted profile using approved payload size
and a conservative memory estimate. Normal demo inputs remain at 1 vCPU / 2 GiB.
CPU/RAM ceilings and a cumulative allocation reservation limit are checked before
expansion/export. Fixed sizing remains the default. Local execution records plans
without claiming host CPU/RAM enforcement. [Planner design and evidence](agents/RESOURCE_PLANNER.md).
The 111-test suite and local CLI runs passed; live adaptive provisioning and
performance/cost comparisons are pending.

### Phase 2 functional smoke test — opt in

Keep the existing two-round investigation and 100,000-cent threshold unchanged while validating infrastructure. Start with the independent `benchmarks/test_archil.py` before running the complete cloud demo.

```zsh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-cloud.txt
export ARCHIL_REGION=aws-us-east-1
read -rs 'ARCHIL_API_KEY?Archil API key: '
export ARCHIL_API_KEY
python -m benchmarks.test_archil
unset ARCHIL_API_KEY
```

The script prints the installed SDK version, creates one dedicated disk, verifies exact upload/download content, and runs three Python executions: read the uploaded file, write state, and read that state in a subsequent execution. It reports observed wall-clock timings and checks VM-written state through the SDK too. Failures produce a nonzero exit status. Missing credentials stop the script before creating resources.

This is a **functional test**, using default compute sizing and default network access. It does not verify your plan's security features, network isolation, sizing, or cleanup. Calls may incur charges. The disk ID is printed immediately after creation and again on exit; the disk is retained even on failure. Inspect and delete only that test disk in the Archil Console. Do not publish disk IDs or credentials. SDK installation and local checks alone do not establish cloud success.

### Complete MicroScope cloud demo — opt in

```bash
python -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-cloud.txt
export ARCHIL_REGION=aws-us-east-1
read -r -s -p 'Archil API key: ' ARCHIL_API_KEY; echo
export ARCHIL_API_KEY
python microscope.py --cloud --rows 100000 --out cloud-report.json
unset ARCHIL_API_KEY
```

Use a compute-enabled account with an appropriate plan and sufficient credits. This command may incur charges. The adapter uses `create_disk`, `put_object`, `disk.exec` with Python 3.13 image, a requested 1 vCPU/2 GiB configuration and deny-by-default egress, then `get_object`. Each exec runs a fresh microVM; the dedicated disk persists between stages. Network policy requires a supported paid plan. Do not silently fall back to unrestricted egress if it fails. Serverless calls at smaller-than-default sizes are still billed as at least one call. First-run image preparation can add latency. The cloud disk is intentionally retained for inspection; its ID is printed on creation (including before any subsequent failure). Delete **only that demo disk** in the Archil console after collecting evidence. Automatic cleanup and persistent sandbox mode are follow-up work. Never commit credentials or publish sensitive disk IDs.

The full cloud demo has been verified with SDK 0.27.0 in `aws-us-east-1`: 100,002 source transactions, 21 then 41 exported records, matching independent SQL totals, and an unchanged source. Redacted evidence is in [benchmarks/results/cloud-demo.json](benchmarks/results/cloud-demo.json). Official references: [Python SDK](https://docs.archil.com/sdks/python), [serverless execution](https://docs.archil.com/compute/serverless-execution), [persistent sandboxes](https://docs.archil.com/compute/sandboxes/introduction), [pricing](https://archil.com/pricing).

### Phase 2 isolation tests and exploratory benchmarks

See [benchmarks/README.md](benchmarks/README.md) for reproducible commands, measurements, evidence, and limitations. These independent scripts preserve the original two-round investigation and threshold. They automatically clean up only the disks they create and verify deletion; the original smoke test and cloud demo still retain their disks.

The [2026-12-14 results](benchmarks/results/SUMMARY.md) cover 37 successful executions and verified deletion of all 15 newly created test disks. Three repetitions per group verify the experiment workflow; they do not establish stable tail latency or billing savings.

## 5. Demo story

1. Investigate customer 1024 in a source database containing 100,002 transactions and a separate salary table.
2. The planner proposes a small environment. The broker grants account 1024 and projects only transaction ID, sender, recipient and amount (integer cents).
3. Worker identifies a high-value outgoing transfer to account 2088 and asks for its records.
4. Policy permits 2088 because the demo principal has an explicit grant and the broker independently confirms the transfer. Requests for salary data and unrelated account 9999 are denied.
5. A second execution consumes the expanded subset, calculates the target and downstream totals, and returns evidence.
6. Compare against independent source SQL, confirm the source digest is unchanged, release compute, and inspect or delete the task disk.

The local test simulates the handoff; it does not prove OS/network security. A transfer record includes a counterparty ID under this demo policy; this is not a claim that all counterparty fields are authorised. The seeded source is static during the run, and the broker maintains a consistent read transaction.

## 6. Development plan

### Phase 1 — Local prototype (investigation logic frozen)

- [x] Synthetic source and deterministic baseline
- [x] Scoped extraction and policy denial tests
- [x] Evidence-based expansion and local report
- [x] Local regression checks and repeatable synthetic data

### Phase 2 — Archil integration

- [x] Validate actual Archil SDK and execute the full two-round cloud demo
- [x] Verify storage and persistence across separate executions
- [x] Run matched network controls and bounded data/credential/workspace probes
- [x] Verify cleanup for disks created by the independent cloud experiments
- [x] Save cloud evidence with infrastructure identifiers redacted
- [x] Complete exploratory source-size and resource-profile measurements (three repetitions per group)
- [ ] Retrieve actual billed usage and reconcile original retained demo disks

### Phase 3 — Agentic orchestration

- [x] 3.1: immutable workspace budget, explicit permissions, and independent evidence checks
- [x] 3.2: bounded dynamic loop, structured actions, multi-hop deterministic discovery, local timeout enforcement
- [x] Live-validate dynamic Archil completion, round/permission enforcement, and owned-disk cleanup (six executions)
- [ ] Live-validate remote cancellation and deadline behavior under faults; retrieve actual billed usage
- [x] 3.3: optional structured LLM task planner for one target and the supported transaction catalog
- [x] 3.4: interchangeable deterministic/LLM controller-side decision providers; strategy separated from permission policy
- [x] Validate real-model local and Archil executions with gpt-5.4-mini; record actual scope and cleanup
- [x] 3.5: conservative adaptive resource planner, allowlisted profiles, ceilings, and live small-profile integration
- [x] 3.6: exploratory comparative evaluation, including preserved negative outcomes
- [x] 3.6.1: planner schema/prompt repair and supported/unsupported validation
- [x] 3.6.2: final decision-state/disclosure regression and two new exploratory cases; feature freeze
- [ ] Evaluate investigation completeness and comparative model quality across broader scenarios
- [ ] Add a schema catalog with foreign-key relationships, field classifications and allowed operations
- [ ] Replace demo-specific grant with an authenticated principal and explicit task policy
- [x] Allow bounded additional-data requests, with broker-side evidence checks and cumulative data budget
- [ ] Add at least one other workload (reconciliation or loan analysis) to demonstrate differing scopes
- [ ] Add a simple dashboard with actual data footprint, plan, policy decisions, execution timings and result comparison

### Later infrastructure work

- [ ] Add dedicated sandbox backend for long-running work; persist explicit progress before replacing compute
- [ ] Calibrate adaptive sizing against measured memory/latency and evaluate cost tradeoffs
- [ ] Add timeouts, idempotency, cleanup on failure, resource inventory, retention TTL
- [ ] Expose MCP tools: create_workspace, request_data, request_compute, execute (bounded), inspect_workspace, close_workspace
- [ ] Add read-only input mount and separate output disk, independent evaluator and signed/hashed export manifest

### Later / non-goals for hackathon

Automatic decomposition of arbitrary running VMs, general microservice discovery, production database write-back, arbitrary generated SQL or shell execution, regulated-data compliance certification and live VM forking are out of scope. Avoid adding these just to demonstrate more Archil features.

## 7. Security and correctness requirements

| Risk | Required mitigation / verification |
|---|---|
| LLM proposes excessive access | Validate a strict schema, authorised entity scope, fields, time window and budget outside the LLM |
| SQL injection | Parameterised values and allowlisted query templates; no raw model-generated SQL |
| Incomplete relational subset | Preserve required keys and dependencies; compare against authorised reference results |
| Source mutations | Read-only broker account and independent audit logs; never expose source credentials to task code |
| Data exfiltration | Deny egress by default, verify network policy, restrict returned artifacts and do not send sensitive data to external models |
| Scope expansion abuse | Evidence validation, explicit entitlements, maximum hops/rows, user approval when required |
| Worker fabricates result | Independent trusted evaluator; don't trust worker self-reported security metrics |
| Cross-task leakage | Unique disk per task, tenant-scoped permissions, cleanup and retention policy |
| Inconsistent snapshots | Consistent read transaction or versioned source export |
| Resource leakage | Track IDs on creation, enforce deadlines, delete compute and expire disks |

A local subprocess is **not** a sandbox. The present implementation only executes fixed trusted worker code; it must not be used to run arbitrary AI-generated code on the host. Cloud security is not proven by a denied request alone. Test negative access from within the VM, inspect mounts and environment, and confirm egress blocking using controlled synthetic endpoints. Do not claim production-ready security from this prototype.

## 8. Benchmark protocol

Use the same seeded dataset, task, worker and region for each comparison. Compare against (A) full authorised demo database exported to a worker, (B) relevant-table export, (C) scoped row/column export, and (D) direct authorised SQL for operations that SQL can solve. Full copying is an illustrative baseline, not the only realistic alternative. Also compare a conventional containerised scoped workspace if time permits.

Measure separately: planning, extraction, bytes uploaded, disk creation, VM startup/queue time (when exposed), compute runtime, download and total elapsed time. Run 10 repetitions if possible, preferably 30+, distinguish cold/warm image runs, report median, sample size, p95 (unstable for small samples), errors and costs. Measure actual billed units, storage, LLM and transfer separately; do not infer cost advantage from smaller allocated RAM alone. Measure task correctness across multiple cases and deny/allow outcomes. Row reduction is not physical storage savings or proof of zero leakage.

Acceptance targets: matching independent results; no unauthorised records in exported datasets; no production writes; approved evidence expansion only; all created compute accounted for; reproducible cloud run. See the saved Phase 2 evidence for completed checks and their limits. Record raw measurements and version details. Publish failed cases too.

## 9. Competitive differentiation

| Project | Focus | MicroScope difference |
|---|---|---|
| Interleave | Concurrency debugging via VM forks | Data-scoped task environments |
| CtrlZ | Safe database changes and undo | Avoid granting the full database in the first place |
| VeriFork | Verified code optimisation and anti-cheat | Adaptive task data access with independent policy |
| AgentHub OS | Fixed two-stage agent pipeline and shared storage | Separate per-task disk, dynamically approved scope |
| Research Notebook | Persistent research memory | Task-specific data access rather than shared global memory |

These comparisons are based on public repository READMEs, not independent competitor audits. Existing database permissions, data subsetting tools, cloud sandboxes and test-data management products also address parts of this problem. The proposed distinction is combining task understanding, constrained adaptive data access, disposable compute and independent evidence. No claim of industry-first novelty or measured superiority.

## 10. Submission plan

- Verify current [hackathon rules and deadline](https://archil.com/holiday-hackathon).
- Publish new project repository and dependency/setup instructions.
- Record a short demo: large source → small disk → real Archil execution → approved expansion → denied access → independent result verification → cleanup.
- Include a zero-key local reproduction and clearly labelled actual cloud report.
- Publish required demo and submission post according to the official rules. Do not invent benchmarks or claim unimplemented features.

## 11. Repository structure

```text
microscope.py                 Controller, broker, and cloud adapter
worker.py                     Bounded investigation worker
configuration.py              Shared environment/.env loading
core/
    budget.py                 Immutable limits and controller-owned usage
    policy.py                 Action schemas, grants, and evidence validation
    broker.py                 Budget-checked read-only snapshots
    orchestrator.py           Bounded dynamic execution and verification
    verification.py           Strict consistency or targeted evidence verification
    README.md                 Dynamic protocol and budget definitions
infrastructure/
    local_backend.py          Timeout-enforced trusted subprocess worker
    archil_backend.py         Bounded SDK helper and owned-disk cleanup
agents/
    base.py                   Decision provider protocol and bounded JSON
    deterministic.py          Original high-value strategy on computed summaries
    aggregate.py              Aggregate-payment comparison baseline
    llm_client.py             Bounded controller-only compatible API transport
    task_planner.py           Structured initial plan and catalog validation
    decision_agent.py         LLM proposals through the shared action protocol
    prompts.py                Versioned prompts and JSON schemas
    resource_planner.py        Conservative profile selection and allocation limits
    README.md                 Setup, walkthrough, and evidence limitations
benchmarks/
    __init__.py               Import-safe experiment package
    test_archil.py            Opt-in functional cloud smoke test
    test_isolation.py         Matched controls and isolation probes
    isolation_probe.py        Remote bounded isolation checks
    benchmark.py              Repeated source-size experiments
    benchmark_resources.py    Fixed workload across resource profiles
    benchmark_probe.py        Remote timing and resource measurements
    validate_agent.py         Opt-in real LLM local/cloud validation
    validate_resources.py     Adaptive cloud smoke and allocation-denial checks
    validate_planner.py       Supported/unsupported real-model planner gate
    evaluate_strategies.py    Local comparison with optional real LLM calls
    evaluation_cases.py       Synthetic objectives and evaluator-only coverage labels
    cloud_test_support.py     Evidence and owned-disk cleanup
    README.md                 Reproduction commands and limitations
    RELOCATION.md             Historical source mapping and release checks
    results/                  Historical redacted evidence
examples/
    example-report.json       Actual local execution evidence
    dynamic-report.json       Actual three-round local execution evidence
    scenarios.py              Small synthetic strategy-comparison fixtures
tests/
    test_core.py              Offline investigation regression tests
    test_cloud_tools.py       Offline cleanup and redaction tests
    test_configuration.py     Offline configuration and source-hash tests
    test_budget.py            Budget validation and exact boundaries
    test_dynamic.py           Multi-hop and malicious-action scenarios
    test_backends.py          Process timeouts and offline Archil contracts
    test_task_planner.py       Planner, API errors, and credential configuration
    test_decision_agent.py     Mock LLM decisions and independent enforcement
    test_verification.py       Verification coverage, attack cases, and mode separation
    test_resource_planner.py   Resource selection, ceilings, and pre-export enforcement
    test_evaluation.py         Coverage oracle, export audit, and comparison checks
    test_decision_state.py     Inspected scope, remaining allowances, and independent disclosure
.env.example                  Credential-free settings template
.gitignore                    Sensitive/generated file exclusions
requirements-cloud.txt        Pinned optional SDK
README.md                     Project scope, verified results, and roadmap
LICENSE                       MIT license
```
