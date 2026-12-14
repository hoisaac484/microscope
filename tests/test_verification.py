"""Explicit verification coverage, including attacks that targeted checks cannot prove."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo.strategies.llm import LLMDecisionProvider
from demo.strategies.deterministic import DeterministicProvider
from demo.broker import ScopedBroker
from microscope.budget import BudgetManager, WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import InvalidAction, PermissionPolicy
from microscope.verification import verify_observation
from demo.scenarios import seed_scenario
from test_decision_agent import Observations, expand, finish
from test_task_planner import ScriptedClient
from demo.worker import summarize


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
        with patch('demo.worker.summarize', side_effect=AssertionError('must not recompute')):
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
        with patch('demo.worker.summarize', wraps=summarize) as compute:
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
        with patch('demo.worker.summarize', side_effect=AssertionError('controller recomputation')):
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
