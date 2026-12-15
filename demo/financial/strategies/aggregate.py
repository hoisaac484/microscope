"""An objective-agnostic baseline that follows aggregate outgoing payments."""

from .deterministic import THRESHOLD_CENTS


class AggregatePaymentProvider:
    name = 'aggregate'

    def decide(self, context, timeout_seconds):
        observation = context['observation']
        scope = context['approved_scope']
        candidates = [edge for edge in observation['edges']
                      if edge['recipient'] not in scope and edge['total_cents'] >= THRESHOLD_CENTS]
        if candidates:
            edge = min(candidates, key=lambda item: (
                context['depths'][str(item['sender'])], item['evidence_transaction_ids'][0]))
            return {'action': 'request_data', 'table': 'transactions',
                    'account': edge['recipient'],
                    'evidence_transaction_ids': edge['evidence_transaction_ids'],
                    'reason': 'Follow outgoing payments whose aggregate meets the threshold'}
        return {'action': 'finish',
                'reason': 'No unvisited outgoing account meets the aggregate payment rule',
                'unresolved_leads': sorted({edge['recipient'] for edge in observation['edges']
                                            if edge['recipient'] not in scope}),
                'findings': observation['findings']}
