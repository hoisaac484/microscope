# MicroScope

**Task-scoped infrastructure for AI agents and automated workloads.**

MicroScope provisions task-specific data and on-demand compute, enforces access
policies and resource budgets, verifies results, and cleans up workspaces.
Archil provides persistent task disks and disposable MicroVM execution. Decision
strategies propose work; the Controller controls access and execution.

The included financial investigation demo runs with an **aggregate-payment rule
by default, without an LLM API key**. An optional LLM can plan tasks and propose
expansions through the same controls. MicroScope is AI-ready, not AI-dependent.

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
Earlier `dynamic-cloud`, `agent-cloud`, and `adaptive-cloud` reports remain selectable.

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

Cloud defaults to **targeted verification**; local defaults to **strict**. Override
with `--verification strict|targeted`. Targeted mode checks cited evidence and
independent totals but cannot guarantee all observations are complete. The report
states the actual verification coverage and requested resource profile.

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
Only approved rows and the fixed worker reach the task workspace. Every expansion
is checked independently. Cloud rounds share one task disk, use fresh result keys,
and retain deny-egress restrictions. Cleanup deletes only the run's owned disk.
LLM calls stay on the Controller; a model never grants permissions or changes budgets.

## What has been demonstrated

- Historical source-size experiments reduced a **1,000,002-row source to 409 scoped
  transaction records** for their original two-round workload.
- Matched isolation probes tested network restrictions and bounded data/credential
  exposure. They are prototype evidence, not a production security audit.
- Live dynamic and adaptive cloud runs verified execution, persistence, fresh
  results, budget denial, SQL agreement, and owned-disk cleanup.
- Three decision strategies were compared across nine synthetic cases. Aggregate
  achieved stronger coverage than the single-payment rule on these fixtures, but
  both over-expanded on some objectives. LLM decisions minimized extra access but
  still stopped early and sometimes claimed completion inaccurately.

[Benchmarks and evidence](benchmarks/README.md) include failures, provenance,
methodology, limitations, and the release checks. No universal strategy superiority,
actual billing savings, live profile resizing, or production readiness is claimed.
The new layout passed 151 offline tests plus local, replay, optional LLM, and real
aggregate-cloud release checks; the cloud run's task disk was deleted and verified.
`completed` in an execution report means an accepted numerical finish; it does
**not** certify that the investigation objective was completed.

## Repository guide

| Directory | Responsibility |
|---|---|
| `microscope/` | Orchestration, budgets, policy, verification, resource planning, backends |
| `demo/` | Financial source/broker/worker, CLI, three strategies, optional model integration |
| `tests/` | Security, correctness, lifecycle, agent, and entry-point regressions |
| `benchmarks/` | Five experiment groups, selected immutable evidence, reproduction tools |
| `docs/ARCHITECTURE.md` | Technical walkthrough, trust boundaries, and coverage |

```bash
python -m unittest discover -s tests -v
```

The current Controller/policy/verification still contain transaction-specific
protocol details; this is a prototype separation, not a finished generic workload
adapter. See the [demo guide](demo/README.md) and [architecture](docs/ARCHITECTURE.md).
The old `microscope.py --dynamic` entry point is replaced by `python -m demo.run`.
Historical two-round code remains only in `benchmarks/legacy.py` for reproduction.
Development reports and earlier failures are preserved under Git tag `v0.3.0`.

Dashboard and submission UI are deferred. This release cleanup changes packaging
and defaults; it does not resume investigation-prompt tuning.
