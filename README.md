# MicroScope

**Task-scoped infrastructure for AI agents and automated workloads.**

MicroScope provisions task-specific data and on-demand compute, enforces access
policies and resource budgets, verifies results, and cleans up workspaces.
Archil provides persistent task disks and disposable MicroVM execution. Decision
strategies propose work; the Controller controls access and execution.

The included financial investigation demo runs with an **aggregate-payment rule
by default, without an LLM API key**. An optional LLM can plan tasks and propose
expansions through the same controls. MicroScope is AI-ready, not AI-dependent.
The second workload investigates a synthetic software failure using file-level
grants, persistent diagnostic artifacts, and bounded concurrent tests. Both
workloads use the same Controller, budgets, resource planner, and backends.

## Run locally — no API keys

Python 3.10+ is sufficient; the default demo uses only the standard library.

```bash
python -m demo.run
```

This creates a temporary synthetic SQLite source, investigates from account 1024,
expands through evidence-backed requests, checks independent SQL totals, and
removes its temporary workspace. The JSON report is saved to `report.json`.
Defaults are aggregate strategy, adaptive resource planning, and strict verification.

**Local mode is a simulation using fixed trusted Python code. It is not a security
sandbox, does not enforce host CPU/RAM limits, and must not run arbitrary generated code.**

```bash
# A compact repeated-payment example
python -m demo.run --scenario repeated-small --out report.json

# Demonstrate an unauthorized request (controlled stop; exit code 1)
python -m demo.run --scenario unauthorized

# Prevent an additional execution after two allocation units
python -m demo.run --max-allocation-units 2

# Inspect actual historical cloud evidence without starting any execution
python -m demo.run --replay
```

Replay preserves the recorded provider, settings, and results. It cannot be combined
with execution options or presented as a new aggregate/cloud run.
The default is `release-validation`: its unchanged `default_aggregate_cloud` sample
is exposed as `selected_sample`, alongside the full `recorded_evidence`.
Earlier replay reports and their original CLI are preserved in Git tag
`release-evidence-archive`; they are no longer options in the current CLI.

## Software failure investigation

```bash
# Local simulation; no API keys (macOS/Linux)
python -m demo.run --workload incident

# Real Archil task disk and fresh MicroVMs; no OpenAI key
python -m demo.run --workload incident --cloud

# A healthy log sample stops after inspection
python -m demo.run --workload incident --incident-case healthy
```

The failing fixture starts with payment timeout logs, authorizes the referenced
source/configuration, and then requests a registered diagnostic. Approved file
counts grow **1 → 3 → 4**. Customer records remain inaccessible. Later executions
must read prior artifacts from the workspace and match their expected hashes.

Two CPU-heavy burst trials justify requested profiles of **1 → 1 → 2 vCPU**.
The test reproduces 10 acquisition timeouts per 12 concurrent requests with a
two-slot pool; an isolated 12-slot counterfactual produces zero timeouts. It never
modifies the original configuration. `--diagnostic-trials 1` uses small throughout;
`--max-vcpu 1` with the default two trials denies the diagnostic before dispatch.
Local profiles are planning only; neither speedup nor billing savings is claimed.

Incident mode is rule-based only. It executes a hash-pinned synthetic service,
not arbitrary uploaded code. See the [incident walkthrough](demo/incident/README.md).

## Optional cloud and AI integration

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-cloud.txt
cp -n .env.example .env
```

Set `ARCHIL_API_KEY` in the ignored `.env` for cloud use. Set `OPENAI_API_KEY` and
an available `OPENAI_MODEL` only for LLM use. Never commit credentials. Cloud
execution needs an Archil plan supporting the requested compute and deny-egress
policy; MicroScope does not remove restrictions to bypass account limitations.

```bash
# Real Archil execution; aggregate decisions, no OpenAI dependency
python -m demo.run --cloud

# Optional AI decisions, with local computation
python -m demo.run --agent llm

