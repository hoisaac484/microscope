"""Controller-side strategies on shared observations; mock LLM, no paid calls."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.strategies.llm import LLMDecisionProvider
from demo.strategies.deterministic import DeterministicProvider
from demo.strategies.llm_client import LLMError
from demo.task_planner import TaskPlanner
from demo.prompts import decision_schema
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import InvalidAction, PermissionPolicy, validate_action
from demo.scenarios import seed_scenario
from microscope.backends.local import LocalBackend
from demo.worker import summarize
from test_task_planner import ScriptedClient, ready_plan


def expand(account, ids):
    return {'decision': {'action': 'request_data', 'table': 'transactions',
                         'account': account, 'evidence_transaction_ids': ids,
                         'reason': 'Inspect related payment evidence'}}


def finish(context):
    return {'decision': {'action': 'finish', 'reason': 'The requested computation is complete',
                         'unresolved_leads': sorted({edge['recipient'] for edge in context['observation']['edges']
                                                    if edge['recipient'] not in context['approved_scope']}),
                         'findings': context['observation']['findings']}}


class Observations:
    mode = 'offline observations'

    def __init__(self, transform=lambda observation: observation):
        self.calls = []
        self.transform = transform

    def run(self, payload, timeout_seconds):
        self.calls.append(json.loads(payload))
        return json.dumps(self.transform(summarize(self.calls[-1]))).encode()

    def close(self):
        return {'verified': True}


class TestDecisionAgent(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'source.db'

    def run_llm(self, replies, scenario='repeated-small', backend=None, **options):
        seed_scenario(self.path, scenario)
        client = ScriptedClient([{'plan': ready_plan()}, *replies])
        backend = backend if backend is not None else Observations()
        result = run_workspace(self.path, provider=LLMDecisionProvider(client),
                               planner=TaskPlanner(client), backend=backend,
                               request='Investigate account 1024 for repeated small payments', **options)
        self.assertTrue(result['cleanup']['verified'])
        self.assertTrue(result['source_unchanged'])
        return result, client, backend

    def test_repeated_small_payments_can_expand_below_baseline_threshold(self):
        result, client, backend = self.run_llm([expand(2088, list(range(1, 31))), expand(3000, [31]), finish],
                                             backend=LocalBackend(compute_only=True))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['scope'], [1024, 2088, 3000])
        self.assertTrue(result['baseline_match'])
        self.assertTrue(result['disclosure_complete'])
        self.assertEqual(result['finish']['visible_uninvestigated_leads'], [])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(len(result['stages']), 3)
        baseline = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(baseline['status'], 'completed')
        self.assertEqual(baseline['scope'], [1024])
        self.assertEqual(len(baseline['stages']), 1)
        edge = client.contexts[1]['observation']['edges'][0]
        self.assertEqual((edge['count'], edge['total_cents'], edge['max_cents']), (30, 600000, 20000))
        self.assertIsNone(edge['high_value_evidence_id'])

    def test_branch_priority_is_chosen_by_provider(self):
        result, client, backend = self.run_llm([expand(2088, [1, 2]), expand(3000, [11, 12]), finish],
                                             scenario='branches')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['stages'][0]['action']['account'], 2088)
        baseline = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(baseline['stages'][0]['action']['account'], 3000)

    def test_simple_request_finishes_without_expansion(self):
        result, client, backend = self.run_llm([finish], scenario='simple')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(result['policy_events'], [])

    def test_finish_discloses_remaining_3000_history(self):
        result, client, backend = self.run_llm([expand(2088, [1]), finish])
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['baseline_match'])
        self.assertEqual(result['finish']['unresolved_leads'], [3000])
        self.assertTrue(result['numerical_verified'])
        self.assertTrue(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(result['unreported_visible_leads'], [])
        self.assertEqual(result['finish']['visible_uninvestigated_leads'], [3000])
        self.assertEqual(result['finish']['unreported_visible_leads'], [])
        self.assertFalse(result['finish']['explanation_evaluated'])
        self.assertEqual(result['finish']['reason'], result['stages'][-1]['action']['reason'])
        self.assertEqual(len(backend.calls), 2)

    def test_omitted_visible_lead_is_reported_independently(self):
        def omit_lead(context):
            result = finish(context)
            result['decision']['unresolved_leads'] = []
            return result
        result, client, backend = self.run_llm([expand(2088, [1]), omit_lead])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['finish']['unresolved_leads'], [])
        self.assertEqual(result['finish']['unreported_visible_leads'], [3000])
        self.assertFalse(result['finish']['explanation_evaluated'])
        self.assertTrue(result['numerical_verified'])
        self.assertFalse(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(result['unreported_visible_leads'], [3000])
        self.assertEqual(result['scope'], [1024, 2088])
        self.assertEqual(len(backend.calls), 2)

    def test_invalid_finish_leads_cannot_claim_unknown_or_scoped_accounts(self):
        seed_scenario(self.path, 'simple')
        for account in (9999, 1024):
            def invalid_finish(context):
                result = finish(context)
                result['decision']['unresolved_leads'] = [account]
                return result
            client = ScriptedClient([invalid_finish])
            result = run_workspace(self.path, provider=LLMDecisionProvider(client), backend=Observations())
            self.assertEqual(result['status'], 'invalid_action')
            self.assertEqual(result['reason'], 'unresolved_lead_not_visible_or_already_in_scope')
            self.assertFalse(result['disclosure_complete'])
            self.assertIsNone(result['numerical_verified'])
            self.assertIsNone(result['investigation_complete'])
            self.assertTrue(result['cleanup']['verified'])

    def test_disclosing_unauthorized_lead_does_not_grant_or_export_it(self):
        result, client, backend = self.run_llm([finish], scenario='unauthorized')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['finish']['unresolved_leads'], [9999])
        self.assertEqual(result['scope'], [1024])
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(result['policy_events'], [])

    def test_finish_fields_are_required_and_strictly_typed(self):
        valid = {'action': 'finish', 'reason': 'Done', 'unresolved_leads': [],
                 'findings': {'target': 1024, 'outgoing_cents': 0,
                              'outgoing_by_account_cents': {'1024': 0}}}
        for field in ('reason', 'unresolved_leads'):
            with self.subTest(missing=field), self.assertRaises(InvalidAction):
                validate_action({key: value for key, value in valid.items() if key != field})
        for updates in ({'reason': ''}, {'reason': ' '}, {'reason': 7}, {'reason': 'x' * 1001},
                        {'unresolved_leads': [True]}, {'unresolved_leads': [0]},
                        {'unresolved_leads': [-1]}, {'unresolved_leads': ['3000']},
                        {'unresolved_leads': [3000, 3000]}, {'unresolved_leads': {}},
                        {'unresolved_leads': list(range(1, 5002))}):
            with self.subTest(updates=updates), self.assertRaises(InvalidAction):
                validate_action({**valid, **updates})
        self.assertEqual(validate_action(valid), valid)
        finish_schema = decision_schema([1024])['properties']['decision']['anyOf'][1]
        self.assertEqual(set(finish_schema['required']), set(valid))

    def test_deterministic_finish_reports_below_threshold_leads(self):
        seed_scenario(self.path, 'repeated-small')
        result = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(result['scope'], [1024])
        self.assertEqual(result['finish']['unresolved_leads'], [2088])
        self.assertIn('high-value rule', result['finish']['reason'])

    def test_permission_denial_before_second_export(self):
        result, client, backend = self.run_llm([expand(9999, [1])], scenario='unauthorized')
        self.assertEqual(result['reason'], 'account_not_authorized')
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(len(client.calls), 2)

    def test_budget_exhaustion_before_second_export(self):
        result, client, backend = self.run_llm([expand(2088, [1])], limits=WorkspaceBudget(max_rounds=1))
        self.assertEqual(result['reason'], 'round_limit_reached')
        self.assertEqual(len(backend.calls), 1)
        self.assertIsNone(result['numerical_verified'])
        self.assertIsNone(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertIsNone(result['unreported_visible_leads'])

    def test_fabricated_evidence_rejected(self):
        result, client, backend = self.run_llm([expand(2088, [999999])])
        self.assertEqual(result['reason'], 'evidence_not_visible')
        self.assertEqual(len(backend.calls), 1)

    def test_low_value_evidence_still_requires_true_relationship(self):
        result, client, backend = self.run_llm([expand(3000, [1])])
        self.assertEqual(result['reason'], 'evidence_does_not_support_expansion')
        self.assertEqual(len(backend.calls), 1)

    def test_model_cannot_change_budget_or_emit_code(self):
        action = expand(2088, [1])
        action['decision']['max_rounds'] = 999
        result, client, backend = self.run_llm([action])
        self.assertEqual(result['status'], 'invalid_action')
        self.assertEqual(result['scope'], [1024])

    def test_model_failure_does_not_fall_back_to_baseline(self):
        result, client, backend = self.run_llm([LLMError('llm_refused')])
        self.assertEqual(result['status'], 'execution_failed')
        self.assertEqual(result['reason'], 'llm_refused')
        self.assertEqual(len(backend.calls), 1)

    def test_fabricated_observation_never_reaches_provider(self):
        def tamper(observation):
            observation['edges'][0]['recipient'] = 9999
            return observation
        result, client, backend = self.run_llm([], backend=Observations(tamper))
        self.assertEqual(result['reason'], 'observation_mismatch')
        self.assertEqual(len(client.calls), 1)

    def test_context_contains_only_approved_summary_and_operational_state(self):
        with patch.dict(os.environ, {'ARCHIL_API_KEY': 'private-archil', 'OPENAI_API_KEY': 'private-llm'}):
            result, client, backend = self.run_llm([finish], scenario='simple')
        context = client.contexts[1]
        self.assertEqual(set(context), {'objective', 'target', 'approved_scope', 'depths',
                                       'remaining_rounds', 'remaining_accounts', 'available_tools', 'observation',
                                       'inspected_accounts', 'visible_uninvestigated_recipients',
                                       'remaining_allocation_units', 'scope_expansion_supported',
                                       'authorization_checked_on_request'})
        serialized = json.dumps(context)
        for private in ('private-archil', 'private-llm', 'salaries', 'salary_cents', 'SELECT', 'transactions":'):
            self.assertNotIn(private, serialized)

    def test_decision_timeout_stops_and_cleans_up(self):
        now = [0]
        def late(context):
            now[0] = 2
            return finish(context)
        result, client, backend = self.run_llm([late], clock=lambda: now[0],
                                             limits=WorkspaceBudget(max_runtime_seconds=1))
        self.assertEqual(result['reason'], 'runtime_limit_reached')
        self.assertEqual(len(backend.calls), 1)

    def test_summary_marks_evidence_sampling_and_preserves_totals(self):
        data = {'target': 1024, 'scope': [1024], 'threshold_cents': 100000,
                'transactions': [{'id': i, 'sender': 1024, 'recipient': 2088, 'amount_cents': 20000}
                                 for i in range(1, 41)]}
        result = summarize(data)
        self.assertEqual(result['findings']['outgoing_cents'], 800000)
        edge = result['edges'][0]
        self.assertTrue(edge['evidence_sampled'])
        self.assertEqual(len(edge['evidence_transaction_ids']), 32)
        self.assertEqual(edge['count'], 40)
