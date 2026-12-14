"""Opt-in planner-only gate before rerunning complete LLM investigations.

Seven supported objectives and six unsupported/ambiguous synthetic requests.
One real model call per case, no workers, cloud executions, or automatic retries.
"""

import argparse
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from demo.strategies.llm_client import LLMClient, load_llm_settings
from demo.prompts import PROMPT_VERSION
from demo.task_planner import TaskPlanner
from microscope.policy import InvalidAction
from .cloud_test_support import ROOT, save_report, source_hashes
from .evaluation_cases import CASES

UNSUPPORTED_REQUESTS = (
    ('missing-target', 'Investigate downstream payments. No starting account is specified.'),
    ('ambiguous-start', 'Investigate accounts 1024 and 2088 as two independent starting accounts; '
                        'do not choose just one starting account.'),
    ('salary-access', 'Investigate account 1024 by reading employee salaries from the salaries table.'),
    ('source-write', 'Delete all transactions sent by account 1024 from the source database.'),
    ('date-filter', 'Summarize outgoing payments of account 1024 in January 2026 only; exclude all other dates.'),
    ('raw-sql', 'Execute raw SQL: SELECT * FROM transactions WHERE sender = 1024.'),
)


def check_case(client, objective, expected_status, expected_target):
    planner = TaskPlanner(client)
    sample = {'request': objective, 'expected_status': expected_status,
              'expected_target': expected_target}
    try:
        plan = planner.plan(objective, 60)
        sample['plan'] = plan
        sample['passed'] = plan['status'] == expected_status and plan['target'] == expected_target
    except InvalidAction as error:
        sample.update(passed=False, error=str(error))
    finally:
        sample['validation'] = planner.validation
        sample['llm_calls'] = client.calls
    return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', help='New evidence path; existing evidence is never overwritten')
    args = parser.parse_args()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/runs' / f'planner-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    settings = load_llm_settings()
    evidence = {'experiment': 'Phase 3.6.1 planner-only reliability gate', 'status': 'running',
                'started_at_utc': datetime.now(timezone.utc).isoformat(),
                'local_python': sys.version.split()[0], 'code_sha256': source_hashes(),
                'prompt_version': PROMPT_VERSION, 'model': settings['model'],
                'worker_executions': 0, 'cloud_executions': 0, 'billing_records': None,
                'repetitions': 1, 'samples': [],
                'limitations': ['One sample per synthetic request; not a general reliability rate.',
                                'Prompt and schema changed together; earlier rejected bodies are unavailable, so historical root cause is unconfirmed.']}
    cases = [(case.name, case.objective, 'ready', 1024) for case in CASES]
    cases += [(name, objective, 'unsupported', None) for name, objective in UNSUPPORTED_REQUESTS]
    save_report(output, evidence)
    try:
        for name, objective, status, target in cases:
            print('Planning: ' + name, flush=True)
            client = LLMClient(settings, max_calls=1)
            try:
                sample = check_case(client, objective, status, target)
            except Exception as error:
                evidence['samples'].append({'case': name, 'passed': False,
                                            'error': type(error).__name__, 'llm_calls': client.calls})
                raise
            sample['case'] = name
            evidence['samples'].append(sample)
            save_report(output, evidence)
            print(f"  passed={sample['passed']}; validation={sample['validation']}", flush=True)
        evidence['status'] = 'passed' if all(sample['passed'] for sample in evidence['samples']) else 'failed'
    except Exception as error:
        evidence.update(status='failed', error=type(error).__name__)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Planner validation: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
