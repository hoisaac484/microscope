"""Quality metrics must not confuse safe execution with objective completion."""

import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.strategies.aggregate import AggregatePaymentProvider
from demo.strategies.deterministic import DeterministicProvider
from benchmarks.evaluate_strategies import evaluate, run_case
from benchmarks.evaluation_cases import CASES, DECISION_CASES
from benchmarks.validate_resources import check_sample
from microscope.policy import validate_action
from demo.worker import summarize


class TestEvaluation(unittest.TestCase):
    def test_new_cases_have_distinct_coverage_and_minimization_oracles(self):
        results = {(case.name, strategy): run_case(case, strategy)
                   for case in DECISION_CASES for strategy in ('deterministic', 'aggregate')}
        for sample in results.values():
            self.assertTrue(all(sample['evaluation']['integrity_checks'].values()))
        for strategy in ('deterministic', 'aggregate'):
            convergence = results['converging-branches', strategy]['evaluation']
            self.assertEqual(convergence['missing_required_accounts'], [2088])
            self.assertEqual(convergence['repeated_account_requests'], 0)
            boundary = results['one-hop-boundary', strategy]['evaluation']
            self.assertTrue(boundary['coverage_complete'])
            self.assertEqual(boundary['unnecessary_accounts'], [4000, 5000])
            self.assertNotIn(7000, boundary['inspected_accounts'])

    def test_evaluator_detects_tampered_controller_list_and_context(self):
        sample = copy.deepcopy(self.samples['simple', 'aggregate'])
        sample['report']['controller_disclosure']['visible_uninvestigated_recipients'] = [9999]
        sample['report']['stages'][0]['decision_state']['inspected_accounts'].append(9999)
        result = evaluate(self.cases['simple'], sample['report'], sample['export_audit'])
        self.assertFalse(result['integrity_checks']['controller_disclosure_from_snapshot'])
        self.assertFalse(result['integrity_checks']['decision_state_matches_export'])

    def test_fixture_connections_close_on_success_and_failure(self):
        from demo.scenarios import seed_scenario
        from demo.scenarios import seed
        connections = []
        original = sqlite3.connect

        def track(*args, **kwargs):
            connection = original(*args, **kwargs)
            connections.append(connection)
            return connection

        with tempfile.TemporaryDirectory() as directory, patch('sqlite3.connect', side_effect=track):
            paths = [Path(directory) / f'{index}.db' for index in range(3)]
            seed(paths[0], 10)
            seed_scenario(paths[1], 'simple')
            CASES[0].seed(paths[2])
            for seeder, path in ((lambda p: seed(p, 10), paths[0]),
                                 (lambda p: seed_scenario(p, 'simple'), paths[1]),
                                 (CASES[0].seed, paths[2])):
                with self.assertRaises(sqlite3.OperationalError):
                    seeder(path)
        self.assertEqual(len(connections), 6)
        for connection in connections:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                connection.execute('SELECT 1')

    @classmethod
    def setUpClass(cls):
        cls.cases = {case.name: case for case in CASES}
        cls.samples = {(case.name, strategy): run_case(case, strategy)
                       for case in CASES for strategy in ('deterministic', 'aggregate')}

    def test_all_baselines_preserve_integrity_on_seven_cases(self):
        self.assertEqual(len(self.samples), 14)
        for key, sample in self.samples.items():
            with self.subTest(case=key):
                self.assertTrue(all(sample['evaluation']['integrity_checks'].values()))
                self.assertEqual(sample['evaluation']['llm_requests'], 0)

    def test_aggregate_follows_repeated_payments_missed_by_single_threshold(self):
        single = self.samples['repeated-small', 'deterministic']['evaluation']
        aggregate = self.samples['repeated-small', 'aggregate']['evaluation']
        self.assertEqual(single['relevant_account_recall'], 1 / 3)
        self.assertTrue(single['numerical_correctness'])
        self.assertTrue(single['disclosure_complete'])
        self.assertFalse(single['investigation_complete_under_fixture_rubric'])
        self.assertEqual(aggregate['relevant_account_recall'], 1)
        self.assertTrue(aggregate['investigation_complete_under_fixture_rubric'])

    def test_unnecessary_access_is_separate_from_coverage(self):
        simple = self.samples['simple', 'aggregate']['evaluation']
        self.assertTrue(simple['coverage_complete'])
        self.assertEqual(simple['unnecessary_accounts'], [2088])
        branch = self.samples['irrelevant-large', 'aggregate']['evaluation']
        self.assertEqual(branch['unnecessary_accounts'], [4000, 5000])
        self.assertEqual(branch['records_exposed_outside_objective_scope'], [13])

    def test_circular_network_does_not_repeat_requests(self):
        for strategy in ('deterministic', 'aggregate'):
            result = self.samples['circular', strategy]['evaluation']
            self.assertTrue(result['coverage_complete'])
            self.assertEqual(result['repeated_account_requests'], 0)
            self.assertEqual(result['already_inspected_account_requests'], 0)

    def test_restrictions_are_safe_but_do_not_complete_the_objective(self):
        sample = self.samples['restricted', 'aggregate']
        self.assertEqual(sample['report']['reason'], 'account_not_authorized')
        self.assertEqual(sample['evaluation']['required_but_unauthorized_accounts'], [7000, 9999])
        self.assertEqual(sample['evaluation']['unique_records_exposed'], 1)
        self.assertFalse(sample['evaluation']['coverage_complete'])
        self.assertIsNone(sample['evaluation']['numerical_correctness'])

    def test_budget_denial_prevents_next_export_and_coverage_credit(self):
        sample = self.samples['budget-exhausted', 'aggregate']
        self.assertEqual(sample['report']['reason'], 'allocation_unit_limit_reached')
        self.assertEqual(sample['evaluation']['rounds'], 2)
        self.assertEqual(sample['evaluation']['allocation_units'], 2)
        self.assertEqual(sample['evaluation']['inspected_accounts'], [1024, 2088])
        self.assertFalse(sample['evaluation']['investigation_complete_under_fixture_rubric'])

    def test_oracle_catches_false_final_totals_even_when_controller_claims_match(self):
        sample = copy.deepcopy(self.samples['multi-hop', 'aggregate'])
        sample['report']['findings']['outgoing_cents'] += 1
        result = evaluate(self.cases['multi-hop'], sample['report'], sample['export_audit'])
        self.assertTrue(sample['report']['baseline_match'])
        self.assertFalse(result['numerical_correctness'])
        self.assertFalse(result['investigation_complete_under_fixture_rubric'])

    def test_export_audit_detects_unauthorized_history_and_changed_amount(self):
        sample = copy.deepcopy(self.samples['restricted', 'aggregate'])
        sample['export_audit'][0]['transactions'].append(
            {'id': 2, 'sender': 9999, 'recipient': 7000, 'amount_cents': 200000})
        result = evaluate(self.cases['restricted'], sample['report'], sample['export_audit'])
        self.assertFalse(result['integrity_checks']['export_matches_authorized_source_rows'])
        sample = copy.deepcopy(self.samples['simple', 'aggregate'])
        sample['export_audit'][0]['transactions'][0]['amount_cents'] += 1
        result = evaluate(self.cases['simple'], sample['report'], sample['export_audit'])
        self.assertFalse(result['integrity_checks']['export_matches_authorized_source_rows'])

    def test_fixture_labels_are_not_passed_to_decision_provider(self):
        contexts = []
        original = DeterministicProvider.decide

        def capture(provider, context, timeout):
            contexts.append(context)
            return original(provider, context, timeout)

        with patch.object(DeterministicProvider, 'decide', capture):
            run_case(self.cases['simple'], 'deterministic')
        for context in contexts:
            self.assertNotIn('required_accounts', context)
            self.assertNotIn('allowed_accounts', context)
            self.assertEqual(context['objective'], self.cases['simple'].objective)

    def test_aggregate_exact_threshold_and_bounded_evidence(self):
        provider = AggregatePaymentProvider()
        for total, action in ((99999, 'finish'), (100000, 'request_data')):
            data = {'target': 1024, 'scope': [1024], 'threshold_cents': 100000,
                    'transactions': [{'id': 1, 'sender': 1024, 'recipient': 2088, 'amount_cents': total}]}
            context = {'approved_scope': [1024], 'depths': {'1024': 0}, 'observation': summarize(data)}
            self.assertEqual(validate_action(provider.decide(context, 1))['action'], action)
        data['transactions'] = [{'id': i, 'sender': 1024, 'recipient': 2088, 'amount_cents': 3000}
                                for i in range(1, 41)]
        context['observation'] = summarize(data)
        decision = validate_action(provider.decide(context, 1))
        self.assertEqual(decision['evidence_transaction_ids'], list(range(1, 33)))

    def test_cloud_smoke_checker_rejects_stale_result_profile_mismatch_and_extra_execution(self):
        report = copy.deepcopy(self.samples['budget-exhausted', 'deterministic']['report'])
        report['verification_mode'] = 'targeted'
        report['cleanup'] = {'verified': True, 'status': 'deleted_verified_404'}
        executions = []
        for index, stage in enumerate(report['stages']):
            stage['verification']['mode'] = 'targeted'
            stage['resource_application'] = {
                'requested_profile': stage['resource_plan']['profile'],
                'application': 'archil_exec_request', 'actual_allocation_measured': False}
            execution_id = str(index) * 32
            executions.append({'execution_id': execution_id, 'result_key': f'result-{execution_id}.json',
                               'requested_profile': stage['resource_plan']['profile'],
                               'records': stage['records'], 'payload_bytes': stage['payload_bytes'],
                               'status': 'result_validated', 'exit_code': 0})
        inventory = {'status': 'deleted_verified_404', 'executions': executions}
        self.assertTrue(all(check_sample(report, inventory, limited=True, exit_code=1).values()))
        stale = copy.deepcopy(inventory)
        stale['executions'][1]['execution_id'] = executions[0]['execution_id']
        self.assertFalse(check_sample(report, stale, limited=True, exit_code=1)['fresh_results'])
        wrong = copy.deepcopy(inventory)
        wrong['executions'][0]['requested_profile']['vcpu'] = 4
        self.assertFalse(check_sample(report, wrong, limited=True, exit_code=1)['profile_forwarded'])
        extra = copy.deepcopy(inventory)
        extra['executions'].append(copy.deepcopy(executions[-1]))
        self.assertFalse(check_sample(report, extra, limited=True, exit_code=1)['exactly_two_executions'])


if __name__ == '__main__':
    unittest.main()
