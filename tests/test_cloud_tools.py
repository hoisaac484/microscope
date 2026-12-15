"""Offline checks for credential redaction, resource ownership, and test fixtures."""

import json
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from benchmarks import cloud_test_support as support
from benchmarks.benchmark_resources import make_dataset
from demo.financial.worker import analyze


class TestEvidencePreservation(unittest.TestCase):
    def test_existing_experiment_output_is_rejected_before_loading_cloud(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'historical.json'
            path.write_text('{"original":true}')
            with patch.object(support, 'load_sdk') as load:
                with self.assertRaisesRegex(ValueError, 'cannot be overwritten'):
                    support.run_experiment('test', path, lambda pool, report: None)
            load.assert_not_called()
            self.assertEqual(path.read_text(), '{"original":true}')


class FakeError(Exception):
    def __init__(self, status):
        self.status = status


class FakeDisk:
    def __init__(self, disk_id):
        self.id = disk_id
        self.deleted = False

    def delete(self):
        self.deleted = True


class TestCloudTools(unittest.TestCase):
    def test_public_report_redacts_credentials_and_disk_ids(self):
        with patch.dict(os.environ, {'ARCHIL_API_KEY': 'secret-test-token'}):
            result = support.redacted({'nested': ['secret-test-token', 'dsk-example123']})
        self.assertEqual(result, {'nested': ['[REDACTED]', '[DISK ID REDACTED]']})

    def test_cleanup_preserves_existing_disk_and_verifies_new_disk_deletion(self):
        existing_disk = FakeDisk('dsk-existing')
        new_disk = FakeDisk('dsk-new')

        def get_disk(disk_id):
            if disk_id == new_disk.id and new_disk.deleted:
                raise FakeError(404)
            return new_disk

        fake_sdk = SimpleNamespace(
            ArchilError=FakeError,
            create_disk=lambda **kwargs: SimpleNamespace(disk=new_disk),
            get_disk=get_disk,
        )
        with tempfile.TemporaryDirectory() as temporary, patch.object(support, 'ROOT', Path(temporary)):
            report = {}
            pool = support.DiskPool(fake_sdk, report)
            pool.create('new-test-disk')
            pool.close()
            self.assertTrue(new_disk.deleted)
            self.assertFalse(existing_disk.deleted)
            self.assertTrue(report['cleanup_verified'])
            self.assertEqual(json.loads(pool.inventory_path.read_text())[0]['status'], 'deleted_verified_404')

    def test_cleanup_does_not_treat_permission_failure_as_deletion(self):
        fake_sdk = SimpleNamespace(
            ArchilError=FakeError,
            create_disk=lambda **kwargs: SimpleNamespace(disk=FakeDisk('dsk-new')),
            get_disk=lambda disk_id: (_ for _ in ()).throw(FakeError(403)),
        )
        with tempfile.TemporaryDirectory() as temporary, patch.object(support, 'ROOT', Path(temporary)):
            report = {}
            pool = support.DiskPool(fake_sdk, report)
            pool.create('new-test-disk')
            pool.close()
            self.assertFalse(report['cleanup_verified'])

    def test_resource_fixture_has_independent_expected_totals(self):
        for records in (1, 2, 5, 100):
            with self.subTest(records=records):
                result = analyze(make_dataset(records), 1024, 2)
                self.assertEqual(result['outgoing_cents'], ((records + 1) // 2) * 150000)
                self.assertEqual(result['downstream_outgoing_cents'], (records // 2) * 140000)

    def test_failed_experiment_still_saves_evidence_and_cleans_up(self):
        disk = FakeDisk('dsk-new')
        fake_sdk = SimpleNamespace(
            ArchilError=FakeError,
            create_disk=lambda **kwargs: SimpleNamespace(disk=disk),
            get_disk=lambda disk_id: (_ for _ in ()).throw(FakeError(404)),
        )

        def fail_after_creation(pool, report):
            pool.create('failed-experiment')
            raise RuntimeError('Intentional test failure')

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'report.json'
            with (patch.object(support, 'ROOT', Path(temporary)),
                  patch.object(support, 'load_sdk', return_value=fake_sdk),
                  patch.object(support, 'metadata', return_value={'samples': []}),
                  redirect_stdout(io.StringIO())):
                exit_code = support.run_experiment('failure-test', output, fail_after_creation)
            report = json.loads(output.read_text())
            self.assertEqual(exit_code, 1)
            self.assertEqual(report['status'], 'failed')
            self.assertTrue(report['cleanup_verified'])
            self.assertTrue(disk.deleted)


if __name__ == '__main__':
    unittest.main()
