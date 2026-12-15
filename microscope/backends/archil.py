"""Dynamic Archil backend with a killable controller helper and owned-disk cleanup.

The parent bounds SDK calls by a subprocess deadline. Remote commands also receive
an explicit server-side timeout. Cleanup has a separate bounded grace period.
An interrupted creation may require reconciliation using the private inventory.
"""

import argparse
import json
import math
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from microscope.resource_planner import ComputeProfile
from microscope.workload import worker_path

from .local import BackendError, BackendTimeout, MAX_RESULT_BYTES, ROOT, read_result


def write_private(path, value):
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value))
    temporary.chmod(0o600)
    temporary.replace(path)


def validate_result(output, execution_id, field='action'):
    """Reject missing/mismatched envelopes before returning an action upstream."""
    if len(output) > MAX_RESULT_BYTES:
        raise BackendError('worker_result_too_large')

    def unique_object(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError('duplicate key')
            result[name] = value
        return result

    def reject_constant(value):
        raise ValueError('non-finite number')

    try:
        envelope = json.loads(output, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise BackendError('invalid_worker_result') from None
    if type(envelope) is not dict or set(envelope) != {'execution_id', field}:
        raise BackendError('invalid_worker_result')
    if envelope['execution_id'] != execution_id:
        raise BackendError('worker_execution_id_mismatch')
    if type(envelope[field]) is not dict:
        raise BackendError('invalid_worker_result')
    return json.dumps(envelope[field]).encode('utf-8')


class ArchilBackend:
    mode = 'archil dynamic'

    def __init__(self, cleanup_timeout_seconds=10, inventory_directory=None, compute_only=False, worker='financial'):
        worker_path(worker)
        self.worker = worker
        self.compute_only = compute_only
        self.compute_profile = ComputeProfile()
        self.directory = tempfile.TemporaryDirectory(prefix='microscope-cloud-controller-')
        self.work = Path(self.directory.name)
        private = Path(inventory_directory) if inventory_directory is not None else ROOT / '.venv'
        private.mkdir(parents=True, exist_ok=True)
        self.inventory = private / f'phase3-resources-{uuid.uuid4().hex}.json'
        self.cleanup_timeout_seconds = cleanup_timeout_seconds
        self.started = False

    def configure_resources(self, profile):
        self.compute_profile = ComputeProfile.from_dict(profile.as_dict())
        return {'requested_profile': self.compute_profile.as_dict(),
                'application': 'archil_exec_request', 'actual_allocation_measured': False}

    def _helper(self, operation, timeout):
        if timeout <= 0:
            raise BackendTimeout('runtime_limit_reached')
        deadline = time.monotonic() + timeout
        job = self.work / 'job.json'
        write_private(job, {'operation': operation, 'inventory': str(self.inventory),
                            'work': str(self.work), 'timeout_seconds': timeout,
                            'deadline': deadline, 'compute_only': self.compute_only or self.worker != 'financial',
                            'worker': self.worker,
                            'compute_profile': self.compute_profile.as_dict()})
        error_path = self.work / 'error.json'
        error_path.unlink(missing_ok=True)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BackendTimeout('runtime_limit_reached')
        try:
            result = subprocess.run(
                [sys.executable, '-m', 'microscope.backends.archil', '--job', str(job)],
                cwd=ROOT, timeout=remaining, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=False,
            )
        except subprocess.TimeoutExpired:
            # subprocess.run kills and waits for this helper, even if the SDK hangs.
            raise BackendTimeout('runtime_limit_reached') from None
        if result.returncode != 0:
            error = json.loads(error_path.read_text()) if error_path.exists() else {}
            if error.get('timeout'):
                raise BackendTimeout('runtime_limit_reached')
            raise BackendError(error.get('error_code') or 'archil_operation_failed')

    def run(self, payload, timeout_seconds):
        deadline = time.monotonic() + timeout_seconds
        (self.work / 'result.json').unlink(missing_ok=True)
        (self.work / 'data.json').write_bytes(payload)
        if not self.started:
            write_private(self.inventory, {
                'name': 'microscope-dynamic-' + uuid.uuid4().hex[:12],
                'status': 'not_created',
            })
            self.started = True
        self._helper('run', deadline - time.monotonic())
        return read_result(self.work / 'result.json')

    def close(self):
        cleanup = {'verified': True, 'status': 'not_created'}
        try:
            if self.started:
                self._helper('cleanup', self.cleanup_timeout_seconds)
                state = json.loads(self.inventory.read_text())
                cleanup = {'verified': state['status'] in ('not_created', 'deleted_verified_404'),
                           'status': state['status']}
        except Exception:
            cleanup = {'verified': False, 'status': 'cleanup_unverified'}
        finally:
            self.directory.cleanup()
        return cleanup


def execute_job(job, client, network):
    """Trusted helper body, separated for offline SDK contract tests."""
    work = Path(job['work'])
    inventory = Path(job['inventory'])
    state = json.loads(inventory.read_text())
    deadline = job['deadline']

    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise BackendTimeout('runtime_limit_reached')
        return value

    if job['operation'] == 'cleanup':
        if not state.get('id'):
            if state['status'] != 'not_created':
                raise BackendError('creation_outcome_unknown')
            return
        try:
            disk = client.disks.get(state['id'])
        except Exception as error:
            if getattr(error, 'status', None) != 404:
                raise
            state['status'] = 'deleted_verified_404'
            write_private(inventory, state)
            return
        disk.delete()
        try:
            client.disks.get(state['id'])
        except Exception as error:
            if getattr(error, 'status', None) != 404:
                raise
        else:
            raise BackendError('disk_still_present')
        state['status'] = 'deleted_verified_404'
        write_private(inventory, state)
        return

    program = job.get('worker', 'financial')
    program_path = worker_path(program)
    profile = ComputeProfile.from_dict(job.get('compute_profile', ComputeProfile().as_dict()))
    remaining()
    if not state.get('id'):
        # Persist before the request, so an ambiguous timeout is never "no resource".
        state['status'] = 'creation_pending'
        write_private(inventory, state)
        disk = client.disks.create(name=state['name']).disk
        state.update(id=disk.id, status='created')
        write_private(inventory, state)
    else:
        disk = client.disks.get(state['id'])
    remaining()
    payload = (work / 'data.json').read_bytes()
    execution_id = uuid.uuid4().hex
    result_key = f'result-{execution_id}.json'
    execution = {'execution_id': execution_id, 'result_key': result_key,
                 'requested_profile': profile.as_dict(),
                 'payload_bytes': len(payload),
                 'records': (len(json.loads(payload)['transactions']) if program == 'financial'
                             else json.loads(payload)['record_count']),
                 'worker': program, 'status': 'prepared'}
    state.setdefault('executions', []).append(execution)
    write_private(inventory, state)
    disk.put_object('data.json', payload)
    execution['status'] = 'input_uploaded'
    write_private(inventory, state)
    remaining()
    disk.put_object('worker.py', (ROOT / program_path).read_bytes())
    seconds = math.floor(min(remaining(), 300))
    if seconds < 1:
        raise BackendTimeout('runtime_limit_reached')
    stage = '--observe' if job.get('compute_only') else '--dynamic'
    process = disk.exec(
        f'python3 /mnt/archil/worker.py /mnt/archil/data.json {stage} '
        f'--execution-id {execution_id}',
        stream=True, base_image='python:3.13', vcpu_count=profile.vcpu, mem_size_mib=profile.memory_mib,
        network=network, timeout_seconds=seconds,
    )
    try:
        execution['status'] = 'started'
        write_private(inventory, state)
        result = process.wait()
        execution['exit_code'] = result.exit_code
        write_private(inventory, state)
        remaining()
        if result.exit_code != 0:
            if getattr(result, 'status', None) == 'timed_out':
                raise BackendTimeout('runtime_limit_reached')
            raise BackendError('remote_worker_failed')
    except BaseException:
        try:
            process.kill()
        except Exception:
            pass
        raise
    try:
        output = disk.get_object(result_key)
    except Exception as error:
        if getattr(error, 'status', None) == 404:
            raise BackendError('worker_result_missing') from None
        raise
    remaining()
    action = validate_result(output, execution_id, 'observation' if job.get('compute_only') else 'action')
    (work / 'result.json').write_bytes(action)
    execution['status'] = 'result_validated'
    write_private(inventory, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True)
    args = parser.parse_args()
    job = json.loads(Path(args.job).read_text())
    try:
        from archil import Archil, SandboxEgressPolicy, SandboxNetwork
        with Archil(timeout=min(30, job['timeout_seconds'])) as client:
            execute_job(job, client, SandboxNetwork(
                egress=SandboxEgressPolicy(default='deny', allow=[])))
    except Exception as error:
        # No SDK messages, tokens, disk IDs, or request bodies enter public results.
        write_private(Path(job['work']) / 'error.json', {
            'error_type': type(error).__name__, 'timeout': isinstance(error, BackendTimeout),
            'error_code': str(error) if isinstance(error, BackendError) else None,
        })
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
