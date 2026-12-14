"""Controller-derived scope state, budget disclosure, and independent finish lists."""

import tempfile
import unittest
from pathlib import Path

from demo.strategies.llm import LLMDecisionProvider
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from demo.scenarios import seed_scenario
from microscope.backends.local import LocalBackend
from test_decision_agent import Observations, expand, finish
from test_task_planner import ScriptedClient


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
