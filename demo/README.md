# Demo applications

MicroScope runs two applications through one shared CLI and Controller:

| Workload | Entry point | Guide |
|---|---|---|
| Financial investigation | `python -m demo.run` | [Financial guide](financial/README.md) |
| Software failure investigation | `python -m demo.run --workload incident` | [Incident guide](incident/README.md) |

Add `--cloud` to use Archil. Financial decisions default to aggregate rules and
optionally support `--agent llm`. Incident decisions use registered diagnostic
rules only. Local execution requires no API keys and is a simulation, not a sandbox.

Both workloads print live stage progress: approved scope, requested compute,
execution, verification, expansion, and cleanup. Incident progress also shows
persistent-artifact checks and timeout counts. Add `--quiet` to keep only the final
summary. Raw worker logs, payloads, credentials, and disk identifiers are not streamed.

`demo/run.py` owns shared argument parsing, application dispatch, and truthful
historical replay. Each application owns its source/broker, worker, verification
contract, and decisions. Financial modules and strategies live entirely under
`demo/financial/`; incident modules live under `demo/incident/`. Shared bounded
JSON parsing lives in `microscope/protocol.py`, not either application's strategy.

The layers are:

1. **Infrastructure:** shared budgets, resource reservations, execution, and cleanup.
2. **Workload:** approved data, worker, domain verification, and expansion proposals.
3. **Strategy:** propose the next request or stop; never grant permissions.

`python -m demo.run --replay` still reads the immutable recorded financial release
sample. Historical evidence and source hashes retain their original paths. Fresh
validation reports record the current layout; they do not rewrite old evidence.

Programmatic financial imports now use `demo.financial.*`. Old `demo.broker`,
`demo.worker`, and `demo.strategies.*` paths have been removed. CLI commands are
unchanged. The fixed worker registry and benchmark upload paths use the new files.
