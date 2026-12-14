"""MicroScope controller: give a worker only the data approved for its task.

Suggested reading order:
    main() -> seed() -> demo() -> Broker -> local_run() -> worker.analyze()

The controller owns the source database. The worker receives a JSON subset.
Local execution uses trusted code in a subprocess; it is not a security sandbox.
"""

import argparse
import hashlib
import json
import random
import re
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from configuration import load_archil_environment

ROOT = Path(__file__).resolve().parent


def seed(path, n=100000):
    """Create a demo database with n random transactions and two known transfers."""
    # A fixed seed produces the same synthetic data on every run.
    random_generator = random.Random(42)

    with closing(sqlite3.connect(path)) as database, database:
        database.executescript("""
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY,
                sender INTEGER,
                recipient INTEGER,
                amount_cents INTEGER
            );
            CREATE TABLE salaries (
                employee INTEGER,
                salary_cents INTEGER
            );
        """)

        random_transactions = (
            (
                transaction_id,
                random_generator.randrange(100, 10000),
                random_generator.randrange(100, 10000),
                random_generator.randrange(100, 90000),
            )
            for transaction_id in range(1, n + 1)
        )
        database.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)",
            random_transactions,
        )

        # These transfers let the investigation follow 1024 -> 2088 -> 3000.
        database.executemany(
            "INSERT INTO transactions VALUES (?, ?, ?, ?)",
            [(n + 1, 1024, 2088, 150000), (n + 2, 2088, 3000, 140000)],
        )
        # Salary data exists in the source but must never be exported.
        database.execute("INSERT INTO salaries VALUES (1, 99999999)")
        database.executescript("""
            CREATE INDEX tx_sender ON transactions(sender);
            CREATE INDEX tx_recipient ON transactions(recipient);
        """)


def plan(request):
    """Parse a supported request into a task plan; check permissions later."""
    # This is a fixed text parser, not an LLM or a general language parser.
    match = re.fullmatch(
        r"investigate (?:customer|account) (\d+)", request.strip(), re.I
    )
    if not match:
        raise ValueError("Supported request: investigate customer 1024")

    return {
        "target": int(match.group(1)),
        "operation": "investigate",
        "vcpu": 1,
        "memory_mib": 2048,
    }


