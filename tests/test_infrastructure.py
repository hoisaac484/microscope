"""Execution backends, credentials, configuration, and lifecycle."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from benchmarks.cloud_test_support import source_hashes
from demo.financial.worker import analyze_dynamic, summarize
from microscope.backends.archil import ArchilBackend, execute_job, validate_result, write_private
from microscope.backends.local import BackendError, BackendTimeout, LocalBackend
from microscope.configuration import load_archil_environment
from microscope.resource_planner import ComputeProfile


class FakeApiError(Exception):
    def __init__(self, status):
        self.status = status


class FakeDisk:
    id = 'dsk-offline-owned'

    def __init__(self):
        self.files = {}
        self.executions = []
        self.deleted = False
        self.result_size = None
        self.exit_code = 0
        self.killed = False
        self.skip_write = False
        self.wrong_execution_id = False
        self.reads = []

    def put_object(self, name, content):
        self.files[name] = content

    def exec(self, command, **options):
        self.executions.append((command, options))
        arguments = shlex.split(command)
        execution_id = arguments[arguments.index('--execution-id') + 1]
        observe = '--observe' in arguments
        if not self.skip_write:
            self.files[f'result-{execution_id}.json'] = json.dumps({
                'execution_id': 'old-execution' if self.wrong_execution_id else execution_id,
                'observation' if observe else 'action':
                    (summarize if observe else analyze_dynamic)(json.loads(self.files['data.json'])),
            }).encode()
        return SimpleNamespace(
            wait=lambda: SimpleNamespace(exit_code=self.exit_code, status='completed'),
            kill=lambda: setattr(self, 'killed', True),
        )

    def get_object(self, name):
        self.reads.append(name)
        if name not in self.files:
            raise FakeApiError(404)
        return b'x' * self.result_size if self.result_size else self.files[name]

    def delete(self):
        self.deleted = True


class TestLocalBackend(unittest.TestCase):
    def test_real_worker_protocol(self):
        backend = LocalBackend()
        try:
            payload = json.dumps({'target': 1024, 'scope': [1024], 'depths': {'1024': 0},
                                  'threshold_cents': 100000, 'transactions': []}).encode()
            result = json.loads(backend.run(payload, 30))
            self.assertEqual(result['action'], 'finish')
        finally:
            self.assertTrue(backend.close()['verified'])

    def test_timeout_really_terminates_local_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'demo' / 'financial').mkdir(parents=True)
            (root / 'demo' / 'financial' / 'worker.py').write_text(
                "import time\ntime.sleep(60)\n"
            )
            backend = LocalBackend()
            processes = []
            real_popen = subprocess.Popen

            def capture_process(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                processes.append(process)
                return process

            try:
                # Capture the OS process directly. Python startup need not finish
                # or write a PID file before the deadline for this test to pass.
                with (patch('microscope.backends.local.ROOT', root),
                      patch('microscope.backends.local.subprocess.Popen', side_effect=capture_process)):
                    with self.assertRaises(BackendTimeout):
                        backend.run(b'{}', 0.5)
                self.assertEqual(len(processes), 1)
                self.assertIsNotNone(processes[0].poll(), 'Timed-out child is still running')
                self.assertNotEqual(processes[0].returncode, 0)
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                backend.close()

    def test_controller_credentials_are_not_in_worker_environment(self):
        backend = LocalBackend()
        try:
            def run(command, **options):
                self.assertNotIn('ARCHIL_API_KEY', options['env'])
                self.assertNotIn('DATABASE_URL', options['env'])
                self.assertNotIn('OPENAI_API_KEY', options['env'])
                (backend.work / 'result.json').write_text('{}')
                return SimpleNamespace(returncode=0)
            with patch.dict(os.environ, {'ARCHIL_API_KEY': 'offline-key', 'DATABASE_URL': 'private',
                                        'OPENAI_API_KEY': 'offline-llm-key'}):
                with patch('microscope.backends.local.subprocess.run', side_effect=run):
                    backend.run(b'{}', 1)
        finally:
            backend.close()


class TestArchilBackend(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.work = Path(self.directory.name)
        self.inventory = self.work / 'inventory.json'
        write_private(self.inventory, {'name': 'microscope-dynamic-offline', 'status': 'not_created'})
        self.disk = FakeDisk()
        self.create_count = 0
        def create(**kwargs):
            self.create_count += 1
            return SimpleNamespace(disk=self.disk)
        def get(disk_id):
            self.assertEqual(disk_id, self.disk.id)
            if self.disk.deleted:
                raise FakeApiError(404)
            return self.disk
        self.client = SimpleNamespace(disks=SimpleNamespace(create=create, get=get))
        self.network = object()
        (self.work / 'data.json').write_text(json.dumps({
            'target': 1024, 'scope': [1024], 'depths': {'1024': 0},
            'threshold_cents': 100000, 'transactions': [],
        }))

    def job(self, operation='run'):
        return {'operation': operation, 'inventory': str(self.inventory), 'work': str(self.work),
                'timeout_seconds': 25, 'deadline': time.monotonic() + 25}

    def test_real_worker_writes_execution_specific_envelope(self):
        execution_id = 'a' * 32
        worker = Path(__file__).resolve().parents[1] / 'demo' / 'financial' / 'worker.py'
        subprocess.run([sys.executable, str(worker), str(self.work / 'data.json'),
                        '--dynamic', '--execution-id', execution_id], check=True, timeout=30)
        output = (self.work / f'result-{execution_id}.json').read_bytes()
        self.assertEqual(json.loads(validate_result(output, execution_id))['action'], 'finish')
        self.assertFalse((self.work / 'result.json').exists())

    def test_invalid_envelopes_are_rejected(self):
        for output in (b'{}', b'[]', b'{"execution_id":"a","action":null}',
                       b'{"execution_id":"a","action":{},"action":{}}',
                       b'{"execution_id":"a","action":{"value":NaN}}'):
            with self.subTest(output=output), self.assertRaises(BackendError):
                validate_result(output, 'a')

    def test_cloud_compute_only_mode_keeps_network_policy_and_freshness(self):
        execute_job({**self.job(), 'compute_only': True}, self.client, self.network)
        command, options = self.disk.executions[0]
        self.assertIn('--observe', command)
        self.assertNotIn('env', options)
        self.assertIs(options['network'], self.network)
        output = json.loads((self.work / 'result.json').read_text())
        self.assertEqual(output['findings']['target'], 1024)
        self.assertNotIn('action', output)
        self.disk.skip_write = True
        with self.assertRaisesRegex(BackendError, 'worker_result_missing'):
            execute_job({**self.job(), 'compute_only': True}, self.client, self.network)
        execute_job(self.job('cleanup'), self.client, self.network)
        self.assertTrue(self.disk.deleted)

    def test_observation_envelope_cannot_be_replaced_by_an_action(self):
        with self.assertRaisesRegex(BackendError, 'invalid_worker_result'):
            validate_result(b'{"execution_id":"a","action":{}}', 'a', 'observation')

    def test_profiles_change_on_the_same_disk_without_relaxing_network(self):
        for profile in (ComputeProfile(), ComputeProfile('medium', 2, 4096), ComputeProfile('large', 4, 8192)):
            execute_job({**self.job(), 'compute_only': True, 'compute_profile': profile.as_dict()},
                        self.client, self.network)
            _, options = self.disk.executions[-1]
            self.assertEqual((options['vcpu_count'], options['mem_size_mib']),
                             (profile.vcpu, profile.memory_mib))
            self.assertIs(options['network'], self.network)
            self.assertNotIn('env', options)
        self.assertEqual(self.create_count, 1)
        state = json.loads(self.inventory.read_text())
        self.assertEqual([e['requested_profile']['name'] for e in state['executions']],
                         ['small', 'medium', 'large'])
        self.assertEqual(len({e['result_key'] for e in state['executions']}), 3)
        execute_job(self.job('cleanup'), self.client, self.network)
        self.assertTrue(self.disk.deleted)

    def test_invalid_helper_profile_creates_no_disk_or_upload(self):
        job = {**self.job(), 'compute_profile': {'name': 'small', 'vcpu': 32, 'memory_mib': 65536}}
        with self.assertRaises(ValueError):
            execute_job(job, self.client, self.network)
        self.assertEqual(self.create_count, 0)
        self.assertEqual(self.disk.files, {})

    def test_parent_forwards_profile_to_trusted_helper_job(self):
        backend = ArchilBackend(compute_only=True, inventory_directory=self.work)
        try:
            backend.configure_resources(ComputeProfile('medium', 2, 4096))
            with patch('microscope.backends.archil.subprocess.run', return_value=SimpleNamespace(returncode=0)):
                backend._helper('run', 5)
            job = json.loads((backend.work / 'job.json').read_text())
            self.assertEqual(job['compute_profile'], {'name': 'medium', 'vcpu': 2, 'memory_mib': 4096})
            self.assertTrue(job['compute_only'])
        finally:
            backend.close()

    def test_disk_persists_and_each_round_has_timeout_network_policy(self):
        execute_job(self.job(), self.client, self.network)
        execute_job(self.job(), self.client, self.network)
        self.assertEqual(self.create_count, 1)
        self.assertEqual(len(self.disk.executions), 2)
        for command, options in self.disk.executions:
            self.assertIn('--dynamic', command)
            self.assertIs(options['network'], self.network)
            self.assertEqual(options['vcpu_count'], 1)
            self.assertEqual(options['mem_size_mib'], 2048)
            self.assertTrue(options['stream'])
            self.assertGreaterEqual(options['timeout_seconds'], 1)
            self.assertLessEqual(options['timeout_seconds'], 25)
            self.assertNotIn('env', options)
        result_keys = [key for key in self.disk.files if key.startswith('result-')]
        self.assertEqual(len(result_keys), 2)
        self.assertEqual(set(self.disk.files), {'data.json', 'worker.py', *result_keys})
        execute_job(self.job('cleanup'), self.client, self.network)
        self.assertTrue(self.disk.deleted)
        self.assertEqual(json.loads(self.inventory.read_text())['status'], 'deleted_verified_404')
        execute_job(self.job('cleanup'), self.client, self.network)

    def test_http_403_is_not_treated_as_cleanup_success(self):
        write_private(self.inventory, {'id': self.disk.id, 'status': 'created'})
        self.client.disks.get = lambda disk_id: (_ for _ in ()).throw(FakeApiError(403))
        with self.assertRaises(FakeApiError):
            execute_job(self.job('cleanup'), self.client, self.network)
        self.assertEqual(json.loads(self.inventory.read_text())['status'], 'created')

    def test_unknown_creation_is_reported_without_enumerating_account(self):
        write_private(self.inventory, {'name': 'pending', 'status': 'creation_pending'})
        with self.assertRaisesRegex(BackendError, 'creation_outcome_unknown'):
            execute_job(self.job('cleanup'), self.client, self.network)

    def test_remote_worker_failure_and_oversized_response_fail_closed(self):
        self.disk.exit_code = 1
        with self.assertRaisesRegex(BackendError, 'remote_worker_failed'):
            execute_job(self.job(), self.client, self.network)
        self.assertTrue(self.disk.killed)
        self.disk.exit_code = 0
        self.disk.result_size = 64 * 1024 + 1
        with self.assertRaisesRegex(BackendError, 'worker_result_too_large'):
            execute_job(self.job(), self.client, self.network)

    def test_expired_deadline_never_creates_a_disk(self):
        job = self.job()
        job['deadline'] = time.monotonic() - 1
        with self.assertRaises(BackendTimeout):
            execute_job(job, self.client, self.network)
        self.assertEqual(self.create_count, 0)

    def test_success_without_new_output_cannot_reuse_previous_result(self):
        execute_job(self.job(), self.client, self.network)
        old_keys = set(self.disk.files)
        self.disk.files['result.json'] = b'{"action": "finish"}'
        self.disk.skip_write = True
        with self.assertRaisesRegex(BackendError, 'worker_result_missing'):
            execute_job(self.job(), self.client, self.network)
        self.assertNotIn(self.disk.reads[-1], old_keys)
        self.assertNotEqual(self.disk.reads[-1], 'result.json')

    def test_execution_id_must_match_even_at_the_correct_result_path(self):
        self.disk.wrong_execution_id = True
        with self.assertRaisesRegex(BackendError, 'worker_execution_id_mismatch'):
            execute_job(self.job(), self.client, self.network)

    def test_controller_helper_timeout_returns_without_waiting_for_sdk(self):
        backend = ArchilBackend(inventory_directory=self.work)
        try:
            with patch('microscope.backends.archil.subprocess.run',
                       side_effect=subprocess.TimeoutExpired('helper', 0.01)):
                with self.assertRaises(BackendTimeout):
                    backend.run(b'{}', 0.01)
                cleanup = backend.close()
                self.assertFalse(cleanup['verified'])
                self.assertTrue(backend.inventory.exists())
        finally:
            backend.directory.cleanup()


class TestConfiguration(unittest.TestCase):
    def test_environment_takes_priority_and_unknown_settings_are_ignored(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {'ARCHIL_API_KEY': 'existing-test-key'}, clear=True):
            root = Path(temporary)
            (root / '.env').write_text(
                'ARCHIL_API_KEY=file-test-key\n'
                'export ARCHIL_REGION="aws-us-east-1" # local region\n'
                'UNRELATED_SETTING=ignored\n'
            )
            load_archil_environment(root)
            self.assertEqual(os.environ['ARCHIL_API_KEY'], 'existing-test-key')
            self.assertEqual(os.environ['ARCHIL_REGION'], 'aws-us-east-1')
            self.assertNotIn('UNRELATED_SETTING', os.environ)

    def test_values_are_literal_and_never_run_shell_commands(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            root = Path(temporary)
            marker = root / 'must-not-exist'
            value = f'$(touch {marker})'
            (root / '.env').write_text(f"ARCHIL_API_KEY='{value}'\n")
            load_archil_environment(root)
            self.assertEqual(os.environ['ARCHIL_API_KEY'], value)
            self.assertFalse(marker.exists())

    def test_missing_key_fails_before_cloud_use(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            (Path(temporary) / '.env').write_text('ARCHIL_API_KEY=\n')
            with self.assertRaisesRegex(RuntimeError, 'Set ARCHIL_API_KEY'):
                load_archil_environment(temporary)

    def test_parse_error_does_not_echo_the_value(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            (Path(temporary) / '.env').write_text('ARCHIL_API_KEY="private-test-value\n')
            with self.assertRaises(ValueError) as caught:
                load_archil_environment(temporary)
            self.assertNotIn('private-test-value', str(caught.exception))

    def test_hashes_cover_explicit_directories_with_relative_identifiers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ('demo/run.py', 'benchmarks/probe.py', 'microscope/budget.py',
                         'microscope/backends/local.py', 'demo/financial/prompts.py', 'demo/financial/scenarios.py',
                         'tests/probe.py', '.venv/private.py'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('# fixture\n')
            with patch('benchmarks.cloud_test_support.ROOT', root):
                fingerprints = source_hashes()
            self.assertEqual(set(fingerprints), {
                'demo/run.py', 'benchmarks/probe.py', 'microscope/budget.py',
                'microscope/backends/local.py', 'demo/financial/prompts.py', 'demo/financial/scenarios.py', 'tests/probe.py',
            })


if __name__ == '__main__':
    unittest.main()
