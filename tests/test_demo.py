"""Release entry points, optional credentials, and truthful historical replay."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from demo.run import ROOT, main
from microscope.backends.local import LocalBackend
from microscope.policy import InvalidAction
from microscope.protocol import strict_json
from test_agents import finish
from test_agents import ScriptedClient, ready_plan


class TestDemoCLI(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name) / 'result.json'

    def invoke(self, *options):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main([*options, '--out', str(self.output)])
        return code, json.loads(self.output.read_text())

    def test_incident_cli_streams_progress_and_quiet_preserves_report(self):
        for quiet in (False, True):
            output = io.StringIO()
            args = ['--workload', 'incident', '--out', str(self.output)]
            with self.subTest(quiet=quiet), redirect_stdout(output):
                code = main(args + (['--quiet'] if quiet else []))
            report = json.loads(self.output.read_text())
            self.assertEqual(code, 0)
            self.assertTrue(report['diagnostic_verified'])
            self.assertTrue(report['cleanup']['verified'])
            self.assertIn('Report:', output.getvalue())
            if quiet:
                self.assertNotIn('[Stage', output.getvalue())
            else:
                self.assertIn('[Stage 1] Inspect application logs', output.getvalue())
                self.assertIn('[Stage 3] Reproduce failure', output.getvalue())
                self.assertIn('10 timeouts before -> 0', output.getvalue())
                self.assertIn('not enforced locally', output.getvalue())
                self.assertIn('[Cleanup] Verified:', output.getvalue())
                self.assertLess(output.getvalue().index('Running local worker'),
                                output.getvalue().index('Verification passed'))
            self.assertNotIn('private-customer-canary', output.getvalue())

    def test_default_aggregate_local_needs_neither_keys_nor_optional_modules(self):
        with patch.dict('sys.modules', {'archil': None, 'demo.financial.strategies.llm_client': None}), \
             patch('microscope.configuration.load_settings', side_effect=AssertionError('unexpected configuration load')):
            code, report = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(report['agent'], 'aggregate')
        self.assertEqual(report['execution_environment'], 'local_simulation')
        self.assertEqual(report['verification_mode'], 'strict')
        self.assertEqual(report['resource_planning']['mode'], 'adaptive')
        self.assertEqual(report['scope'], [1024, 2088, 3000])
        self.assertTrue(report['baseline_match'])
        self.assertTrue(report['source_unchanged'])
        self.assertTrue(report['cleanup']['verified'])
        self.assertNotIn('llm_calls', report)

    def test_incident_and_infrastructure_import_without_financial_application(self):
        script = '''
import importlib.abc
import sys
class BlockFinancial(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'demo.financial' or fullname.startswith('demo.financial.'):
            raise AssertionError('Unexpected financial dependency: ' + fullname)
sys.meta_path.insert(0, BlockFinancial())
import microscope.orchestrator
import microscope.protocol
import demo.incident.workload
import demo.incident.run
'''
        result = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_shared_json_parser_rejects_ambiguous_or_oversized_input(self):
        self.assertEqual(strict_json(b'{"ok":true}'), {'ok': True})
        for value in (b'{"ok":1,"ok":2}', b'{"n":NaN}', b'{"n":Infinity}',
                      b'x' * (64 * 1024 + 1), b'\xff', '{"ok":true}'):
            with self.subTest(value_type=type(value).__name__), self.assertRaises(InvalidAction):
                strict_json(value)

    def test_cloud_selection_is_independent_of_model_configuration(self):
        with patch.dict('sys.modules', {'demo.financial.strategies.llm_client': None}), \
             patch('microscope.configuration.load_archil_environment') as configure, \
             patch('microscope.backends.archil.ArchilBackend', side_effect=lambda **kw: LocalBackend(**kw)):
            code, report = self.invoke('--cloud', '--scenario', 'repeated-small')
        configure.assert_called_once_with()
        self.assertEqual(code, 0)
        self.assertEqual(report['agent'], 'aggregate')
        self.assertEqual(report['verification_mode'], 'targeted')
        self.assertEqual(report['execution_environment'], 'archil_cloud')
        self.assertNotIn('llm_calls', report)

    def test_cloud_missing_key_fails_before_backend_creation(self):
        with patch.dict(os.environ, {'ARCHIL_API_KEY': ''}), \
             patch('microscope.configuration.ROOT', Path(self.directory.name)), \
             patch('microscope.backends.archil.ArchilBackend') as backend:
            with self.assertRaises(SystemExit) as error:
                self.invoke('--cloud')
        self.assertEqual(error.exception.code, 2)
        backend.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_llm_configuration_is_only_loaded_on_opt_in(self):
        client = ScriptedClient([{'plan': ready_plan()}, finish])
        with patch('demo.financial.strategies.llm_client.load_llm_settings', return_value={}) as configure, \
             patch('demo.financial.strategies.llm_client.LLMClient', return_value=client):
            code, report = self.invoke('--agent', 'llm', '--scenario', 'simple')
        configure.assert_called_once_with()
        self.assertEqual(code, 0)
        self.assertEqual(report['agent'], 'llm')
        self.assertEqual(len(report['llm_calls']), 2)
        self.assertTrue(report['llm_calls'][0]['validation']['accepted'])

    def test_missing_llm_key_fails_without_worker_or_fallback(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': '', 'OPENAI_MODEL': ''}), \
             patch('microscope.configuration.ROOT', Path(self.directory.name)), \
             patch.object(LocalBackend, 'run') as run:
            with self.assertRaises(SystemExit) as error:
                self.invoke('--agent', 'llm')
        self.assertEqual(error.exception.code, 2)
        run.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unsupported_llm_plan_does_not_become_rule_based_execution(self):
        client = ScriptedClient([{'plan': {**ready_plan(), 'status': 'unsupported', 'target': None}}])
        with patch('demo.financial.strategies.llm_client.load_llm_settings', return_value={}), \
             patch('demo.financial.strategies.llm_client.LLMClient', return_value=client):
            code, report = self.invoke('--agent', 'llm', '--scenario', 'simple')
        self.assertEqual(code, 1)
        self.assertEqual(report['status'], 'escalated')
        self.assertEqual(report['agent'], 'llm')
        self.assertEqual(report['stages'], [])
        self.assertTrue(report['cleanup']['verified'])

    def test_replay_reads_exact_historical_evidence_without_credentials_or_execution(self):
        with patch('demo.run.execute', side_effect=AssertionError('replay executed a task')), \
             patch('microscope.configuration.load_settings', side_effect=AssertionError('replay loaded credentials')):
            code, report = self.invoke('--replay', 'release-validation')
        self.assertEqual(code, 0)
        self.assertFalse(report['executed'])
        self.assertEqual(report['mode'], 'historical replay')
        original = json.loads((ROOT / 'benchmarks/results/release-validation.json').read_text())
        self.assertEqual(report['recorded_evidence'], original)
        self.assertIn('recorded_in_commit', report['provenance'])

    def test_replay_rejects_invented_execution_settings(self):
        for options in (('--cloud',), ('--agent', 'aggregate'), ('--rows', '1000'),
                        ('--verification', 'targeted'), ('--resource-policy', 'adaptive')):
            with self.subTest(options=options), self.assertRaises(SystemExit) as error:
                self.invoke('--replay', 'release-validation', *options)
            self.assertEqual(error.exception.code, 2)

    def test_archived_replay_choices_are_rejected_without_execution(self):
        for name in ('dynamic-cloud', 'agent-cloud', 'adaptive-cloud'):
            with self.subTest(name=name), patch('demo.run.execute') as execute:
                with self.assertRaises(SystemExit) as error:
                    self.invoke('--replay', name)
                self.assertEqual(error.exception.code, 2)
            execute.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_release_replay_selects_exact_cloud_sample_by_default_or_explicit_name(self):
        original = json.loads((ROOT / 'benchmarks/results/release-validation.json').read_text())
        selected = next(sample for sample in original['samples'] if sample['case'] == 'default_aggregate_cloud')
        for options in (('--replay',), ('--replay', 'release-validation')):
            with self.subTest(options=options), \
                 patch('demo.run.execute', side_effect=AssertionError('replay executed a task')), \
                 patch('microscope.configuration.load_settings', side_effect=AssertionError('replay loaded credentials')):
                code, report = self.invoke(*options)
            self.assertEqual(code, 0)
            self.assertFalse(report['executed'])
            self.assertEqual(report['mode'], 'historical replay')
            self.assertEqual(report['recorded_evidence'], original)
            self.assertEqual(report['selected_sample'], selected)
            self.assertEqual(report['selected_sample']['report']['agent'], 'aggregate')
            self.assertEqual(report['selected_sample']['report']['verification_mode'], 'targeted')

    def test_release_replay_rejects_missing_or_ambiguous_sample(self):
        import hashlib
        directory = Path(self.directory.name) / 'benchmarks/results'
        directory.mkdir(parents=True)
        for samples in ([], [{'case': 'default_aggregate_cloud'}] * 2):
            content = json.dumps({'samples': samples}).encode()
            (directory / 'release-validation.json').write_bytes(content)
            (directory / 'index.json').write_text(json.dumps({'artifacts': {'release-validation.json': {
                'sha256': hashlib.sha256(content).hexdigest()}}}))
            with self.subTest(samples=samples), patch('demo.run.ROOT', Path(self.directory.name)), \
                 patch('demo.run.execute') as execute:
                with self.assertRaisesRegex(ValueError, 'exactly one aggregate cloud sample'):
                    self.invoke('--replay')
            execute.assert_not_called()
            self.assertFalse(self.output.exists())

    def test_replay_rejects_modified_historical_bytes(self):
        directory = Path(self.directory.name) / 'benchmarks/results'
        directory.mkdir(parents=True)
        catalog = json.loads((ROOT / 'benchmarks/results/index.json').read_text())
        (directory / 'index.json').write_text(json.dumps(catalog))
        (directory / 'release-validation.json').write_text('{"fabricated": true}')
        with patch('demo.run.ROOT', Path(self.directory.name)), patch('demo.run.execute') as execute:
            with self.assertRaisesRegex(ValueError, 'provenance checksum'):
                self.invoke('--replay', 'release-validation')
        execute.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_outputs_cannot_overwrite_curated_evidence(self):
        with patch('demo.run.execute') as execute, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                main(['--out', str(ROOT / 'benchmarks/results/source-sizes.json')])
        self.assertEqual(error.exception.code, 2)
        execute.assert_not_called()

    def test_rule_based_request_and_rows_are_validated_before_execution(self):
        for options in (('--rows', '-1'), ('--rows', '1', '--scenario', 'simple'),
                        ('--request', 'delete all records')):
            with self.subTest(options=options), patch.object(LocalBackend, 'run') as run:
                with self.assertRaises(SystemExit) as error:
                    self.invoke(*options)
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()

    def test_explicit_historical_strategy_and_verification_overrides_remain_available(self):
        code, report = self.invoke('--agent', 'deterministic', '--scenario', 'repeated-small',
                                   '--verification', 'targeted', '--resource-policy', 'fixed')
        self.assertEqual(code, 0)
        self.assertEqual(report['scope'], [1024])
        self.assertEqual(report['verification_mode'], 'targeted')
        self.assertEqual(report['resource_planning']['mode'], 'fixed')


if __name__ == '__main__':
    unittest.main()