class Broker:
    """Control which source records the worker can receive."""

    def __init__(self, path, target):
        """Open the source read-only and start with access to the target account."""
        if target != 1024:
            raise PermissionError("Demo principal is authorised for account 1024 only")

        database_uri = Path(path).resolve().as_uri() + "?mode=ro"
        self.db = sqlite3.connect(database_uri, uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute("BEGIN")  # Keep reads in one consistent transaction.
        self.target = target
        self.scope = {target}  # Accounts currently approved for this task.
        self.events = []  # Audit trail of approved and denied requests.

    def close(self):
        """Release the source database connection."""
        self.db.close()

    def extract(self):
        """Return transactions involving approved accounts, using four columns."""
        placeholders = ",".join("?" for _ in self.scope)
        # Bind the account list twice: once for senders, once for recipients.
        parameters = sorted(self.scope) * 2
        rows = self.db.execute(
            f"""
            SELECT id, sender, recipient, amount_cents
            FROM transactions
            WHERE sender IN ({placeholders}) OR recipient IN ({placeholders})
            ORDER BY id
            """,
            parameters,
        )
        return {
            "target": self.target,
            "transactions": [dict(row) for row in rows],
        }

    def expand(self, table, account):
        """Approve extra access only when a demo grant and transfer evidence exist."""
        has_grant = (
            table == "transactions"
            and type(account) is int
            and account == 2088
        )
        allowed = False
        if has_grant:
            # Verify the worker's claim against the source database itself.
            transfer_evidence = self.db.execute(
                """
                SELECT 1 FROM transactions
                WHERE sender = ? AND recipient = ? AND amount_cents >= 100000
                """,
                (self.target, account),
            ).fetchone()
            allowed = transfer_evidence is not None

        self.events.append({"table": table, "account": account, "approved": allowed})
        if allowed:
            self.scope.add(account)
        return allowed


def digest(path):
    """Return a SHA-256 fingerprint to compare the source before and after a run."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def local_run(work, data, stage):
    """Write approved input, run the trusted worker locally, and read its output."""
    input_path = work / "data.json"
    output_path = work / "result.json"
    input_path.write_text(json.dumps(data))

    # A subprocess runs separately but does not provide security isolation.
    subprocess.run(
        [sys.executable, str(ROOT / "worker.py"), str(input_path), str(stage)],
        check=True,
    )
    return json.loads(output_path.read_text())


class Cloud:
    """Archil backend verified by the Phase 2 demo; its task disk is retained."""

    def __init__(self):
        """Create a dedicated cloud disk shared by the two execution stages."""
        import archil

        self.archil = archil
        disk_name = "microscope-" + uuid.uuid4().hex[:12]
        self.disk = archil.create_disk(name=disk_name).disk
        print("Created task disk:", self.disk.id, file=sys.stderr)

    def run(self, work, data, stage):
        """Upload input and code, execute remotely, and download the result."""
        from archil import SandboxNetwork, SandboxEgressPolicy

        # `work` is unused here; the signature matches local_run().
        self.disk.put_object("data.json", json.dumps(data).encode())
        self.disk.put_object("worker.py", (ROOT / "worker.py").read_bytes())

        # These fixed resources match the demo plan; sizing is not dynamic yet.
        process = self.disk.exec(
            f"python3 /mnt/archil/worker.py /mnt/archil/data.json {stage}",
            stream=True,
            base_image="python:3.13",
            vcpu_count=1,
            mem_size_mib=2048,
            network=SandboxNetwork(
                egress=SandboxEgressPolicy(default="deny", allow=[])
            ),
        )
        execution_result = process.wait()
        if execution_result.exit_code != 0:
            raise RuntimeError(f"Cloud exec failed: {execution_result.exit_code}")

        return json.loads(self.disk.get_object("result.json"))


def demo(dbpath, request, cloud=False):
    """Run two analysis stages, verify the results, and return a report dictionary."""
    # Step 1: Parse the task and create the data gatekeeper.
    source_digest_before = digest(dbpath)
    task_plan = plan(request)
    broker = Broker(dbpath, task_plan["target"])
    timings = {}
    stages = []

    try:
        # Step 2: Choose local execution or the optional cloud backend.
        started_at = time.perf_counter()
        backend = Cloud() if cloud else None
        timings["backend_setup_s"] = time.perf_counter() - started_at

        with tempfile.TemporaryDirectory() as temporary_directory:
            work = Path(temporary_directory)
            run_worker = backend.run if backend else local_run

            # Step 3: Run exactly two rounds, with an expansion request in between.
            for stage in (1, 2):
                started_at = time.perf_counter()
                data = broker.extract()
                timings[f"extract_{stage}_s"] = time.perf_counter() - started_at

                started_at = time.perf_counter()
                result = run_worker(work, data, stage)
                timings[f"execute_{stage}_s"] = time.perf_counter() - started_at

                stages.append({
                    "records": len(data["transactions"]),
                    "payload_bytes": len(json.dumps(data).encode()),
                    "result": result,
                })

                if stage == 1 and result["next_request"]:
                    requested_account = result["next_request"]["account"]
                    broker.expand("transactions", requested_account)

            # Step 4: Demonstrate that unrelated data requests are denied.
            broker.expand("salaries", 1)
            broker.expand("transactions", 9999)

            # Step 5: Calculate independent SQL totals to verify the worker.
            baseline_outgoing = broker.db.execute(
                """
                SELECT COALESCE(SUM(amount_cents), 0)
                FROM transactions WHERE sender = ?
                """,
                (task_plan["target"],),
            ).fetchone()[0]
            source_transaction_count = broker.db.execute(
                "SELECT COUNT(*) FROM transactions"
            ).fetchone()[0]
            baseline_downstream = broker.db.execute(
                """
                SELECT COALESCE(SUM(amount_cents), 0)
                FROM transactions WHERE sender = 2088 AND recipient <> ?
                """,
                (task_plan["target"],),
            ).fetchone()[0]

        # Step 6: Assemble the report and check that the source is unchanged.
        final_result = stages[-1]["result"]
        baseline_match = (
            final_result["outgoing_cents"] == baseline_outgoing
            and final_result["downstream_outgoing_cents"] == baseline_downstream
        )
        return {
            "mode": "archil" if cloud else "local simulation",
            "plan": task_plan,
            "stages": stages,
            "policy_events": broker.events,
            "source_transaction_count": source_transaction_count,
            "baseline_outgoing_cents": baseline_outgoing,
            "baseline_match": baseline_match,
            "baseline_downstream_cents": baseline_downstream,
            "source_unchanged": source_digest_before == digest(dbpath),
            "timings": timings,
            "retained_cloud_disk": backend.disk.id if backend else None,
        }
    finally:
        # Close the source connection even if execution fails.
        broker.close()


def main():
    """Parse CLI options, create synthetic data, run the demo, and save JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud", action="store_true", help="Run on Archil")
    parser.add_argument(
        "--rows", type=int, default=100000, help="Random transaction count"
    )
    parser.add_argument(
        "--request", default="investigate customer 1024", help="Task request"
    )
    parser.add_argument("--out", default="report.json", help="Output report path")
    parser.add_argument('--dynamic', action='store_true', help='Use the Phase 3 budget-controlled loop')
    parser.add_argument('--agent', choices=('deterministic', 'llm'), default='deterministic',
                        help='Controller decision strategy for dynamic mode')
    parser.add_argument('--verification', choices=('strict', 'targeted'), default=None,
                        help='Dynamic observation verification (default: strict)')
    parser.add_argument('--resource-policy', choices=('fixed', 'adaptive'), default=None,
                        help='Controller resource selection (default: fixed 1 vCPU / 2 GiB)')
    parser.add_argument('--max-vcpu', type=int, help='Maximum requested vCPU (supported ceiling: 4)')
    parser.add_argument('--max-memory-mib', type=int, help='Maximum requested memory (ceiling: 8192 MiB)')
    parser.add_argument('--max-allocation-units', type=int, help='Cumulative resource planning units; not billed cost')
    parser.add_argument('--scenario', choices=('baseline', 'repeated-small', 'branches', 'simple', 'unauthorized'),
                        default='baseline', help='Synthetic dynamic demo fixture')
    parser.add_argument('--allowed-accounts', help='Trusted comma-separated account grants for dynamic mode')
    for name in ('rounds', 'accounts', 'records', 'payload-bytes', 'depth'):
        parser.add_argument('--max-' + name, type=int, help='Override the dynamic workspace budget')
    parser.add_argument('--max-runtime-seconds', type=float, help='Dynamic workspace execution deadline')
    args = parser.parse_args()

    from core.budget import WorkspaceBudget
    from core.policy import PermissionPolicy
    budget_overrides = {
        name: getattr(args, name)
        for name in WorkspaceBudget.__dataclass_fields__
        if getattr(args, name) is not None
    }
    if not args.dynamic and (budget_overrides or args.allowed_accounts is not None):
        parser.error('Budget overrides and account grants require --dynamic')
    if not args.dynamic and (args.agent != 'deterministic' or args.scenario != 'baseline'):
        parser.error('Agent and scenario selection require --dynamic')
    if not args.dynamic and args.verification is not None:
        parser.error('Observation verification selection requires --dynamic')
    from agents.resource_planner import ResourceLimits, ResourcePlanner
    resource_overrides = {name: getattr(args, name) for name in ResourceLimits.__dataclass_fields__
                          if getattr(args, name) is not None}
    if not args.dynamic and (args.resource_policy is not None or resource_overrides):
        parser.error('Resource selection requires --dynamic')
    try:
        limits = WorkspaceBudget(**budget_overrides)
        resource_planner = ResourcePlanner(args.resource_policy or 'fixed', ResourceLimits(**resource_overrides))
        policy = (PermissionPolicy(frozenset(int(account) for account in args.allowed_accounts.split(',')))
                  if args.allowed_accounts is not None else PermissionPolicy())
    except (ValueError, TypeError) as error:
        parser.error(str(error))

    from agents.deterministic import DeterministicProvider
    provider, planner = DeterministicProvider(), None
    if args.agent == 'llm':
        from agents.llm_client import LLMClient, load_llm_settings
        from agents.task_planner import TaskPlanner
        from agents.decision_agent import LLMDecisionProvider
        try:
            client = LLMClient(load_llm_settings(), max_calls=limits.max_rounds + 1)
        except (ValueError, RuntimeError) as error:
            parser.error(str(error))
        provider, planner = LLMDecisionProvider(client), TaskPlanner(client)

    if args.cloud:
        try:
            load_archil_environment()
        except (RuntimeError, ValueError) as error:
            parser.error(str(error))

    # The synthetic source is removed automatically when this block ends.
    with tempfile.TemporaryDirectory() as temporary_directory:
        database_path = Path(temporary_directory) / "mother.db"
        if args.scenario == 'baseline':
            seed(database_path, args.rows)
        else:
            from examples.scenarios import seed_scenario
            seed_scenario(database_path, args.scenario)
        if args.dynamic:
            from core.orchestrator import run_workspace
            from infrastructure.local_backend import LocalBackend
            from infrastructure.archil_backend import ArchilBackend
            backend = ArchilBackend(compute_only=True) if args.cloud else LocalBackend(compute_only=True)
            report = run_workspace(database_path, None if planner else plan(args.request)['target'],
                                   limits=limits, policy=policy, backend=backend,
                                   provider=provider, planner=planner, request=args.request,
                                   verification=args.verification or 'strict', resource_planner=resource_planner)
            report['scenario'] = args.scenario
        else:
            report = demo(database_path, args.request, args.cloud)

    report_json = json.dumps(report, indent=2)
    Path(args.out).write_text(report_json)
    print(report_json)
    return 0 if not args.dynamic or report['status'] == 'completed' else 1


if __name__ == "__main__":
    raise SystemExit(main())
