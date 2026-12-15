"""Numerical verification, coverage limitations, and Controller-derived disclosure."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.financial.broker import ScopedBroker
from demo.financial.scenarios import seed_scenario
from demo.financial.strategies.deterministic import DeterministicProvider
from demo.financial.strategies.llm import LLMDecisionProvider
from demo.financial.worker import summarize
from microscope.backends.local import LocalBackend
from microscope.budget import BudgetManager, WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import InvalidAction, PermissionPolicy
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from microscope.verification import verify_observation

from test_agents import Observations, ScriptedClient, expand, finish


class TestObservationVerification(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'source.db'
        seed_scenario(self.path, 'repeated-small')
        self.broker = ScopedBroker(self.path, 1024, PermissionPolicy(), BudgetManager())
        self.addCleanup(self.broker.close)
        self.data, _, _ = self.broker.snapshot()
        self.observation = summarize(self.data)

    def verify(self, observation=None, mode='targeted'):
        return verify_observation(self.observation if observation is None else observation,
                                  self.data, self.broker, mode)

    def test_targeted_never_repeats_worker_computation(self):
        with patch('demo.financial.worker.summarize', side_effect=AssertionError('must not recompute')):
            coverage = self.verify()
        self.assertFalse(coverage['full_recomputation'])
        self.assertEqual(coverage['evidence_ids_checked'], 30)
        self.assertEqual(coverage['account_totals_method'], 'independent_sql')
        self.assertFalse(coverage['observation_omissions_checked'])

    def test_strict_recomputes_and_detects_an_omitted_edge(self):
        omitted = copy.deepcopy(self.observation)
        omitted['edges'] = []
        with self.assertRaisesRegex(InvalidAction, 'observation_mismatch'):
            self.verify(omitted, mode='strict')
        with patch('demo.financial.worker.summarize', wraps=summarize) as compute:
            coverage = self.verify(mode='strict')
        compute.assert_called_once()
        self.assertTrue(coverage['full_recomputation'])

    def test_targeted_omission_is_not_misrepresented_as_complete_verification(self):
        omitted = copy.deepcopy(self.observation)
        omitted['edges'] = []
        coverage = self.verify(omitted)
        self.assertFalse(coverage['observation_omissions_checked'])
        self.assertEqual(coverage['edges_checked'], 0)
        self.assertEqual(coverage['account_totals_method'], 'independent_sql')

    def test_schema_rejects_wrong_types_extra_fields_and_invalid_scope(self):
        bad = []
        for key, value in (('visible_records', True), ('visible_records', 0), ('extra', 'private')):
            item = copy.deepcopy(self.observation)
            item[key] = value
            bad.append(item)
        for key, value in (('sender', 9999), ('recipient', True), ('count', True),
                           ('evidence_sampled', 'false'), ('evidence_transaction_ids', [1, 1]),
                           ('evidence_transaction_ids', [True]), ('high_value_evidence_id', '1')):
            item = copy.deepcopy(self.observation)
            item['edges'][0][key] = value
            bad.append(item)
        for mode in ('strict', 'targeted'):
            for item in bad:
                with self.subTest(mode=mode, item=item), self.assertRaises(InvalidAction):
                    self.verify(item, mode)

    def test_evidence_must_be_visible_and_match_edge_relationship(self):
        for account, ids in ((2088, [9999]), (3000, [1])):
            item = copy.deepcopy(self.observation)
            edge = item['edges'][0]
            edge.update(recipient=account, evidence_transaction_ids=ids, count=1,
                        total_cents=20000, max_cents=20000)
            with self.assertRaisesRegex(InvalidAction, 'observation_evidence_mismatch'):
                self.verify(item)

    def test_cited_amounts_and_high_value_claim_are_checked(self):
        for changes, reason in (({'total_cents': 1}, 'observation_evidence_aggregate_mismatch'),
                                ({'max_cents': 1}, 'observation_sample_amount_mismatch'),
                                ({'high_value_evidence_id': 1}, 'observation_high_value_evidence_mismatch')):
            item = copy.deepcopy(self.observation)
            item['edges'][0].update(changes)
            with self.assertRaisesRegex(InvalidAction, reason):
                self.verify(item)

    def test_independent_sql_rejects_fabricated_account_totals(self):
        item = copy.deepcopy(self.observation)
        item['findings']['outgoing_cents'] = 1
        item['findings']['outgoing_by_account_cents']['1024'] = 1
        with self.assertRaisesRegex(InvalidAction, 'observation_findings_mismatch'):
            self.verify(item)

    def test_sampled_aggregates_are_explicitly_not_fully_verified(self):
        # A 40-payment group exposes only 32 IDs. This deliberately false edge
        # aggregate passes targeted checks; account totals remain SQL-verified.
        data = copy.deepcopy(self.data)
        data['transactions'] = [dict(id=i, sender=1024, recipient=2088, amount_cents=20000)
                                for i in range(1, 41)]
        item = summarize(data)
        item['edges'][0]['total_cents'] = 99999999
        with patch.object(self.broker, 'reference_findings', return_value=item['findings']):
            coverage = verify_observation(item, data, self.broker, 'targeted')
            self.assertEqual(coverage['sampled_edges'], 1)
            self.assertIn('sampled aggregate', coverage['limitation'])
            with self.assertRaisesRegex(InvalidAction, 'observation_mismatch'):
                verify_observation(item, data, self.broker, 'strict')

    def test_targeted_loop_surfaces_omissions_without_more_data_access(self):
        def omit(observation):
            observation['edges'] = []
            return observation
        client = ScriptedClient([finish])
        backend = Observations(omit)
        with patch('demo.financial.worker.summarize', side_effect=AssertionError('controller recomputation')):
            report = run_workspace(self.path, provider=LLMDecisionProvider(client),
                                   backend=backend, verification='targeted')
        self.assertEqual(report['status'], 'completed')
        self.assertTrue(report['numerical_verified'])
        self.assertFalse(report['disclosure_complete'])
        self.assertEqual(report['unreported_visible_leads'], [2088])
        self.assertIsNone(report['investigation_complete'])
        self.assertEqual(len(backend.calls), 1)
        coverage = client.contexts[0]['observation_verification']
        self.assertEqual(coverage['mode'], 'targeted')
        self.assertFalse(coverage['observation_omissions_checked'])
        self.assertIn('elapsed_seconds', report['stages'][0]['verification'])

    def test_targeted_preserves_permission_budget_and_action_evidence_checks(self):
        for action, options, expected in (
            (expand(2088, [1]), {'policy': PermissionPolicy({1024})}, 'account_not_authorized'),
            (expand(2088, [1]), {'limits': WorkspaceBudget(max_rounds=1)}, 'round_limit_reached'),
            (expand(2088, [9999]), {}, 'evidence_not_visible'),
        ):
            client = ScriptedClient([action])
            backend = Observations()
            report = run_workspace(self.path, provider=LLMDecisionProvider(client), backend=backend,
                                   verification='targeted', **options)
            self.assertEqual(report['reason'], expected)
            self.assertEqual(len(backend.calls), 1)
            self.assertTrue(report['cleanup']['verified'])

    def test_targeted_still_checks_model_final_totals(self):
        def fake_totals(context):
            action = finish(context)
            action['decision']['findings']['outgoing_cents'] = 1
            action['decision']['findings']['outgoing_by_account_cents']['1024'] = 1
            return action
        report = run_workspace(self.path, provider=LLMDecisionProvider(ScriptedClient([fake_totals])),
                               backend=Observations(), verification='targeted')
        self.assertEqual(report['status'], 'verification_failed')
        self.assertFalse(report['numerical_verified'])
        self.assertTrue(report['cleanup']['verified'])

    def test_invalid_mode_is_not_silently_downgraded(self):
        with self.assertRaises(ValueError):
            run_workspace(self.path, provider=DeterministicProvider(), verification='none')
        with self.assertRaises(ValueError):
            run_workspace(self.path, verification='targeted')


class TestDecisionState(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'source.db'
        seed_scenario(self.path, 'repeated-small')

    def run_case(self, replies, **options):
        client = ScriptedClient(replies)
        report = run_workspace(self.path, provider=LLMDecisionProvider(client), **options)
        self.assertTrue(report['source_unchanged'])
        self.assertTrue(report['cleanup']['verified'])
        return report, client

    def test_scope_state_is_derived_from_export_and_budget_after_dispatch(self):
        report, client = self.run_case([expand(2088, [1]), finish],
            backend=LocalBackend(compute_only=True),
            policy=PermissionPolicy({1024, 2088, 3000, 7777}),
            resource_planner=ResourcePlanner('adaptive', ResourceLimits(max_allocation_units=2)))
        for i, context in enumerate(client.contexts):
            self.assertEqual(context['inspected_accounts'], [1024] if i == 0 else [1024, 2088])
            self.assertEqual(context['visible_uninvestigated_recipients'], [2088] if i == 0 else [3000])
            self.assertEqual(context['remaining_allocation_units'], 1 - i)
            self.assertEqual(context['remaining_rounds'], 4 - i)
            self.assertEqual(context['remaining_accounts'], 9 - i)
            self.assertTrue(context['scope_expansion_supported'])
            self.assertTrue(context['authorization_checked_on_request'])
            self.assertNotIn('allowed_accounts', context)
            self.assertNotIn('7777', str(context))
            self.assertEqual(report['stages'][i]['decision_state']['inspected_accounts'], context['approved_scope'])

    def test_unconfigured_resource_allowance_is_null(self):
        report, client = self.run_case([finish])
        self.assertIsNone(client.contexts[0]['remaining_allocation_units'])
        self.assertEqual(report['controller_disclosure']['visible_uninvestigated_recipients'], [2088])

    def test_targeted_state_and_disclosure_do_not_depend_on_worker_edge_completeness(self):
        def hide_edges(observation):
            observation['edges'] = []
            return observation
        report, client = self.run_case([finish], backend=Observations(hide_edges), verification='targeted')
        self.assertEqual(client.contexts[0]['observation']['edges'], [])
        self.assertEqual(client.contexts[0]['visible_uninvestigated_recipients'], [2088])
        self.assertEqual(report['finish']['unresolved_leads'], [])
        self.assertEqual(report['controller_disclosure']['visible_uninvestigated_recipients'], [2088])
        self.assertFalse(report['disclosure_complete'])
        self.assertFalse(report['stages'][0]['verification']['observation_omissions_checked'])

    def test_context_mutation_cannot_rewrite_controller_snapshot_or_finish_disclosure(self):
        def omit_and_mutate(context):
            action = finish(context)
            action['decision']['unresolved_leads'] = []
            context['visible_uninvestigated_recipients'].clear()
            context['inspected_accounts'].append(3000)
            return action
        report, _ = self.run_case([expand(2088, [1]), omit_and_mutate])
        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['stages'][-1]['decision_state']['inspected_accounts'], [1024, 2088])
        self.assertEqual(report['stages'][-1]['decision_state']['visible_uninvestigated_recipients'], [3000])
        self.assertEqual(report['finish']['unresolved_leads'], [])
        self.assertEqual(report['controller_disclosure'], {
            'source': 'approved_snapshot', 'inspected_accounts': [1024, 2088],
            'visible_uninvestigated_recipients': [3000], 'objective_relevance_evaluated': False})
        self.assertFalse(report['disclosure_complete'])
        self.assertIsNone(report['investigation_complete'])

    def test_fabricated_disclosure_still_rejected_with_independent_known_list(self):
        def fabricate(context):
            action = finish(context)
            action['decision']['unresolved_leads'] = [9999]
            return action
        report, _ = self.run_case([fabricate])
        self.assertEqual(report['status'], 'invalid_action')
        self.assertEqual(report['controller_disclosure']['visible_uninvestigated_recipients'], [2088])
        self.assertIsNone(report['numerical_verified'])

    def test_known_unauthorized_lead_remains_requestable_but_permission_enforced(self):
        report, client = self.run_case([expand(2088, [1])], policy=PermissionPolicy({1024}))
        self.assertEqual(client.contexts[0]['visible_uninvestigated_recipients'], [2088])
        self.assertTrue(client.contexts[0]['scope_expansion_supported'])
        self.assertEqual(report['reason'], 'account_not_authorized')
        self.assertEqual(report['scope'], [1024])
        self.assertIsNone(report['controller_disclosure'])

    def test_zero_allowance_does_not_allow_expansion_or_an_extra_execution(self):
        report, client = self.run_case([expand(2088, [1])], backend=LocalBackend(compute_only=True),
            resource_planner=ResourcePlanner('adaptive', ResourceLimits(max_allocation_units=1)))
        self.assertEqual(client.contexts[0]['remaining_allocation_units'], 0)
        self.assertEqual(report['reason'], 'allocation_unit_limit_reached')
        self.assertEqual(report['scope'], [1024])
        self.assertEqual(len(report['stages']), 1)


if __name__ == '__main__':
    unittest.main()
