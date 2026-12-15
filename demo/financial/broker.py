"""Read-only source access and budget-checked snapshots for the dynamic loop."""

import json
import sqlite3
from pathlib import Path
from demo.financial.strategies.deterministic import THRESHOLD_CENTS

class ScopedBroker:
    def __init__(self, path, target, policy, budget):
        policy.authorize_target(target)
        self.target = target
        self.policy = policy
        self.budget = budget
        self.scope = {target: 0}
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute('BEGIN')
        self.db.set_progress_handler(lambda: int(budget.remaining_seconds <= 0), 1000)

    def snapshot(self, scope=None):
        """Check proposed scope before export; never truncate an oversized dataset."""
        scope = self.scope if scope is None else scope
        counters = {'accounts': len(scope), 'records': 0, 'payload_bytes': 0,
                    'depth': max(scope.values())}
        self.budget.check_round()
        self.budget.check_scope(**counters)
        accounts = sorted(scope)
        placeholders = ','.join('?' for _ in accounts)
        rows = self.db.execute(
            f'''SELECT id, sender, recipient, amount_cents FROM transactions
                WHERE sender IN ({placeholders}) OR recipient IN ({placeholders})
                ORDER BY id LIMIT ?''',
            accounts * 2 + [self.budget.limits.max_records + 1],
        ).fetchall()
        counters['records'] = len(rows)
        self.budget.check_scope(**counters)
        data = {
            'target': self.target,
            'scope': accounts,
            'depths': {str(account): scope[account] for account in accounts},
            'threshold_cents': THRESHOLD_CENTS,
            'transactions': [dict(row) for row in rows],
        }
        payload = json.dumps(data).encode('utf-8')
        counters['payload_bytes'] = len(payload)
        self.budget.check_scope(**counters)
        return data, payload, counters

    def propose_expansion(self, action, visible_ids):
        depth = self.policy.expansion_depth(action, self.scope, self.db, visible_ids)
        proposed = {**self.scope, action['account']: depth}
        snapshot = self.snapshot(proposed)
        return proposed, snapshot

    def reference_findings(self):
        """Calculate each approved account's outgoing total directly with SQL."""
        totals = {}
        for account in sorted(self.scope):
            total = self.db.execute(
                'SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE sender = ?',
                (account,),
            ).fetchone()[0]
            totals[str(account)] = total
        return {'target': self.target, 'outgoing_cents': totals[str(self.target)],
                'outgoing_by_account_cents': totals}

    def close(self):
        self.db.close()
