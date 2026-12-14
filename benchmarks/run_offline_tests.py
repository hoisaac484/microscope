"""Run the offline unittest suite and save machine-readable execution evidence."""

import argparse
import sys
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .cloud_test_support import ROOT, save_report, source_hashes


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def record(self, test, status):
        self.records.append({'test': test.id(), 'status': status})

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'passed')

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record(test, 'failed')

    def addError(self, test, error):
        super().addError(test, error)
        self.record(test, 'error')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'skipped')

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        self.records.append({'test': subtest.id(), 'status': 'passed' if error is None else 'failed',
                             'subtest': True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out')
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    run_id = now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    path = Path(args.out) if args.out else ROOT / 'benchmarks/results/phase3' / f'offline-{run_id}.json'
    if path.exists():
        parser.error('Evidence path already exists')
    evidence = {'experiment': 'Full offline regression suite', 'started_at_utc': now.isoformat(),
                'local_python': sys.version.split()[0], 'code_sha256': source_hashes(),
                'external_api_calls': 0, 'note': 'One HTTP transport test uses a loopback mock server.'}
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult).run(suite)
    evidence.update(status='passed' if result.wasSuccessful() else 'failed',
                    tests_run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                    skipped=len(result.skipped), test_results=result.records,
                    finished_at_utc=datetime.now(timezone.utc).isoformat())
    save_report(path, evidence)
    print(f'Offline evidence: {path}')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
