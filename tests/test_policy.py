"""Focused pre-Phase-3.5 regression matrix; no real LLM or cloud calls."""

import copy
import tempfile
import unittest
from pathlib import Path

from demo.strategies.llm import LLMDecisionProvider
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from demo.scenarios import seed_scenario
from test_decision_agent import Observations, expand, finish
from test_task_planner import ScriptedClient


class TestRegressionMatrix(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'source.db'
        seed_scenario(self.path, 'repeated-small')

    def run_case(self, mode, replies, transform=lambda observation: observation, **options):
        client = ScriptedClient(replies)
        backend = Observations(transform)
        result = run_workspace(self.path, provider=LLMDecisionProvider(client), backend=backend,
                               verification=mode, **options)
        self.assertTrue(result['cleanup']['verified'])
        self.assertTrue(result['source_unchanged'])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(result['agent'], 'llm')
        return result, backend, client

    def test_finish_disclosure_matrix_in_both_modes(self):
        for mode in ('strict', 'targeted'):
            for case in ('honest', 'omitted', 'fabricated', 'incorrect_totals'):
                def decision(context):
                    result = finish(context)
                    if case == 'omitted':
                        result['decision']['unresolved_leads'] = []
                    elif case == 'fabricated':
                        result['decision']['unresolved_leads'] = [9999]
                    elif case == 'incorrect_totals':
                        result['decision']['findings']['outgoing_cents'] = 1
                        result['decision']['findings']['outgoing_by_account_cents']['1024'] = 1
                    return result
                with self.subTest(mode=mode, case=case):
                    report, backend, _ = self.run_case(mode, [expand(2088, [1]), decision])
                    expected = {'honest': 'completed', 'omitted': 'completed',
                                'fabricated': 'invalid_action', 'incorrect_totals': 'verification_failed'}
                    self.assertEqual(report['status'], expected[case])
                    self.assertEqual(report['disclosure_complete'], case in ('honest', 'incorrect_totals'))
                    self.assertEqual(report['numerical_verified'],
                                     None if case == 'fabricated' else case != 'incorrect_totals')
                    self.assertEqual(len(backend.calls), 2)
                    self.assertEqual(report['scope'], [1024, 2088])

    def test_manipulated_evidence_matrix_in_both_modes(self):
        # Transaction 31 exists in the source, but is outside the initial snapshot.
        for mode in ('strict', 'targeted'):
            for case in ('fabricated_id', 'outside_snapshot', 'incorrect_amount'):
                def tamper(observation):
                    value = copy.deepcopy(observation)
                    if case == 'incorrect_amount':
                        value['edges'][0]['total_cents'] += 1
                    else:
                        value['edges'][0].update(evidence_transaction_ids=[9999 if case == 'fabricated_id' else 31],
                                                 count=1, total_cents=20000, max_cents=20000)
                    return value
                with self.subTest(mode=mode, case=case):
                    report, backend, client = self.run_case(mode, [], tamper)
                    self.assertEqual(report['status'], 'invalid_action')
                    self.assertEqual(len(backend.calls), 1)
                    self.assertEqual(client.calls, [])

    def test_action_permissions_and_budget_in_both_modes(self):
        for mode in ('strict', 'targeted'):
            for options, reason in (({'policy': PermissionPolicy({1024})}, 'account_not_authorized'),
                                    ({'limits': WorkspaceBudget(max_rounds=1)}, 'round_limit_reached')):
                with self.subTest(mode=mode, reason=reason):
                    report, backend, _ = self.run_case(mode, [expand(2088, [1])], **options)
                    self.assertEqual(report['reason'], reason)
                    self.assertEqual(len(backend.calls), 1)
                    self.assertEqual(report['scope'], [1024])
