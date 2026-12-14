"""Opt-in Phase 3 cloud validation: normal, round-limited, and permission-limited.

Runs six worker executions across three dedicated task disks. The dynamic
backend owns cleanup. Private CLI logs and inventories stay under .venv.
Evidence is saved to a new file; historical Phase 2 reports are not overwritten.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .cloud_test_support import ROOT, load_sdk, metadata, save_report

CASES = (
    ('normal', [], 'completed', 'worker_finished', 0, [21, 41, 61], [1024, 2088, 3000]),
    ('round_limit', ['--max-rounds', '1'], 'budget_exceeded', 'round_limit_reached', 1, [21], [1024]),
    ('permission_limit', ['--allowed-accounts', '1024,2088'], 'policy_denied',
     'account_not_authorized', 1, [21, 41], [1024, 2088]),
)


def validate_case(sample, expected_status, expected_reason, expected_exit, records, scope):
    """Check both controller reports and actual backend upload/exec inventory."""
    report = sample['report']
    executions = sample['backend_evidence']['executions']
    checks = {
        'exit_code': sample['exit_code'] == expected_exit,
        'status': report['status'] == expected_status,
        'reason': report['reason'] == expected_reason,
        'verification_mode': report['verification_mode'] == 'strict',
        'records': [stage['records'] for stage in report['stages']] == records,
        'scope': report['scope'] == scope,
        'source_integrity': report['source_unchanged'] is True,
        'cleanup': report['cleanup']['verified'] is True
                   and sample['backend_evidence']['cleanup_status'] == 'deleted_verified_404',
        'uploads': [execution['records'] for execution in executions] == records,
        'fresh_results': len(executions) == len(records)
                         and all(execution['status'] == 'result_validated' for execution in executions)
                         and all(execution['exit_code'] == 0 for execution in executions)
                         and sample['backend_evidence']['unique_result_count'] == len(records),
        'byte_accounting': sum(execution['payload_bytes'] for execution in executions)
                           == report['budget']['payload_bytes_used'],
    }
    if expected_status == 'completed':
        checks['independent_baseline'] = report['baseline_match'] is True
    else:
        checks['denial_logged'] = report['policy_events'][-1]['approved'] is False
        checks['denial_reason'] = report['policy_events'][-1]['reason'] == expected_reason
    sample['checks'] = checks
    if not all(checks.values()):
        raise RuntimeError('Scenario checks failed: ' + ', '.join(name for name, ok in checks.items() if not ok))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', help='New redacted evidence path; must not already exist')
    args = parser.parse_args()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/runs' / f'dynamic-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    load_sdk()
    evidence = metadata('Phase 3 dynamic cloud validation')
    evidence['status'] = 'running'
    evidence['limitations'] = [
        'Six functional worker executions, not a repeated latency benchmark.',
        'Remote cancellation after a controller timeout is not tested by these scenarios.',
        'Actual billed usage and cost were not retrieved.',
        'Earlier retained demo disks are outside this run and remain untouched.',
    ]
    private = ROOT / '.venv' / f'dynamic-validation-{run_id}'
    private.mkdir(mode=0o700)
    secret = os.environ['ARCHIL_API_KEY']
    try:
        for label, options, expected_status, reason, exit_code, records, scope in CASES:
            print(f'Running dynamic cloud scenario: {label}', flush=True)
            report_path = private / f'{label}.json'
            command = [sys.executable, '-m', 'demo.run', '--cloud',
                       '--agent', 'deterministic', '--resource-policy', 'fixed', '--verification', 'strict',
                       '--rows', '100000', '--out', str(report_path), *options]
            sample = {'scenario': label, 'cli_options': options, 'status': 'running'}
            evidence['samples'].append(sample)
            existing = set((ROOT / '.venv').glob('phase3-resources-*.json'))
            started = time.perf_counter()
            process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            sample['wall_s'] = time.perf_counter() - started
            sample['exit_code'] = process.returncode
            log = private / f'{label}.log'
            log.write_text((process.stdout + process.stderr).replace(secret, '[REDACTED]'))
            log.chmod(0o600)
            inventories = set((ROOT / '.venv').glob('phase3-resources-*.json')) - existing
            if report_path.exists():
                sample['report'] = json.loads(report_path.read_text())
            if len(inventories) != 1:
                raise RuntimeError('Expected exactly one private inventory for this CLI execution')
            inventory = json.loads(inventories.pop().read_text())
            executions = inventory.get('executions', [])
            sample['backend_evidence'] = {
                'cleanup_status': inventory['status'],
                'unique_result_count': len({entry['result_key'] for entry in executions}),
                'executions': [{key: entry.get(key) for key in
                                ('records', 'payload_bytes', 'status', 'exit_code')}
                               for entry in executions],
            }
            validate_case(sample, expected_status, reason, exit_code, records, scope)
            sample['status'] = 'passed'
            print(f"{label}: {expected_status}; rounds={len(records)}; cleanup=verified", flush=True)
            save_report(output, evidence)
        evidence['status'] = 'passed'
        evidence['worker_executions'] = sum(len(sample['backend_evidence']['executions'])
                                            for sample in evidence['samples'])
        evidence['disks_deleted_verified'] = len(evidence['samples'])
    except Exception as error:
        evidence['status'] = 'failed'
        evidence['error'] = str(error)
        if evidence['samples']:
            evidence['samples'][-1]['status'] = 'failed'
        print(f'Validation failed: {type(error).__name__}; inspect saved evidence.', flush=True)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Validation: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
