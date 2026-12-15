"""Check release entry points and optional integrations without rerunning benchmarks."""

import argparse
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from .cloud_test_support import ROOT, load_sdk, redacted, save_report, source_hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cloud', action='store_true', help='Run one real Archil demo for the selected workload')
    parser.add_argument('--workload', choices=('financial', 'incident'), default='financial')
    parser.add_argument('--llm', action='store_true', help='Run one real optional LLM local demo')
    parser.add_argument('--out', help='New evidence path; existing files cannot be overwritten')
    args = parser.parse_args()
    if args.workload == 'incident' and args.llm:
        parser.error('Incident validation is rule-based; LLM integration is not implemented')
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/runs' / f'release-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    if args.cloud:
        load_sdk()
    if args.llm:
        from demo.financial.strategies.llm_client import load_llm_settings
        load_llm_settings()
    evidence = {'experiment': 'Release entry-point validation', 'status': 'running',
                'started_at_utc': datetime.now(timezone.utc).isoformat(),
                'local_python': sys.version.split()[0], 'code_sha256': source_hashes(),
                'archil_sdk': version('archil') if args.cloud else None,
                'region': os.environ.get('ARCHIL_REGION') if args.cloud else None,
                'billing_records': None, 'samples': [],
                'limitations': ['Single integration checks, not repeated performance or model-quality experiments.',
                                'Replay is historical evidence, not a new cloud execution.',
                                'Local workers are not security sandboxes. Requested cloud sizes are not measured hardware allocations.']}
    private = ROOT / '.venv' / ('release-validation-' + run_id)
    private.mkdir(mode=0o700, parents=True)
    cases = [('default_local', []), ('historical_replay', ['--replay'])]
    if args.workload == 'incident':
        cases = [('incident_local', ['--workload', 'incident'])]
    if args.llm:
        cases.append(('optional_llm_local', ['--agent', 'llm', '--scenario', 'simple',
                      '--request', 'Summarize the outgoing total for account 1024 only; do not investigate counterparties.']))
    if args.cloud:
        cases.append(('incident_cloud', ['--workload', 'incident', '--cloud']) if args.workload == 'incident'
                     else ('default_aggregate_cloud', ['--cloud']))
    save_report(output, evidence)
    try:
        for name, options in cases:
            print('Running: ' + name, flush=True)
            env = os.environ.copy()
            llm = name == 'optional_llm_local'
            cloud = name in ('default_aggregate_cloud', 'incident_cloud')
            incident = name.startswith('incident_')
            if not llm:
                env.update(OPENAI_API_KEY='', OPENAI_MODEL='', OPENAI_BASE_URL='')
            if not cloud:
                env['ARCHIL_API_KEY'] = ''
            path = private / (name + '.json')
            before = set((ROOT / '.venv').glob('phase3-resources-*.json'))
            process = subprocess.run([sys.executable, '-m', 'demo.run', *options, '--out', str(path)],
                                     cwd=ROOT, env=env, capture_output=True, text=True)
            log = private / (name + '.log')
            log.write_text(redacted(process.stdout + process.stderr))
            log.chmod(0o600)
            sample = {'case': name, 'cli_options': options, 'exit_code': process.returncode,
                      'openai_environment_disabled': not llm, 'archil_environment_disabled': not cloud}
            evidence['samples'].append(sample)
            if not path.exists():
                raise RuntimeError('CLI did not write a report')
            path.chmod(0o600)
            report = json.loads(path.read_text())
            sample['report'] = report
            checks = sample['checks'] = {'exit_zero': process.returncode == 0}
            if name == 'historical_replay':
                original = json.loads((ROOT / 'benchmarks/results/release-validation.json').read_text())
                selected = next(item for item in original['samples'] if item['case'] == 'default_aggregate_cloud')
                checks.update(not_executed=report.get('executed') is False,
                              historical_label=report['mode'] == 'historical replay',
                              unchanged_recorded_evidence=report['recorded_evidence'] == original,
                              unchanged_cloud_sample=report.get('selected_sample') == selected)
            elif incident:
                checks.update(completed=report['status'] == 'completed',
                              strategy=report['agent'] == 'incident_rules',
                              verification=report['verification_mode'] == 'diagnostic',
                              diagnostic=report['diagnostic_verified'] is True,
                              failure_reproduced=report['findings']['timeouts_before'] == [10, 10],
                              counterfactual=report['findings']['timeouts_after'] == [0, 0],
                              persistence=report['persistent_artifacts_verified'] == ['incident-diagnose.json', 'incident-inspect.json'],
                              scoped_files=[len(stage['scope']) for stage in report['stages']] == [1, 3, 4],
                              requested_vcpu=[stage['resource_plan']['profile']['vcpu'] for stage in report['stages']] == [1, 1, 2],
                              no_customer_provisioning=report['customer_resources_provisioned'] is False,
                              no_llm_calls='llm_calls' not in report,
                              source=report['source_unchanged'] is True,
                              cleanup=report['cleanup']['verified'] is True,
                              environment=report['execution_environment'] == ('archil_cloud' if cloud else 'local_simulation'))
            else:
                checks.update(completed=report['status'] == 'completed',
                              strategy=report['agent'] == ('llm' if llm else 'aggregate'),
                              verification=report['verification_mode'] == ('targeted' if cloud else 'strict'),
                              adaptive=report['resource_planning']['mode'] == 'adaptive',
                              sql=report['baseline_match'] is True,
                              source=report['source_unchanged'] is True,
                              cleanup=report['cleanup']['verified'] is True,
                              environment=report['execution_environment'] == ('archil_cloud' if cloud else 'local_simulation'))
                if llm:
                    calls = report.get('llm_calls', [])
                    checks['real_model'] = (len(calls) == len(report['stages']) + 1
                                             and all(call['status'] == 'completed' for call in calls))
                else:
                    checks['no_llm_calls'] = 'llm_calls' not in report
                    checks['expected_scope'] = report['scope'] == [1024, 2088, 3000]
            new = set((ROOT / '.venv').glob('phase3-resources-*.json')) - before
            if cloud:
                if len(new) != 1:
                    raise RuntimeError('Expected one owned cloud inventory')
                inventory = json.loads(new.pop().read_text())
                executions = inventory.get('executions', [])
                checks['owned_disk_deleted'] = inventory['status'] == 'deleted_verified_404'
                checks['cloud_results'] = len(executions) == len(report['stages']) == 3 and all(
                    item['status'] == 'result_validated' and item['exit_code'] == 0 for item in executions)
                checks['fresh_results'] = len({item['result_key'] for item in executions}) == len(executions)
                checks['profiles_forwarded'] = len(executions) == len(report['stages']) and all(
                    item['requested_profile'] == stage['resource_plan']['profile']
                    for item, stage in zip(executions, report['stages']))
                sample['backend_evidence'] = {'cleanup_status': inventory['status'],
                    'executions': [{key: item[key] for key in ('records', 'payload_bytes', 'requested_profile', 'status', 'exit_code')}
                                   for item in executions]}
            else:
                checks['no_cloud_inventory'] = not new
            save_report(output, evidence)
            if not all(checks.values()):
                raise RuntimeError('Release validation failed; no automatic retry')
            print(name + ': passed', flush=True)
        evidence['status'] = 'passed'
    except Exception as error:
        evidence.update(status='failed', error=type(error).__name__)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Release validation: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
