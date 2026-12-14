"""Two opt-in live Archil smoke cases for adaptive planning and allocation denial.

The ordinary workload should remain on small. This does not measure hardware
allocation, live profile resizing, performance gains, or actual billed costs.
"""

import argparse
import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agents.llm_client import load_llm_settings
from .cloud_test_support import ROOT, load_sdk, metadata, redacted, save_report


def check_sample(report, inventory, *, limited, exit_code):
    stages = report['stages']
    executions = inventory.get('executions', [])
    resources = report['resource_planning']
    ids = [execution.get('execution_id') for execution in executions]
    checks = {
        'adaptive_policy': resources['mode'] == 'adaptive',
        'agent': report['agent'] == ('deterministic' if limited else 'llm'),
        'targeted_verification': report['verification_mode'] == 'targeted' and bool(stages)
            and all(stage.get('verification', {}).get('status') == 'passed'
                    and stage['verification']['mode'] == 'targeted' for stage in stages),
        'source_unchanged': report['source_unchanged'] is True,
        'cleanup': report['cleanup']['verified'] is True
            and inventory['status'] == 'deleted_verified_404',
        'execution_count': len(stages) == len(executions) == resources['executions_reserved'],
        'remote_results': bool(executions) and all(
            execution['status'] == 'result_validated' and execution['exit_code'] == 0
            for execution in executions),
        'fresh_results': bool(ids) and all(type(value) is str and len(value) == 32 for value in ids)
            and len(set(ids)) == len(ids)
            and all(execution.get('result_key') == f"result-{execution['execution_id']}.json"
                    for execution in executions),
        'profile_forwarded': len(stages) == len(executions) and all(
            stage['resource_plan']['profile'] == execution.get('requested_profile')
            == stage['resource_application']['requested_profile']
            and stage['resource_application']['application'] == 'archil_exec_request'
            and stage['resource_application']['actual_allocation_measured'] is False
            and stage['records'] == execution['records']
            and stage['payload_bytes'] == execution['payload_bytes']
            for stage, execution in zip(stages, executions)),
        'ordinary_workload_stays_small': bool(stages) and all(
            stage['resource_plan']['profile'] == {'name': 'small', 'vcpu': 1, 'memory_mib': 2048}
            for stage in stages),
        'allocation_accounting': resources['allocation_units_used'] == len(executions)
            and resources['allocation_units_used'] <= resources['limits']['max_allocation_units']
            and resources['units_are_billing_records'] is False,
        'investigation_not_inferred': report['investigation_complete'] is None,
    }
    if limited:
        checks.update(
            controlled_stop=(exit_code == 1 and report['status'] == 'budget_exceeded'
                             and report['reason'] == 'allocation_unit_limit_reached'),
            exactly_two_executions=len(executions) == 2,
            no_third_expansion=(report['scope'] == [1024, 2088]
                                and len(report['policy_events']) == 2
                                and report['policy_events'][-1]['account'] == 3000
                                and report['policy_events'][-1]['approved'] is False
                                and report['policy_events'][-1]['reason'] == 'allocation_unit_limit_reached'),
            limit_two=resources['limits']['max_allocation_units'] == 2,
        )
    else:
        calls = report.get('llm_calls', [])
        checks.update(
            completed=exit_code == 0 and report['status'] == 'completed',
            final_sql=report['baseline_match'] is True and report['numerical_verified'] is True,
            finish_recorded=isinstance(report.get('finish', {}).get('reason'), str),
            real_llm=len(calls) == len(stages) + 1 and all(call['status'] == 'completed' for call in calls),
        )
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', help='New evidence path; existing reports cannot be overwritten')
    args = parser.parse_args()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/results/phase3' / f'resource-cloud-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    load_llm_settings()
    load_sdk()
    evidence = metadata('Phase 3.5 adaptive resource cloud smoke')
    evidence.update(status='running', limitations=[
        'Two smoke cases on the ordinary workload; no artificial threshold changes or live resizing claim.',
        'Requested profiles accepted by the API; actual CPU/RAM allocation and memory usage are unmeasured.',
        'Deny-egress configuration unchanged; Phase 2 isolation probes are not rerun.',
        'Allocation units are a Controller planning proxy, not billing records.',
    ])
    private = ROOT / '.venv' / ('resource-validation-' + run_id)
    private.mkdir(mode=0o700, parents=True)
    save_report(output, evidence)
    try:
        for limited in (False, True):
            name = 'allocation_denial' if limited else 'llm_adaptive'
            print('Running: ' + name, flush=True)
            path = private / (name + '.json')
            command = [sys.executable, str(ROOT / 'microscope.py'), '--dynamic', '--cloud',
                       '--agent', 'deterministic' if limited else 'llm',
                       '--verification', 'targeted', '--resource-policy', 'adaptive', '--out', str(path)]
            if limited:
                command += ['--max-allocation-units', '2']
            before = set((ROOT / '.venv').glob('phase3-resources-*.json'))
            started = time.perf_counter()
            process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
            log_path = private / (name + '.log')
            log_path.write_text(redacted(process.stdout + process.stderr))
            log_path.chmod(0o600)
            sample = {'case': name, 'wall_s': time.perf_counter() - started,
                      'exit_code': process.returncode}
            evidence['samples'].append(sample)
            inventories = set((ROOT / '.venv').glob('phase3-resources-*.json')) - before
            if not path.exists() or len(inventories) != 1:
                raise RuntimeError('Expected report and exactly one owned inventory')
            path.chmod(0o600)
            report = json.loads(path.read_text())
            inventory = json.loads(inventories.pop().read_text())
            sample['report'] = report
            sample['backend_evidence'] = {
                'cleanup_status': inventory['status'],
                'executions': [{key: execution.get(key) for key in (
                    'records', 'payload_bytes', 'requested_profile', 'status', 'exit_code')}
                    for execution in inventory.get('executions', [])],
                'unique_result_keys': len({execution.get('result_key') for execution in inventory.get('executions', [])}),
            }
            sample['checks'] = check_sample(report, inventory, limited=limited, exit_code=process.returncode)
            save_report(output, evidence)
            if not all(sample['checks'].values()):
                raise RuntimeError('Smoke checks failed; no automatic retry')
            print(f"{name}: {report['status']}; executions={len(report['stages'])}; cleanup=verified", flush=True)
        evidence['status'] = 'passed'
    except Exception as error:
        evidence.update(status='failed', error=type(error).__name__)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Cloud smoke: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
