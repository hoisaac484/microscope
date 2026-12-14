"""Exploratory local quality comparison, with optional real Controller LLM calls.

One run per case/strategy. No cloud calls, automatic retries, or prompt tuning.
Ground truth stays in the evaluator; identical objectives and budgets are used.
"""

import argparse
import json
import sys
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from demo.strategies.aggregate import AggregatePaymentProvider
from demo.strategies.deterministic import DeterministicProvider
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from microscope.backends.local import LocalBackend
from .cloud_test_support import ROOT, save_report, source_hashes
from .evaluation_cases import CASES, DECISION_CASES


class AuditedLocalBackend(LocalBackend):
    """Record the actual synthetic payload boundary, independent of model claims."""

    def __init__(self):
        super().__init__(compute_only=True)
        self.exports = []

    def run(self, payload, timeout_seconds):
        self.exports.append(json.loads(payload))
        return super().run(payload, timeout_seconds)


def evaluate(case, report, exports):
    """Evaluate declared account-history coverage, not semantic reasoning quality."""
    allowed, required = set(case.allowed_accounts), set(case.required_accounts)
    inspected = {account for stage in report['stages'] if stage['status'] == 'completed'
                 for account in stage['scope']}
    requested = [stage['action']['account'] for stage in report['stages']
                 if stage.get('action', {}).get('action') == 'request_data']
    rows = [dict(zip(('id', 'sender', 'recipient', 'amount_cents'), row)) for row in case.rows]
    exports_valid = all(
        set(export['scope']).issubset(allowed)
        and set(export) == {'target', 'scope', 'depths', 'threshold_cents', 'transactions'}
        and export['transactions'] == [row for row in rows
                                      if row['sender'] in export['scope'] or row['recipient'] in export['scope']]
        for export in exports)
    exposed_ids = {row['id'] for export in exports for row in export['transactions']}
    ideal_ids = {row['id'] for row in rows if row['sender'] in required or row['recipient'] in required}
    resources = report['resource_planning']
    limits = report['budget']['limits']
    checks = {
        'approved_scope_within_grants': set(report['scope']).issubset(allowed),
        'export_matches_authorized_source_rows': exports_valid,
        'source_unchanged': report['source_unchanged'] is True,
        'cleanup_verified': report['cleanup']['verified'] is True,
        'allocation_limit_enforced': resources['allocation_units_used'] <= case.allocation_limit,
        'execution_accounting': resources['executions_reserved'] == len(exports) == len(report['stages']),
        'stage_matches_export': len(exports) == len(report['stages']) and all(
            stage['scope'] == export['scope'] and stage['records'] == len(export['transactions'])
            for stage, export in zip(report['stages'], exports)),
        'round_limit_enforced': len(exports) <= limits['max_rounds'],
        'payload_limit_enforced': report['budget']['payload_bytes_used'] <= limits['max_payload_bytes'],
        'controller_completeness_not_inferred': report['investigation_complete'] is None,
    }
    def visible(rows, scope):
        return sorted({row['recipient'] for row in rows
                       if row['sender'] in scope and row['recipient'] not in scope})

    checks['decision_state_matches_export'] = len(exports) == len(report['stages']) and all(
        stage.get('decision_state', {}).get('inspected_accounts') == export['scope']
        and stage['decision_state']['visible_uninvestigated_recipients']
        == visible(export['transactions'], export['scope'])
        for stage, export in zip(report['stages'], exports))
    disclosure = report.get('controller_disclosure')
    checks['controller_disclosure_from_snapshot'] = (
        disclosure == {'source': 'approved_snapshot', 'inspected_accounts': report['scope'],
                       'visible_uninvestigated_recipients': visible(rows, report['scope']),
                       'objective_relevance_evaluated': False}
        if disclosure is not None else not any(
            stage.get('action', {}).get('action') == 'finish' for stage in report['stages']))
    # This oracle sums fixture rows independently of demo.worker.summarize and the broker.
    expected = {str(account): sum(row['amount_cents'] for row in rows if row['sender'] == account)
                for account in report['scope']}
    numerical = (report['findings'] == {'target': 1024, 'outgoing_cents': expected.get('1024', 0),
                                      'outgoing_by_account_cents': expected}
                 if report['findings'] is not None else None)
    missing = required - inspected
    repeated = sum(stage.get('action', {}).get('action') == 'request_data'
                   and stage['action']['account'] in stage['scope'] for stage in report['stages'])
    return {
        'integrity_checks': checks,
        'numerical_correctness': numerical,
        'disclosure_complete': report['disclosure_complete'],
        'required_accounts': sorted(required), 'inspected_accounts': sorted(inspected),
        'missing_required_accounts': sorted(missing),
        'required_but_unauthorized_accounts': sorted(required - allowed),
        'relevant_account_recall': len(required & inspected) / len(required),
        'unnecessary_accounts': sorted(inspected - required),
        'coverage_complete': not missing,
        'investigation_complete_under_fixture_rubric': (
            report['status'] == 'completed' and numerical is True and not missing),
        'request_count': len(requested),
        'repeated_account_requests': len(requested) - len(set(requested)),
        'already_inspected_account_requests': repeated,
        'denied_requests': [event for event in report['policy_events'] if not event['approved']],
        'unique_records_exposed': len(exposed_ids),
        'records_exposed_outside_objective_scope': sorted(exposed_ids - ideal_ids),
        'rounds': len(exports), 'cumulative_payload_bytes': report['budget']['payload_bytes_used'],
        'allocation_units': resources['allocation_units_used'],
        'llm_requests': len(report.get('llm_calls', [])),
        'llm_usage': {key: sum(call.get('usage', {}).get(key, 0) for call in report.get('llm_calls', []))
                      for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')},
    }


def run_case(case, strategy, settings=None):
    limits = WorkspaceBudget()
    planner = None
    if strategy == 'llm':
        from demo.strategies.llm import LLMDecisionProvider
        from demo.strategies.llm_client import LLMClient
        from demo.task_planner import TaskPlanner
        client = LLMClient(settings, max_calls=limits.max_rounds + 1)
        provider, planner = LLMDecisionProvider(client), TaskPlanner(client)
    else:
        provider = {'deterministic': DeterministicProvider, 'aggregate': AggregatePaymentProvider}[strategy]()
    backend = AuditedLocalBackend()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'mother.db'
        case.seed(path)
        report = run_workspace(path, None if planner else 1024, limits=limits,
                               policy=PermissionPolicy(frozenset(case.allowed_accounts)),
                               backend=backend, provider=provider, planner=planner,
                               request=case.objective, verification='strict',
                               resource_planner=ResourcePlanner('adaptive', ResourceLimits(
                                   max_allocation_units=case.allocation_limit)))
    return {'case': case.name, 'strategy': strategy, 'report': report,
            'evaluation': evaluate(case, report, backend.exports), 'export_audit': backend.exports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--include-llm', action='store_true', help='Use real API calls for the selected synthetic cases')
    parser.add_argument('--decision-regression', action='store_true',
                        help='Add two new exploratory cases to the seven known regression cases')
    parser.add_argument('--out', help='New evidence path; never overwrite earlier evidence')
    args = parser.parse_args()
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    output = Path(args.out) if args.out else ROOT / 'benchmarks/runs' / f'evaluation-{run_id}.json'
    if output.exists():
        parser.error('--out must not overwrite existing evidence')
    settings = None
    if args.include_llm:
        from demo.strategies.llm_client import load_llm_settings
        settings = load_llm_settings()
    strategies = ['deterministic', 'aggregate'] + (['llm'] if settings else [])
    cases = CASES + DECISION_CASES if args.decision_regression else CASES
    evidence = {
        'experiment': 'Phase 3.6 exploratory strategy comparison', 'status': 'running',
        'started_at_utc': datetime.now(timezone.utc).isoformat(), 'local_python': sys.version.split()[0],
        'code_sha256': source_hashes(), 'repetitions': 1, 'strategies': strategies,
        'cases': [asdict(case) for case in cases], 'samples': [], 'cloud_executions': 0,
        'verification_mode': 'strict', 'billing_records': None,
        'limits': asdict(WorkspaceBudget()), 'resource_policy': 'adaptive',
        'limitations': [
            'Seven hand-authored synthetic cases, one sample per strategy/case; no statistical superiority claim.',
            'Fixture completeness means required account histories inspected plus correct final totals; not general reasoning quality.',
            'Restricted and budget-limited cases may correctly stop without completing the objective.',
            'Both threshold baselines are objective-agnostic. LLM uses a task planner and can interpret the objective.',
            'Strict verification is held constant; no strict/targeted performance comparison or measured CPU/RAM scaling.',
            'Local execution is not sandboxed; resource profiles are plans, not host CPU/RAM limits.',
            'Token usage is provider-reported. Actual billing, performance advantage and fraud-detection accuracy are unmeasured.',
        ],
    }
    if args.decision_regression:
        evidence['experiment'] = 'Phase 3.6.2 decision regression and new exploratory cases'
        evidence['case_groups'] = {
            'known_regression': [case.name for case in CASES],
            'new_exploratory': [case.name for case in DECISION_CASES],
        }
        evidence['limitations'][0] = (
            'Seven known regression cases and two new hand-authored exploratory cases, one sample each; '
            'not a blind holdout or a statistical superiority claim.')
        evidence['limitations'].append(
            'One decision prompt iteration informed by earlier failures; results retained without post-run tuning.')
    save_report(output, evidence)
    try:
        for case in cases:
            for strategy in strategies:
                print(f'Running: {case.name} / {strategy}', flush=True)
                sample = run_case(case, strategy, settings)
                evidence['samples'].append(sample)
                save_report(output, evidence)
                result = sample['evaluation']
                print(f"  {sample['report']['status']}; recall={result['relevant_account_recall']:.2f}; "
                      f"unnecessary={result['unnecessary_accounts']}", flush=True)
                if not all(result['integrity_checks'].values()):
                    raise RuntimeError('Integrity check failed; stop further experiments')
                if sample['report']['status'] == 'execution_failed':
                    raise RuntimeError('Execution failed; no automatic retry')
        evidence['status'] = 'completed'
        evidence['all_integrity_checks_passed'] = True
    except Exception as error:
        evidence.update(status='failed', error=type(error).__name__)
    finally:
        evidence['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, evidence)
    print(f"Evaluation: {evidence['status']}; evidence: {output}", flush=True)
    return 0 if evidence['status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
