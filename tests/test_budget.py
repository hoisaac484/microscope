"""Budget boundaries are deterministic and checked before any data dispatch."""

import unittest

from microscope.budget import BudgetExceeded, BudgetManager, WorkspaceBudget


class TestWorkspaceBudget(unittest.TestCase):
    def test_invalid_limits_reject_boolean_nonfinite_and_wrong_types(self):
        for field in ('max_rounds', 'max_accounts', 'max_records', 'max_payload_bytes'):
            for value in (0, -1, True, 1.5, '5'):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    WorkspaceBudget(**{field: value})
        for value in (-1, True, 1.5, '3'):
            with self.subTest(depth=value), self.assertRaises(ValueError):
                WorkspaceBudget(max_depth=value)
        for value in (0, -1, True, '120', float('nan'), float('inf'), -float('inf')):
            with self.subTest(runtime=value), self.assertRaises(ValueError):
                WorkspaceBudget(max_runtime_seconds=value)

    def test_exact_boundaries_and_cumulative_transfer_accounting(self):
        manager = BudgetManager(WorkspaceBudget(max_rounds=2, max_accounts=1,
            max_records=1, max_payload_bytes=100, max_depth=0), clock=lambda: 0)
        scope = dict(accounts=1, records=1, payload_bytes=50, depth=0)
        manager.reserve_round(**scope)
        manager.reserve_round(**scope)
        self.assertEqual(manager.payload_bytes_used, 100)
        self.assertEqual(manager.records_exposed, 1)
        with self.assertRaisesRegex(BudgetExceeded, 'round_limit'):
            manager.reserve_round(**scope)

    def test_each_scope_limit_denies_before_usage_changes(self):
        for field, value, reason in (
            ('accounts', 11, 'account_limit'), ('records', 5001, 'record_limit'),
            ('payload_bytes', 5000001, 'payload_limit'), ('depth', 4, 'depth_limit'),
        ):
            manager = BudgetManager(clock=lambda: 0)
            scope = dict(accounts=1, records=1, payload_bytes=1, depth=0)
            scope[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(BudgetExceeded, reason):
                manager.reserve_round(**scope)
            self.assertEqual(manager.rounds_used, 0)
            self.assertEqual(manager.payload_bytes_used, 0)

    def test_monotonic_deadline(self):
        now = [10.0]
        manager = BudgetManager(WorkspaceBudget(max_runtime_seconds=2), clock=lambda: now[0])
        now[0] = 11
        self.assertEqual(manager.remaining_seconds, 1)
        now[0] = 12
        with self.assertRaisesRegex(BudgetExceeded, 'runtime_limit'):
            manager.check_runtime()
        self.assertEqual(manager.remaining_seconds, 0)
