# MicroScope

**Task-aware infrastructure for AI agents and automated workloads, built on Archil.**

Automated workloads often discover new data and computing requirements as they progress. MicroScope creates task-specific workspaces that adapt to these requirements without granting unrestricted access to enterprise systems.

## Core capabilities

- **Task-scoped data provisioning** — provide approved data as needed.
- **Least-privilege isolation** — keep unauthorized data outside the workspace.
- **Adaptive compute** — select computing resources according to workload requirements.
- **Workspace lifecycle management** — retain intermediate results, verify outputs and reclaim temporary resources.

## How it works

```mermaid
flowchart TD
    U[User task] --> D[Decision provider]
    D -->|Request| C[MicroScope Controller]
    C -->|Approved data| S[Archil task disk]
    C -->|Compute profile| V[Archil MicroVM]
    S <--> V
    V --> R[Verify results]
    R -->|Further work| D
    R -->|Finish| F[Cleanup]
    C -->|Reject request| F
```

A decision provider proposes what it needs. MicroScope checks permissions, evidence and resource budgets before approving or rejecting requests.

Archil separates persistent storage from on-demand compute, allowing the same task disk to retain approved data and intermediate results across fresh execution environments.

## Demonstrations

Both workloads use the same MicroScope Controller and have been tested on Archil.

### Software failure investigation

A simulated payment service experiences timeouts. MicroScope progressively provisions logs, source code, configuration and diagnostic inputs.

| Stage | Approved data | Requested compute |
| --- | --- | --- |
| Inspect | Application logs | 1 vCPU / 2 GiB |
| Diagnose | Add source code and configuration | 1 vCPU / 2 GiB |
| Reproduce & test | Add diagnostic inputs | 2 vCPU / 4 GiB |

Intermediate results persist across executions, customer records remain inaccessible, and the workspace is removed after verification.

### Financial transaction investigation

MicroScope progressively provides authorized transaction records as the investigation discovers related accounts. This demonstrates infrastructure reuse across different workloads. The financial demo also supports an optional LLM decision provider.

## Quick start

Run from the repository root using Python on macOS or Linux. Local demos require no API keys.

```bash
# Software investigation
python -m demo.run --workload incident

# Financial investigation
python -m demo.run
```

To run on Archil:

```bash
pip install -r requirements-cloud.txt
```

Set `ARCHIL_API_KEY` and `ARCHIL_REGION` in your local `.env` or environment, then run:

```bash
python -m demo.run --workload incident --cloud
python -m demo.run --cloud
```

Recorded validation includes 165 passing offline tests and successful cloud executions for both workloads. The demos use synthetic data; local mode is a simulation, not a security sandbox. Compute profiles are requested capacities, not measured performance or cost savings.

## Future capabilities

- Bring your own AI agent or conventional algorithm through a standard integration interface.
- Configurable access policies and monetary budget controls.

**One infrastructure. Multiple workloads.**

Built on Archil for the Archil Holiday Hackathon.

[MIT License](LICENSE)
