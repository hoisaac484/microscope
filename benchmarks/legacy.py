"""Historical two-round implementation retained only for benchmark reproduction.

This module is not the public application entry point. Use python -m demo.run.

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

from microscope.configuration import load_archil_environment

ROOT = Path(__file__).resolve().parents[1]
from demo.financial.scenarios import seed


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
        [sys.executable, str(ROOT / "demo" / "financial" / "worker.py"), str(input_path), str(stage)],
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
        self.disk.put_object("worker.py", (ROOT / "demo" / "financial" / "worker.py").read_bytes())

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
