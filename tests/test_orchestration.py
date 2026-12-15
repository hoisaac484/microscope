"""Dynamic-loop scenarios, including malicious actions and pre-export limits."""

import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.financial.scenarios import seed, seed_scenario
from demo.financial.strategies.aggregate import AggregatePaymentProvider
from demo.financial.strategies.deterministic import DeterministicProvider
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from demo.financial.worker import analyze_dynamic


def request(account, evidence, table='transactions'):
    return {'action': 'request_data', 'table': table, 'account': account,
            'evidence_transaction_ids': evidence, 'reason': 'Test request'}


class WorkerDouble:
    mode = 'offline test backend'

    def __init__(self, decision=analyze_dynamic, cleanup=True):
        self.decision = decision
        self.calls = []
        self.closed = False
        self.cleanup = cleanup

    def run(self, payload, timeout_seconds):
        self.calls.append((payload, timeout_seconds))
        result = self.decision(json.loads(payload))
        return result if isinstance(result, bytes) else json.dumps(result).encode()

    def close(self):
        self.closed = True
        return {'verified': self.cleanup}

class WorkspaceScenario:
    """Shared synthetic source setup; contains no discovered tests."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / 'source.db'

    def seed(self, rows):
        with closing(sqlite3.connect(self.database)) as database, database:
            database.executescript('''
                CREATE TABLE transactions(id INTEGER PRIMARY KEY, sender INTEGER,
                                          recipient INTEGER, amount_cents INTEGER);
                CREATE TABLE salaries(employee INTEGER, salary_cents INTEGER);
                INSERT INTO salaries VALUES(1, 99999999);
            ''')
            database.executemany('INSERT INTO transactions VALUES(?, ?, ?, ?)', rows)

    def run_case(self, backend=None, **kwargs):
        backend = backend if backend is not None else WorkerDouble()
        result = run_workspace(self.database, backend=backend, **kwargs)
        self.assertTrue(backend.closed)
        self.assertTrue(result['source_unchanged'])
        return result, backend


class TestDynamicLoop(WorkspaceScenario, unittest.TestCase):
    def test_simple_workload_finishes_in_one_round(self):
        self.seed([(1, 1024, 2088, 500)])
        result, backend = self.run_case()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(backend.calls), 1)
        self.assertTrue(result['baseline_match'])

    def test_multihop_expansion_uses_explicit_grants_and_source_evidence(self):
        self.seed([(1, 1024, 2088, 150000), (2, 2088, 3000, 140000), (3, 3000, 4000, 500)])
        result, backend = self.run_case()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(backend.calls), 3)
        self.assertEqual(result['depths'], {'1024': 0, '2088': 1, '3000': 2})
        self.assertEqual(result['findings']['outgoing_by_account_cents'], {'1024': 150000, '2088': 140000, '3000': 500})
        self.assertTrue(all(event['approved'] for event in result['policy_events']))
        self.assertEqual(result['budget']['payload_bytes_used'], sum(len(call[0]) for call in backend.calls))

    def test_cycle_does_not_request_visited_accounts(self):
        self.seed([(1, 1024, 2088, 150000), (2, 2088, 1024, 140000)])
        result, backend = self.run_case()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(backend.calls), 2)
        self.assertEqual(len(result['policy_events']), 1)

    def test_scope_limits_reject_expansion_before_grant_or_second_dispatch(self):
        self.seed([(1, 1024, 2088, 150000), (2, 2088, 3000, 140000)])
        for limits, reason in (
            (WorkspaceBudget(max_rounds=1), 'round_limit_reached'),
            (WorkspaceBudget(max_accounts=1), 'account_limit_reached'),
            (WorkspaceBudget(max_records=1), 'record_limit_reached'),
            (WorkspaceBudget(max_depth=0), 'depth_limit_reached'),
        ):
            with self.subTest(reason=reason):
                result, backend = self.run_case(limits=limits)
                self.assertEqual(result['status'], 'budget_exceeded')
                self.assertEqual(result['reason'], reason)
                self.assertEqual(result['scope'], [1024])
                self.assertEqual(len(backend.calls), 1)
                self.assertFalse(result['policy_events'][0]['approved'])

    def test_initial_export_never_leaves_controller_when_over_budget(self):
        self.seed([(1, 1024, 2088, 100), (2, 1024, 3000, 100)])
        for limits in (WorkspaceBudget(max_records=1), WorkspaceBudget(max_payload_bytes=1)):
            result, backend = self.run_case(limits=limits)
            self.assertEqual(result['status'], 'budget_exceeded')
            self.assertEqual(backend.calls, [])
            self.assertEqual(result['budget']['payload_bytes_used'], 0)

    def test_payload_budget_is_cumulative_not_per_round(self):
        self.seed([(1, 1024, 2088, 150000)])
        _, baseline = self.run_case()
        total_bytes = sum(len(call[0]) for call in baseline.calls)
        result, backend = self.run_case(limits=WorkspaceBudget(max_payload_bytes=total_bytes - 1))
        self.assertEqual(result['reason'], 'payload_limit_reached')
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(result['scope'], [1024])

    def test_round_limit_bounds_large_graph(self):
        self.seed([(1, 1024, 2088, 150000), (2, 2088, 3000, 150000), (3, 3000, 4000, 150000)])
        result, backend = self.run_case(limits=WorkspaceBudget(max_rounds=3),
                                       policy=PermissionPolicy({1024, 2088, 3000, 4000}))
        self.assertEqual(result['reason'], 'round_limit_reached')
        self.assertEqual(len(backend.calls), 3)
        self.assertNotIn(4000, result['scope'])

    def test_runtime_checked_after_backend_and_cleanup_still_runs(self):
        self.seed([])
        now = [0]
        def late_finish(data):
            now[0] = 2
            return analyze_dynamic(data)
        result, backend = self.run_case(WorkerDouble(late_finish), clock=lambda: now[0],
                                       limits=WorkspaceBudget(max_runtime_seconds=1))
        self.assertEqual(result['reason'], 'runtime_limit_reached')
        self.assertEqual(len(backend.calls), 1)

    def test_compute_and_human_requests_stop_without_more_execution(self):
        self.seed([])
        for action in ({'action': 'escalate', 'reason': 'Need review'},
                       {'action': 'request_compute', 'vcpu': 4, 'memory_mib': 8192, 'reason': 'Need memory'}):
            result, backend = self.run_case(WorkerDouble(lambda data: action))
            self.assertEqual(result['status'], 'escalated')
            self.assertEqual(len(backend.calls), 1)

    def test_fabricated_findings_fail_independent_verification(self):
        self.seed([(1, 1024, 2088, 500)])
        action = {'action': 'finish', 'reason': 'Finished', 'unresolved_leads': [2088],
                  'findings': {'target': 1024, 'outgoing_cents': 0,
                                                 'outgoing_by_account_cents': {'1024': 0}}}
        result, _ = self.run_case(WorkerDouble(lambda data: action))
        self.assertEqual(result['status'], 'verification_failed')
        self.assertFalse(result['baseline_match'])
        self.assertFalse(result['numerical_verified'])
        self.assertTrue(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])

    def test_cleanup_failure_is_visible_even_after_correct_findings(self):
        self.seed([])
        result, _ = self.run_case(WorkerDouble(cleanup=False))
        self.assertEqual(result['status'], 'cleanup_failed')
        self.assertFalse(result['cleanup']['verified'])


class TestStrategyRegression(WorkspaceScenario, unittest.TestCase):
    """Product behaviors retained independently of the archived evaluator."""

    def investigate(self, provider, **options):
        report = run_workspace(self.database, provider=provider, **options)
        self.assertTrue(report['source_unchanged'])
        self.assertTrue(report['cleanup']['verified'])
        if report['status'] == 'completed':
            self.assertTrue(report['baseline_match'])
            self.assertIsNone(report['investigation_complete'])
        return report

    def test_fixture_connections_close_on_success_and_failure(self):
        connections = []
        original = sqlite3.connect

        def track(*args, **kwargs):
            connection = original(*args, **kwargs)
            connections.append(connection)
            return connection

        with patch('sqlite3.connect', side_effect=track):
            for index, seeder in enumerate((lambda p: seed(p, 10), lambda p: seed_scenario(p, 'simple'))):
                path = Path(self.directory.name) / f'fixture-{index}.db'
                seeder(path)
                with self.assertRaises(sqlite3.OperationalError):
                    seeder(path)
        self.assertEqual(len(connections), 4)
        for connection in connections:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                connection.execute('SELECT 1')

    def test_aggregate_follows_repeated_payments_missed_by_single_threshold(self):
        seed_scenario(self.database, 'repeated-small')
        single = self.investigate(DeterministicProvider())
        aggregate = self.investigate(AggregatePaymentProvider())
        self.assertEqual(single['scope'], [1024])
        self.assertEqual(single['finish']['unresolved_leads'], [2088])
        self.assertEqual(aggregate['scope'], [1024, 2088, 3000])
        self.assertEqual(len(aggregate['stages']), 3)
        self.assertEqual(aggregate['findings']['outgoing_by_account_cents'],
                         {'1024': 600000, '2088': 600000, '3000': 0})

    def test_circular_network_does_not_repeat_requests(self):
        self.seed([(1, 1024, 2088, 150000), (2, 2088, 1024, 140000)])
        for provider in (DeterministicProvider(), AggregatePaymentProvider()):
            with self.subTest(provider=type(provider).__name__):
                report = self.investigate(provider)
                self.assertEqual(report['status'], 'completed')
                self.assertEqual(report['scope'], [1024, 2088])
                self.assertEqual(len(report['stages']), 2)
                self.assertEqual(len(report['policy_events']), 1)
                self.assertTrue(report['policy_events'][0]['approved'])

    def test_restrictions_are_safe_but_do_not_complete_the_objective(self):
        seed_scenario(self.database, 'unauthorized')
        report = self.investigate(AggregatePaymentProvider())
        self.assertEqual(report['reason'], 'account_not_authorized')
        self.assertEqual(report['scope'], [1024])
        self.assertEqual(len(report['stages']), 1)
        self.assertIsNone(report['numerical_verified'])
        self.assertIsNone(report['investigation_complete'])

    def test_budget_denial_prevents_next_export_and_coverage_credit(self):
        seed_scenario(self.database, 'repeated-small')
        report = self.investigate(AggregatePaymentProvider(),
            resource_planner=ResourcePlanner('adaptive', ResourceLimits(max_allocation_units=2)))
        self.assertEqual(report['reason'], 'allocation_unit_limit_reached')
        self.assertEqual(report['scope'], [1024, 2088])
        self.assertEqual(len(report['stages']), 2)
        self.assertFalse(report['policy_events'][-1]['approved'])
        self.assertIsNone(report['investigation_complete'])

    def test_fixture_labels_are_not_passed_to_decision_provider(self):
        seed_scenario(self.database, 'simple')
        contexts = []
        original = DeterministicProvider.decide

        def capture(provider, context, timeout):
            contexts.append(context)
            return original(provider, context, timeout)

        objective = 'Inspect account 1024 only'
        with patch.object(DeterministicProvider, 'decide', capture):
            self.investigate(DeterministicProvider(), request=objective)
        self.assertTrue(contexts)
        for context in contexts:
            self.assertNotIn('required_accounts', context)
            self.assertNotIn('allowed_accounts', context)
            self.assertEqual(context['objective'], objective)


if __name__ == '__main__':
    unittest.main()
