"""Opt-in Archil smoke test for storage, Python execution, and persistence.

Run with: .venv/bin/python -m benchmarks.test_archil
Reads ARCHIL_API_KEY from the environment or project .env; ARCHIL_REGION defaults to aws-us-east-1.

This creates one disk and makes three serverless calls, which may incur charges.
The disk is retained for inspection, including after a failure. Delete only the
printed test disk when finished. This functional test uses default compute sizing
and default network access; it does not verify network or data isolation.
"""

import argparse
import os
import shlex
import sys
import textwrap
import time
import uuid
from importlib.metadata import version

from .cloud_test_support import load_sdk


def run_python(disk, label, source):
    """Run a small Python program in a fresh execution and check its exit code."""
    print(f"\n{label}", flush=True)
    command = "python3 -c " + shlex.quote(textwrap.dedent(source))
    started_at = time.perf_counter()
    process = disk.exec(command, stream=True, base_image="python:3.13")
    result = process.wait()
    elapsed = time.perf_counter() - started_at

    print(f"Exit code: {result.exit_code}", flush=True)
    print(f"Execution time (including startup and round trip): {elapsed:.3f}s")
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if result.exit_code != 0:
        raise RuntimeError(f"{label} failed with exit code {result.exit_code}")
    return result


def smoke_test(archil):
    """Create a test disk, round-trip a file, and verify state across executions."""
    disk = None
    try:
        # Step 1: Create a new workspace used only by this smoke test.
        print("\n[1/5] Create a dedicated Archil disk", flush=True)
        started_at = time.perf_counter()
        disk_name = "microscope-test-" + uuid.uuid4().hex[:12]
        disk = archil.create_disk(name=disk_name).disk
        print(f"Disk ID: {disk.id}", flush=True)
        print(f"Disk creation time: {time.perf_counter() - started_at:.3f}s")

        # Step 2: Verify the object API returns exactly the uploaded bytes.
        print("\n[2/5] Upload and retrieve a test file", flush=True)
        started_at = time.perf_counter()
        expected_content = b"Hello MicroScope"
        disk.put_object("test.txt", expected_content)
        content = disk.get_object("test.txt")
        if content != expected_content:
            raise RuntimeError("Storage round-trip returned different content")
        print(f"Storage round-trip time: {time.perf_counter() - started_at:.3f}s")
        print("Storage test passed")

        # Step 3: Actually run Python, rather than only selecting a Python image.
        run_python(disk, "[3/5] MicroVM A: read the uploaded file", """
            import platform
            import socket
            from pathlib import Path

            content = Path('/mnt/archil/test.txt').read_bytes()
            if content != b'Hello MicroScope':
                raise RuntimeError('Mounted file differs from uploaded data')
            print('Python:', platform.python_version())
            print('Hostname:', socket.gethostname())
            print(content.decode())
        """)
        print("Remote Python test passed")

        # Step 4: Write state to the mounted disk, not the temporary VM filesystem.
        run_python(disk, "[4/5] MicroVM B: write persistent state", """
            import socket
            from pathlib import Path

            Path('/mnt/archil/state.txt').write_text('Persistent state')
            print('Hostname:', socket.gethostname())
            print('Persistent state written')
        """)

        # Step 5: A separate exec must see the file written by the previous exec.
        run_python(disk, "[5/5] MicroVM C: read persistent state", """
            import socket
            from pathlib import Path

            content = Path('/mnt/archil/state.txt').read_text()
            if content != 'Persistent state':
                raise RuntimeError('State did not persist between executions')
            print('Hostname:', socket.gethostname())
            print(content)
        """)
        if disk.get_object("state.txt") != b"Persistent state":
            raise RuntimeError("VM-written state could not be read through the SDK")
        print("Persistence test passed")
        print("\nAll functional smoke tests passed.")
        print("Account plan, isolation, resource sizing, and cleanup remain unverified.")
    finally:
        if disk is not None:
            print(f"\nRetained test disk: {disk.id}", flush=True)
            print("Delete only this test disk in the Archil Console after inspection.")


def main():
    """Validate local setup before making any cloud requests."""
    argparse.ArgumentParser(description=__doc__).parse_args()
    print("MicroScope Archil functional smoke test", flush=True)
    print(f"Local Python: {sys.version.split()[0]}", flush=True)
    try:
        archil = load_sdk()
    except ImportError:
        print("Install the SDK: .venv/bin/python -m pip install -r requirements-cloud.txt")
        return 2
    except (RuntimeError, ValueError) as error:
        print(f"BLOCKED: {error}. No cloud resources were created.")
        return 2

    print(f"Archil SDK: {version('archil')}", flush=True)
    region = os.environ.setdefault("ARCHIL_REGION", "aws-us-east-1")
    print(f"Region: {region}", flush=True)

    print("Using default compute sizing and default network access.", flush=True)
    print("Creates one retained disk and runs three serverless calls.", flush=True)
    try:
        smoke_test(archil)
    except archil.ArchilError as error:
        # Print structured error metadata without dumping request credentials.
        print(
            f"FAILED: {type(error).__name__} "
            f"(status={error.status}, code={error.code})",
            file=sys.stderr,
        )
        return 1
    except RuntimeError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
