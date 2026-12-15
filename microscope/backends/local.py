"""A timeout-enforced subprocess backend for fixed trusted code, not a sandbox."""

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from microscope.resource_planner import ComputeProfile
from microscope.workload import worker_path

ROOT = Path(__file__).resolve().parents[2]
MAX_RESULT_BYTES = 64 * 1024


class BackendTimeout(TimeoutError):
    pass


class BackendError(RuntimeError):
    pass


def read_result(path):
    """Bound returned JSON before the controller parses untrusted worker output."""
    with Path(path).open('rb') as source:
        result = source.read(MAX_RESULT_BYTES + 1)
    if len(result) > MAX_RESULT_BYTES:
        raise BackendError('worker_result_too_large')
    return result


class LocalBackend:
    mode = 'local dynamic simulation'

    def __init__(self, compute_only=False, worker='financial'):
        worker_path(worker)
        if worker == 'incident' and os.name != 'posix':
            raise ValueError('Incident local execution requires POSIX process-group cleanup')
        self.worker = worker
        self.compute_only = compute_only
        self.compute_profile = ComputeProfile()
        self.directory = tempfile.TemporaryDirectory(prefix='microscope-dynamic-')
        self.work = Path(self.directory.name)

    def configure_resources(self, profile):
        self.compute_profile = ComputeProfile.from_dict(profile.as_dict())
        return {'requested_profile': self.compute_profile.as_dict(),
                'application': 'planning_only_local', 'host_resources_enforced': False}

    def run(self, payload, timeout_seconds):
        deadline = time.monotonic() + timeout_seconds
        input_path = self.work / 'data.json'
        output_path = self.work / 'result.json'
        output_path.unlink(missing_ok=True)
        input_path.write_bytes(payload)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BackendTimeout('runtime_limit_reached')
        # Do not forward API keys or other controller secrets into the worker.
        environment = {name: os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT')
                       if name in os.environ}
        try:
            if self.worker == 'incident':
                # Reproduction has child processes; timeout must terminate the whole group.
                process = subprocess.Popen(
                    [sys.executable, str(ROOT / worker_path(self.worker)), str(input_path), '--observe'],
                    env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                try:
                    process.wait(timeout=remaining)
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    raise
                result = process
            else:
                result = subprocess.run(
                    [sys.executable, str(ROOT / worker_path(self.worker)), str(input_path),
                     '--observe' if self.compute_only else '--dynamic'],
                    timeout=remaining, env=environment, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, check=False,
                )
        except subprocess.TimeoutExpired:
            raise BackendTimeout('runtime_limit_reached') from None
        if result.returncode != 0:
            raise BackendError('worker_process_failed')
        return read_result(output_path)

    def close(self):
        self.directory.cleanup()
        return {'verified': not self.work.exists(), 'status': 'local_files_removed'}
