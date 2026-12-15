"""Second-workload regressions: scoped files, real diagnostics, persistence, and cleanup."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from demo.incident.broker import FilePolicy
from demo.incident.scenario import CONFIG, CUSTOMERS, DIAGNOSTIC, LOGS, SOURCE, seed_incident
from demo.incident.strategy import IncidentStrategy
from demo.incident.workload import IncidentWorkload
from demo.run import main
from microscope.backends.archil import execute_job, write_private
from microscope.backends.local import BackendTimeout, LocalBackend
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workload
from microscope.resource_planner import ResourceLimits, ResourcePlanner


class RecordingBackend(LocalBackend):
    def __init__(self, transform=None, remove_prior=False):
        super().__init__(compute_only=True, worker='incident')
        self.payloads = []
        self.transform = transform
        self.remove_prior = remove_prior

    def run(self, payload, timeout_seconds):
        self.payloads.append(json.loads(payload))
        if self.remove_prior and len(self.payloads) == 2:
            (self.work / 'incident-inspect.json').unlink()
        result = super().run(payload, timeout_seconds)
        if self.transform:
            return json.dumps(self.transform(json.loads(result))).encode()
        return result


class TestIncident(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / 'enterprise'
        seed_incident(self.root)

    def run_incident(self, *, backend=None, policy=None, strategy=None, limits=None, resource_limits=None):
        backend = backend if backend is not None else RecordingBackend()
        self.addCleanup(backend.close)
        report = run_workload(IncidentWorkload(self.root, policy=policy, strategy=strategy),
            backend=backend, limits=limits,
            resource_planner=ResourcePlanner('adaptive', resource_limits))
        self.assertTrue(report['cleanup']['verified'])
        return report, backend

    def test_progress_observer_cannot_mutate_scope_or_verification(self):
        events = []
        backend = RecordingBackend()
        self.addCleanup(backend.close)
        def progress(event):
            events.append(event['event'])
            if 'stage' in event:
                event['stage']['scope'].append(CUSTOMERS)
                event['stage']['status'] = 'observer_modified'
        report = run_workload(IncidentWorkload(self.root), backend=backend,
                              resource_planner=ResourcePlanner('adaptive'), progress=progress)
        self.assertEqual(report['status'], 'completed')
        self.assertNotIn(CUSTOMERS, report['scope'])
        self.assertTrue(all(stage['status'] == 'completed' for stage in report['stages']))
        self.assertEqual(events.count('stage_started'), 3)
        self.assertEqual(events.count('scope_expanded'), 2)
        self.assertEqual(events[-2:], ['cleanup_started', 'cleanup_finished'])

    def test_progress_failure_does_not_skip_budget_denial_or_cleanup(self):
        backend = RecordingBackend()
        self.addCleanup(backend.close)
        def broken_output(event):
            raise BrokenPipeError('Output stream closed')
        report = run_workload(IncidentWorkload(self.root), backend=backend,
                              limits=WorkspaceBudget(max_rounds=1),
                              resource_planner=ResourcePlanner('adaptive'), progress=broken_output)
        self.assertEqual(report['reason'], 'round_limit_reached')
        self.assertEqual(len(backend.payloads), 1)
        self.assertTrue(report['cleanup']['verified'])

    def test_real_three_stage_diagnostics_expand_data_and_read_persistent_artifacts(self):
        with patch.dict('sys.modules', {'archil': None, 'demo.financial.strategies.llm_client': None}):
            report, backend = self.run_incident()
        self.assertEqual(report['status'], 'completed')
        self.assertTrue(report['diagnostic_verified'])
        self.assertTrue(report['source_unchanged'])
        self.assertEqual([stage['phase'] for stage in report['stages']], ['inspect', 'diagnose', 'reproduce'])
        self.assertEqual([len(payload['files']) for payload in backend.payloads], [1, 3, 4])
        self.assertEqual([stage['resource_plan']['profile']['vcpu'] for stage in report['stages']], [1, 1, 2])
        self.assertEqual(report['findings']['timeouts_before'], [10, 10])
        self.assertEqual(report['findings']['timeouts_after'], [0, 0])
        self.assertEqual(report['persistent_artifacts_verified'], ['incident-diagnose.json', 'incident-inspect.json'])
        self.assertEqual(backend.payloads[1]['prior_artifacts'],
                         {'incident-inspect.json': report['stages'][0]['observation']['artifact']['sha256']})
        self.assertNotIn('private-customer-canary', json.dumps(backend.payloads))
        self.assertNotIn(CUSTOMERS, report['scope'])
        self.assertNotIn('llm_calls', report)
        self.assertFalse(report['customer_resources_provisioned'])
        self.assertFalse(report['findings']['production_fix_applied'])

    def test_healthy_logs_finish_without_requesting_source_or_compute(self):
        root = Path(self.directory.name) / 'healthy'
        seed_incident(root, healthy=True)
        self.root = root
        report, backend = self.run_incident()
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['reason'], 'no_timeout_observed')
        self.assertEqual(len(backend.payloads), 1)
        self.assertEqual(report['scope'], [LOGS])
        self.assertFalse(report['diagnostic_verified'])
        self.assertIsNone(report['investigation_complete'])

    def test_single_trial_keeps_all_profiles_small(self):
        path = self.root / DIAGNOSTIC
        spec = json.loads(path.read_text())
        spec['parallel_trials'] = 1
        path.write_text(json.dumps(spec))
        report, _ = self.run_incident(resource_limits=ResourceLimits(max_vcpu=1))
        self.assertEqual(report['status'], 'completed')
        self.assertEqual([stage['resource_plan']['profile']['vcpu'] for stage in report['stages']], [1, 1, 1])
        self.assertEqual(report['findings']['timeouts_before'], [10])

    def test_resource_cap_denies_reproduction_before_next_scope_commit(self):
        report, backend = self.run_incident(resource_limits=ResourceLimits(max_vcpu=1))
        self.assertEqual(report['reason'], 'resource_profile_limit_reached')
        self.assertEqual(len(backend.payloads), 2)
        self.assertNotIn(DIAGNOSTIC, report['scope'])
        self.assertFalse(report['policy_events'][-1]['approved'])

    def test_resource_count_and_round_limits_block_file_expansion(self):
        for limits, reason, calls in ((WorkspaceBudget(max_resources=2), 'resource_count_limit_reached', 1),
                                      (WorkspaceBudget(max_rounds=2), 'round_limit_reached', 2),
                                      (WorkspaceBudget(max_depth=0), 'depth_limit_reached', 1)):
            with self.subTest(reason=reason):
                report, backend = self.run_incident(limits=limits)
                self.assertEqual(report['reason'], reason)
                self.assertEqual(len(backend.payloads), calls)
                self.assertNotIn(DIAGNOSTIC, report['scope'])

    def test_initial_payload_denial_never_dispatches(self):
        report, backend = self.run_incident(limits=WorkspaceBudget(max_payload_bytes=1))
        self.assertEqual(report['reason'], 'payload_limit_reached')
        self.assertEqual(backend.payloads, [])

    def test_customer_path_traversal_and_hidden_file_requests_are_denied(self):
        class Malicious(IncidentStrategy):
            resource = CUSTOMERS
            def decide(self, observation):
                return {'action': 'request_resources', 'resources': [self.resource],
                        'evidence': observation['error_log_ids'], 'reason': 'Test unauthorized request'}
        for name in (CUSTOMERS, '../customers/records.json', '/etc/passwd', 'config/private.json'):
            with self.subTest(name=name):
                strategy = Malicious()
                strategy.resource = name
                report, backend = self.run_incident(strategy=strategy)
                self.assertEqual(report['reason'], 'file_not_authorized')
                self.assertEqual(report['scope'], [LOGS])
                self.assertEqual(len(backend.payloads), 1)

    def test_missing_grant_and_fabricated_evidence_do_not_export(self):
        report, backend = self.run_incident(policy=FilePolicy(frozenset({LOGS})))
        self.assertEqual(report['reason'], 'file_not_authorized')
        self.assertEqual(len(backend.payloads), 1)
        class Fabricated(IncidentStrategy):
            def decide(self, observation):
                action = super().decide(observation)
                action['evidence'] = ['log-hidden']
                return action
        report, backend = self.run_incident(strategy=Fabricated())
        self.assertEqual(report['reason'], 'evidence_does_not_support_file_request')
        self.assertEqual(len(backend.payloads), 1)

    def test_source_symlinks_are_rejected(self):
        (self.root / SOURCE).unlink()
        (self.root / SOURCE).symlink_to(self.root / CUSTOMERS)
        report, backend = self.run_incident()
        self.assertEqual(report['reason'], 'source_symlink_rejected')
        self.assertEqual(backend.payloads, [])

    def test_unregistered_source_is_never_executed(self):
        (self.root / SOURCE).write_text("raise RuntimeError('untrusted code')")
        report, backend = self.run_incident()
        self.assertEqual(report['status'], 'execution_failed')
        self.assertEqual(len(backend.payloads), 2)
        self.assertFalse(report['diagnostic_verified'])

    def test_missing_persistent_artifact_fails_in_next_process(self):
        report, backend = self.run_incident(backend=RecordingBackend(remove_prior=True))
        self.assertEqual(report['reason'], 'worker_process_failed')
        self.assertEqual(len(backend.payloads), 2)
        self.assertFalse(report['diagnostic_verified'])

    def test_tampered_result_and_artifact_digest_are_rejected(self):
        for field, value in (('error_log_ids', []), ('artifact', {'key': 'incident-inspect.json', 'sha256': '0' * 64})):
            def change(observation):
                observation[field] = value
                return observation
            with self.subTest(field=field):
                report, backend = self.run_incident(backend=RecordingBackend(change))
                self.assertEqual(report['reason'], 'incident_evidence_mismatch')
                self.assertEqual(len(backend.payloads), 1)

    def test_false_diagnostic_totals_fail_even_with_recomputed_artifact_hash(self):
        import hashlib
        def tamper(observation):
            if observation['stage'] == 'reproduce':
                observation['trials'][0]['before']['timeouts'] = 0
                base = {key: value for key, value in observation.items() if key != 'artifact'}
                observation['artifact']['sha256'] = hashlib.sha256(json.dumps(base, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            return observation
        report, _ = self.run_incident(backend=RecordingBackend(tamper))
        self.assertEqual(report['reason'], 'incident_evidence_mismatch')
        self.assertFalse(report['diagnostic_verified'])

    def test_strategy_cannot_finish_before_diagnostic_or_emit_code(self):
        class Premature(IncidentStrategy):
            def decide(self, observation):
                return {'action': 'finish', 'reason': 'Done'}
        report, backend = self.run_incident(strategy=Premature())
        self.assertEqual(report['reason'], 'incident_premature_finish')
        self.assertEqual(len(backend.payloads), 1)
        class Shell(IncidentStrategy):
            def decide(self, observation):
                return {'action': 'shell', 'command': 'echo forbidden'}
        report, _ = self.run_incident(strategy=Shell())
        self.assertEqual(report['status'], 'invalid_action')

    def test_unregistered_cpu_spec_is_denied_before_export(self):
        path = self.root / DIAGNOSTIC
        spec = json.loads(path.read_text())
        spec['parallel_trials'] = 1000
        path.write_text(json.dumps(spec))
        report, backend = self.run_incident()
        self.assertEqual(report['reason'], 'unregistered_diagnostic_workload')
        self.assertEqual(len(backend.payloads), 2)
        self.assertNotIn(DIAGNOSTIC, report['scope'])

    def test_unknown_worker_and_backend_mismatch_are_rejected(self):
        with self.assertRaises(ValueError):
            LocalBackend(worker='../worker.py')
        report, _ = self.run_incident(backend=LocalBackend())
        self.assertEqual(report['reason'], 'backend_worker_mismatch')

    def test_cli_rejects_llm_and_financial_flags_in_incident_mode(self):
        import io
        from contextlib import redirect_stderr
        for options in (['--agent', 'llm'], ['--rows', '1000'], ['--verification', 'targeted'], ['--request', 'anything']):
            with self.subTest(options=options), redirect_stderr(io.StringIO()), patch('demo.run.execute') as execute:
                with self.assertRaises(SystemExit) as error:
                    main(['--workload', 'incident', *options])
                self.assertEqual(error.exception.code, 2)
                execute.assert_not_called()


class TestIncidentBackendContracts(unittest.TestCase):
    def test_archil_adapter_uploads_registered_worker_and_preserves_artifacts_between_processes(self):
        class Missing(Exception):
            status = 404

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote = root / 'fake-disk'
            remote.mkdir()
            source = seed_incident(root / 'enterprise')
            network = object()
            calls = []
            creations = []
            class Disk:
                id = 'offline-owned'
                deleted = False
                def put_object(self, name, content):
                    (remote / name).write_bytes(content)
                def get_object(self, name):
                    return (remote / name).read_bytes()
                def delete(self):
                    self.deleted = True
                def exec(self, command, **options):
                    import shlex
                    tokens = shlex.split(command)
                    execution_id = tokens[tokens.index('--execution-id') + 1]
                    calls.append((execution_id, options))
                    result = subprocess.run([sys.executable, str(remote / 'worker.py'), str(remote / 'data.json'),
                                             '--observe', '--execution-id', execution_id],
                                            env={'PATH': os.environ.get('PATH', '')}, capture_output=True, timeout=20)
                    return SimpleNamespace(wait=lambda: SimpleNamespace(exit_code=result.returncode), kill=lambda: None)
            disk = Disk()
            def create(**kwargs):
                creations.append(kwargs)
                return SimpleNamespace(disk=disk)
            def get(disk_id):
                if disk.deleted:
                    raise Missing()
                return disk
            client = SimpleNamespace(disks=SimpleNamespace(create=create, get=get))
            class Backend:
                worker = 'incident'
                mode = 'offline Archil contract mock'
                profile = None
                work = root / 'controller'
                inventory = root / 'inventory.json'
                def configure_resources(self, profile):
                    self.profile = profile
                    return {'requested_profile': profile.as_dict(), 'application': 'offline_mock'}
                def job(self, operation, timeout):
                    return {'operation': operation, 'work': str(self.work), 'inventory': str(self.inventory),
                            'deadline': time.monotonic() + timeout, 'timeout_seconds': timeout,
                            'worker': 'incident', 'compute_only': True, 'compute_profile': self.profile.as_dict()}
                def run(self, payload, timeout):
                    self.work.mkdir(exist_ok=True)
                    (self.work / 'data.json').write_bytes(payload)
                    execute_job(self.job('run', timeout), client, network)
                    return (self.work / 'result.json').read_bytes()
                def close(self):
                    execute_job(self.job('cleanup', 10), client, network)
                    return {'verified': disk.deleted, 'status': 'deleted_verified_404'}
            backend = Backend()
            write_private(backend.inventory, {'name': 'offline-incident', 'status': 'not_created'})
            report = run_workload(IncidentWorkload(source), backend=backend, resource_planner=ResourcePlanner('adaptive'))
            self.assertEqual(report['status'], 'completed', report['reason'])
            self.assertEqual(len(creations), 1)
            self.assertEqual(len({execution_id for execution_id, options in calls}), 3)
            self.assertEqual([options['vcpu_count'] for execution_id, options in calls], [1, 1, 2])
            self.assertTrue(all(options['network'] is network for execution_id, options in calls))
            self.assertTrue(all(options['timeout_seconds'] > 0 for execution_id, options in calls))
            self.assertEqual(len(report['persistent_artifacts_verified']), 2)
            self.assertTrue(report['cleanup']['verified'])
            self.assertNotIn('private-customer-canary', (remote / 'data.json').read_text())
            inventory = json.loads(backend.inventory.read_text())
            self.assertTrue(all(item['worker'] == 'incident' and item['status'] == 'result_validated'
                                for item in inventory['executions']))

    @unittest.skipUnless(os.name == 'posix', 'Process-group cleanup is a POSIX contract')
    def test_timeout_kills_incident_worker_process_group(self):
        import signal
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            program = root / 'demo/incident/worker.py'
            program.parent.mkdir(parents=True)
            program.write_text('import time\ntime.sleep(60)\n')
            backend = LocalBackend(worker='incident')
            self.addCleanup(backend.close)
            with patch('microscope.backends.local.ROOT', root), patch('os.killpg', wraps=os.killpg) as kill:
                with self.assertRaises(BackendTimeout):
                    backend.run(b'{}', 0.2)
                self.assertEqual(kill.call_args.args[1], signal.SIGKILL)


if __name__ == '__main__':
    unittest.main()
