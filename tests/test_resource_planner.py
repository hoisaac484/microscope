"""Conservative sizing, allocation ceilings, and pre-export resource enforcement."""

import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from demo.strategies.llm import LLMDecisionProvider
from demo.strategies.deterministic import DeterministicProvider
from microscope.resource_planner import ComputeProfile, ResourceLimits, ResourcePlanner, MIB
from microscope.budget import BudgetExceeded
from microscope.orchestrator import run_workspace
from demo.scenarios import seed_scenario
from microscope.backends.local import BackendError, LocalBackend
from test_decision_agent import Observations, expand, finish
from test_task_planner import ScriptedClient


class ResourceBackend(Observations):
    def __init__(self, fail=False):
        super().__init__()
        self.profiles = []
        self.fail = fail

    def configure_resources(self, profile):
        self.profiles.append(profile)
        return {'requested_profile': profile.as_dict(), 'application': 'offline_test'}

    def run(self, payload, timeout_seconds):
        if self.fail:
            raise BackendError('test_execution_failed')
        return super().run(payload, timeout_seconds)


class TestResourcePlanner(unittest.TestCase):
    def test_default_scope_stays_small_and_profiles_follow_input_memory(self):
        planner = ResourcePlanner('adaptive')
        cases = ((5000, 5_000_000, 'small'), (5000, 128 * MIB, 'medium'), (5000, 300 * MIB, 'large'))
        for records, payload, name in cases:
            with self.subTest(name=name):
                decision = planner.plan(records=records, payload_bytes=payload)
                self.assertEqual(decision.profile.name, name)
                self.assertLessEqual(decision.estimated_memory_mib, decision.profile.memory_mib * 3 // 4)
                self.assertFalse(decision.as_dict()['estimate_is_measured'])
        self.assertEqual(planner.snapshot()['executions_reserved'], 0)

    def test_selection_changes_on_expansion_and_can_shrink(self):
        planner = ResourcePlanner('adaptive')
        for payload, name in ((1000, 'small'), (128 * MIB, 'medium'), (300 * MIB, 'large'), (1000, 'small')):
            decision = planner.plan(records=30, payload_bytes=payload)
            self.assertEqual(decision.profile.name, name)
            planner.reserve(decision)
        self.assertEqual(planner.allocation_units_used, 5)
        self.assertEqual(planner.executions_reserved, 4)

    def test_fixed_policy_never_silently_upgrades(self):
        planner = ResourcePlanner('fixed')
        with self.assertRaisesRegex(BudgetExceeded, 'resource_profile_limit_reached'):
            planner.plan(records=5000, payload_bytes=128 * MIB)
        self.assertEqual(planner.allocation_units_used, 0)

    def test_ceiling_failure_never_falls_back_to_an_insufficient_profile(self):
        for limits in (ResourceLimits(max_vcpu=1), ResourceLimits(max_memory_mib=2048)):
            planner = ResourcePlanner('adaptive', limits)
            with self.assertRaisesRegex(BudgetExceeded, 'resource_profile_limit_reached'):
                planner.plan(records=5000, payload_bytes=128 * MIB)
        with self.assertRaises(BudgetExceeded):
            ResourcePlanner('adaptive').plan(records=5000, payload_bytes=512 * MIB)

    def test_exact_allocation_boundary_and_failed_attempt_accounting(self):
        planner = ResourcePlanner('adaptive', ResourceLimits(max_allocation_units=2))
        large = planner.plan(records=5000, payload_bytes=300 * MIB)
        planner.reserve(large)
        self.assertEqual(planner.allocation_units_used, 2)
        with self.assertRaisesRegex(BudgetExceeded, 'allocation_unit_limit_reached'):
            planner.plan(records=1, payload_bytes=100)
        self.assertFalse(planner.snapshot()['units_are_billing_records'])

    def test_invalid_profiles_limits_and_workload_inputs_are_rejected(self):
        for value in ({'name': 'small', 'vcpu': True, 'memory_mib': 2048},
                      {'name': 'small', 'vcpu': 4, 'memory_mib': 8192},
                      {'name': 'large', 'vcpu': 32, 'memory_mib': 65536},
                      {'name': 'small', 'vcpu': 1, 'memory_mib': 2048, 'network': 'allow'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ComputeProfile.from_dict(value)
        for limits in ({'max_vcpu': True}, {'max_vcpu': 8}, {'max_memory_mib': 1024},
                       {'max_memory_mib': 65536}, {'max_allocation_units': 0}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                ResourceLimits(**limits)
        for kwargs in ({'records': True, 'payload_bytes': 1}, {'records': -1, 'payload_bytes': 1},
                       {'records': 1, 'payload_bytes': 1.5},
                       {'records': 1, 'payload_bytes': 1, 'workload': 'unregistered_parallel_job'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ResourcePlanner().plan(**kwargs)

    def test_limits_profiles_and_decisions_are_immutable(self):
        planner = ResourcePlanner()
        for value, field in ((planner.limits, 'max_vcpu'), (ComputeProfile(), 'vcpu'),
                             (planner.plan(records=1, payload_bytes=10), 'estimated_memory_mib')):
            with self.assertRaises(FrozenInstanceError):
                setattr(value, field, 999)

    def test_local_mode_reports_plan_without_claiming_host_enforcement(self):
        backend = LocalBackend(compute_only=True)
        try:
            application = backend.configure_resources(ComputeProfile('large', 4, 8192))
            self.assertEqual(application['application'], 'planning_only_local')
            self.assertFalse(application['host_resources_enforced'])
        finally:
            self.assertTrue(backend.close()['verified'])

    def test_resource_denial_precedes_scope_commit_and_next_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'repeated-small')
            client = ScriptedClient([expand(2088, [1]), expand(3000, [31]), finish])
            backend = ResourceBackend()
            planner = ResourcePlanner('adaptive', ResourceLimits(max_allocation_units=2))
            report = run_workspace(path, provider=LLMDecisionProvider(client), backend=backend,
                                   verification='targeted', resource_planner=planner)
            self.assertEqual(report['status'], 'budget_exceeded')
            self.assertEqual(report['reason'], 'allocation_unit_limit_reached')
            self.assertEqual(report['scope'], [1024, 2088])
            self.assertFalse(report['policy_events'][-1]['approved'])
            self.assertEqual(len(backend.calls), 2)
            self.assertEqual(len(backend.profiles), 2)
            self.assertEqual(report['resource_planning']['allocation_units_used'], 2)
            self.assertTrue(report['cleanup']['verified'])
            self.assertTrue(report['source_unchanged'])

    def test_failed_execution_consumes_reserved_allocation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            report = run_workspace(path, provider=DeterministicProvider(), backend=ResourceBackend(fail=True),
                                   resource_planner=ResourcePlanner('adaptive'))
            self.assertEqual(report['status'], 'execution_failed')
            self.assertEqual(report['resource_planning']['allocation_units_used'], 1)
            self.assertEqual(report['budget']['rounds_used'], 1)
            self.assertTrue(report['cleanup']['verified'])

    def test_missing_backend_capability_fails_before_dispatch(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            backend = Observations()
            report = run_workspace(path, provider=DeterministicProvider(), backend=backend,
                                   resource_planner=ResourcePlanner('adaptive'))
            self.assertEqual(report['reason'], 'resource_configuration_not_supported')
            self.assertEqual(backend.calls, [])
            self.assertEqual(report['resource_planning']['allocation_units_used'], 0)
