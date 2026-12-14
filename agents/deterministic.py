"""The original high-value transfer strategy, isolated from authorization policy."""

THRESHOLD_CENTS = 100000


class DeterministicProvider:
    name = 'deterministic'

    def decide(self, context, timeout_seconds):
        observation = context['observation']
        scope = context['approved_scope']
        candidates = [edge for edge in observation['edges']
                      if edge['recipient'] not in scope and edge['high_value_evidence_id'] is not None]
        if candidates:
            edge = min(candidates, key=lambda item: (
                context['depths'][str(item['sender'])], item['high_value_evidence_id']))
            return {'action': 'request_data', 'table': 'transactions',
                    'account': edge['recipient'],
                    'evidence_transaction_ids': [edge['high_value_evidence_id']],
                    'reason': 'Follow a high-value outgoing transfer from the current scope'}
        return {'action': 'finish',
                'reason': 'No unvisited outgoing account meets the deterministic high-value rule',
                'unresolved_leads': sorted({edge['recipient'] for edge in observation['edges']
                                            if edge['recipient'] not in scope}),
                'findings': observation['findings']}
