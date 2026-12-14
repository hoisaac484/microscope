"""Offline checks for configuration parsing and relocated source fingerprints."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks.cloud_test_support import source_hashes
from microscope.configuration import load_archil_environment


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
                         'microscope/backends/local.py', 'demo/prompts.py', 'demo/scenarios.py',
                         'tests/probe.py', '.venv/private.py'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('# fixture\n')
            with patch('benchmarks.cloud_test_support.ROOT', root):
                fingerprints = source_hashes()
            self.assertEqual(set(fingerprints), {
                'demo/run.py', 'benchmarks/probe.py', 'microscope/budget.py',
                'microscope/backends/local.py', 'demo/prompts.py', 'demo/scenarios.py', 'tests/probe.py',
            })


if __name__ == '__main__':
    unittest.main()