# Optional AI decisions with real MicroVM computation
python -m demo.run --agent llm --cloud
```

| Mode | Archil key | Model key | Execution |
|---|---|---|---|
| Historical replay | No | No | None; recorded evidence only |
| Local + aggregate | No | No | Local simulation |
| Local + LLM | No | Yes | Controller LLM calls, local worker |
| Cloud + aggregate | Yes | No | Archil MicroVMs |
| Cloud + LLM | Yes | Yes | Controller LLM calls, Archil MicroVMs |

Financial cloud defaults to **targeted verification**; local defaults to **strict**. Override
with `--verification strict|targeted`. Targeted mode checks cited evidence and
independent totals but cannot guarantee all observations are complete. The report
states the actual verification coverage and requested resource profile.
Incident mode uses its registered diagnostic schema and independent pool-capacity
checks; it does not accept financial verification flags or LLM options.

## How it works

```mermaid
flowchart LR
    A[Application / decision strategy] --> C[Controller: policy and budgets]
    C --> B[Read-only scoped data broker]
    B --> W[Task workspace: local simulation or Archil]
    W --> V[Verification and decision state]
    V --> A
    V --> F[Report and cleanup]
```

The source database and management credentials stay with the trusted Controller.
Only approved rows/files and a registered worker reach the task workspace. Every expansion
is checked independently. Cloud rounds share one task disk, use fresh result keys,
and retain deny-egress restrictions. Cleanup deletes only the run's owned disk.
LLM calls stay on the Controller; a model never grants permissions or changes budgets.

## What has been demonstrated

- Historical source-size experiments reduced a **1,000,002-row source to 409 scoped
  transaction records** for their original two-round workload.
- Matched isolation probes tested network restrictions and bounded data/credential
  exposure. They are prototype evidence, not a production security audit.
- Resource experiments compared 1, 2, and 4 vCPU configurations without establishing
  billing savings or a calibrated sizing model.
- The recorded aggregate cloud demo scoped **100,002 source rows to 21 → 41 → 61
  rows**, completed three MicroVM rounds, matched independent SQL totals, and
  deleted its task disk. OpenAI settings were disabled for this run.

[Benchmarks and evidence](benchmarks/README.md) include failures, provenance,
methodology, limitations, and the release checks. No universal strategy superiority,
actual billing savings, live profile resizing, or production readiness is claimed.
The retained release report records local, replay, optional LLM, and real
aggregate-cloud checks at its original revision. Historical source hashes remain
unchanged. Earlier strategy comparisons and their failures are archived together
with the evaluator; optional LLMs still have known early-stop limitations.
`completed` in a financial report means an accepted numerical finish; it does
**not** certify that the investigation objective was completed.

## Repository guide

| Directory | Responsibility |
|---|---|
| `microscope/` | Orchestration, budgets, policy, verification, resource planning, backends |
| `demo/` | Shared CLI, financial implementation, and incident implementation |
| `demo/financial/` | Financial application, worker, adapter, and decision strategies |
| `demo/incident/` | File broker, synthetic service, rule strategy, diagnostic worker, verification |
| `tests/` | Security, correctness, lifecycle, agent, and entry-point regressions |
| `benchmarks/` | Four evidence groups, immutable reports, reproduction tools |
| `docs/ARCHITECTURE.md` | Technical walkthrough, trust boundaries, and coverage |

```bash
python -m unittest discover -s tests -v
```

The suite has 167 passing tests across ten modules, including 19 incident tests. Eight checks
specific to retired experiment tools are archived with those tools; product
security, budget, correctness, lifecycle, and strategy regressions remain.

`microscope/workload.py` defines trusted adapters and a fixed worker registry.
The common execution loop contains no financial decision logic. Financial policy
and verification remain compatibility APIs, while incident checks live with that
adapter. This supports two registered workloads, not arbitrary third-party plugins.
See the [demo guide](demo/README.md) and [architecture](docs/ARCHITECTURE.md).
Financial Python imports now use `demo.financial.*`; all existing CLI commands
remain unchanged. Shared JSON parsing lives in `microscope/protocol.py`, and
incident does not import financial strategies.
The old `microscope.py --dynamic` entry point is replaced by `python -m demo.run`.
Historical two-round code remains only in `benchmarks/legacy.py` for reproduction.
Development validators, evaluation code, their tests, and older reports are
preserved in Git tag `release-evidence-archive`. The earlier Phase 3 checkpoint
remains available as `v0.3.0`.

Dashboard and submission UI are deferred. The financial investigation prompt
remains unchanged; incident mode does not use an LLM.
