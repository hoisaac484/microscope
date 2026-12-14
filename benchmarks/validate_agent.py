"""Opt-in real LLM validation: local first, then the same fixture on Archil.

At most one planning call plus five decisions per LLM run. No automatic retries.
The repeated-small fixture is synthetic; model quality is reported, not assumed.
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

from demo.strategies.llm_client import load_llm_settings
from .cloud_test_support import ROOT, load_sdk, metadata, save_report, source_hashes

OBJECTIVE = ('Investigate account 1024 for repeated small outgoing payments that aggregate '
             'to substantial amounts, then follow their downstream movement. '
             'Finish when the observed downstream movement has been investigated.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', help='New evidence path; existing files cannot be overwritten')
    parser.add_argument('--local-only', action='store_true', help='Skip Archil execution')
    parser.add_argument('--verification', choices=('strict', 'targeted'), default='strict',
                        help='Local observation verification mode')
    parser.add_argument('--cloud-verification', choices=('strict', 'targeted'),
                        help='Cloud mode override (defaults to --verification)')
    args = parser.parse_args()
    load_llm_settings()
    if not args.local_only:
        load_sdk()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/runs' / f'agent-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    if args.local_only:
        evidence = {'experiment': 'Phase 3.3 / 3.4 real LLM validation',
                    'started_at_utc': datetime.now(timezone.utc).isoformat(),
                    'local_python': sys.version.split()[0], 'archil_sdk': None,
                    'code_sha256': source_hashes(), 'samples': []}
    else:
        evidence = metadata('Phase 3.3 / 3.4 real LLM validation')
    evidence.update(status='running', limitations=[
        'One synthetic fixture per mode; this is not a comparative quality benchmark.',
        'Actual billed costs and remote cancellation behavior are not measured.',
        'Model actions and account coverage can vary between runs.',
    ])
    evidence['requested_verification'] = {'local': args.verification,
                                          'cloud': args.cloud_verification or args.verification}
    private = ROOT / '.venv' / ('agent-validation-' + run_id)
    private.mkdir(mode=0o700, parents=True)
    modes = [('deterministic_local', 'deterministic', False), ('llm_local', 'llm', False)]
    if not args.local_only:
        modes.append(('llm_cloud', 'llm', True))
    try:
        for name, agent, cloud in modes:
            print('Running: ' + name, flush=True)
            report_path = private / (name + '.json')
            request = OBJECTIVE if agent == 'llm' else 'investigate customer 1024'
            verification = (args.cloud_verification or args.verification) if cloud else args.verification
            command = [sys.executable, '-m', 'demo.run', '--agent', agent,
                       '--resource-policy', 'fixed', '--verification', verification,
                       '--scenario', 'repeated-small', '--request', request, '--out', str(report_path)]
            if cloud:
                command.append('--cloud')
            before = set((ROOT / '.venv').glob('phase3-resources-*.json'))
            started = time.perf_counter()
            process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            log = process.stdout + process.stderr
            for setting in ('OPENAI_API_KEY', 'ARCHIL_API_KEY'):
                secret = os.environ.get(setting)
                if secret:
                    log = log.replace(secret, '[REDACTED]')
            log_path = private / (name + '.log')
            log_path.write_text(log)
            log_path.chmod(0o600)
            sample = {'mode': name, 'wall_s': time.perf_counter() - started,
                      'requested_verification': verification,
                      'exit_code': process.returncode}
            evidence['samples'].append(sample)
            if not report_path.exists():
                raise RuntimeError('CLI did not produce a report')
            report = json.loads(report_path.read_text())
            sample['report'] = report
            sample['checks'] = {
                'completed': report['status'] == 'completed' and process.returncode == 0,
                'baseline_match': report['baseline_match'] is True,
                'source_unchanged': report['source_unchanged'] is True,
                'cleanup': report['cleanup']['verified'] is True,
                'agent': report['agent'] == agent,
                'verification_mode': report['verification_mode'] == verification,
                'stage_verification': all(stage.get('verification', {}).get('mode') == verification
                                          and stage['verification']['status'] == 'passed'
                                          for stage in report['stages']),
                'numerical_verified': report['numerical_verified'] is True,
                'investigation_not_inferred': report['investigation_complete'] is None,
                'finish_disclosure': (
                    type(report.get('finish', {}).get('reason')) is str
                    and bool(report['finish']['reason'].strip())
                    and report['unreported_visible_leads'] == report['finish']['unreported_visible_leads']
                    and report['disclosure_complete'] == (not report['unreported_visible_leads'])
                    and report['finish']['explanation_evaluated'] is False),
            }
            if agent == 'llm':
                calls = report.get('llm_calls', [])
                sample['checks']['real_model_calls'] = (
                    len(calls) == len(report['stages']) + 1
                    and all(call['status'] == 'completed' for call in calls))
                # Coverage is an observation, not an assumed advantage or pass condition.
                sample['discovered_downstream_accounts'] = sorted(set(report['scope']) - {1024})
            if cloud:
                new = set((ROOT / '.venv').glob('phase3-resources-*.json')) - before
                if len(new) != 1:
                    raise RuntimeError('Expected one owned task inventory')
                inventory = json.loads(new.pop().read_text())
                executions = inventory.get('executions', [])
                sample['backend_evidence'] = {
                    'cleanup_status': inventory['status'],
                    'executions': [{key: e.get(key) for key in ('records', 'status', 'exit_code')}
                                   for e in executions],
                }
                sample['checks']['cloud_execution_and_deletion'] = (
                    inventory['status'] == 'deleted_verified_404'
                    and len(executions) == len(report['stages'])
                    and all(e['status'] == 'result_validated' and e['exit_code'] == 0 for e in executions))
            save_report(output, evidence)
            if not all(sample['checks'].values()):
                raise RuntimeError('Scenario failed: ' + name)
            print(f"{name}: {report['status']}; scope={report['scope']}; cleanup=verified", flush=True)
        evidence['status'] = 'passed'
    except Exception as error:
        evidence.update(status='failed', error=type(error).__name__)
        print('Validation failed; inspect the saved report. No automatic retry.', flush=True)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Validation: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
