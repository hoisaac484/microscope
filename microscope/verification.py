"""Observation consistency or targeted evidence checks, separate from computation.

Targeted verification does not regroup all transactions or call demo.financial.worker.summarize.
It indexes the approved snapshot for evidence membership and checks account totals
with independent SQL. Sampled edge aggregates and omitted edges remain unproven.
"""

import json

from .policy import InvalidAction, positive_integer

MODES = ('strict', 'targeted')
EDGE_FIELDS = {'sender', 'recipient', 'count', 'total_cents', 'max_cents',
               'evidence_transaction_ids', 'evidence_sampled', 'high_value_evidence_id'}


def validate_observation_schema(observation, data):
    """Reject unsupported fields and ambiguous types before either verification mode."""
    def require(condition):
        if not condition:
            raise InvalidAction('invalid_observation_schema')

    require(type(observation) is dict and set(observation) == {'findings', 'edges', 'visible_records'})
    findings = observation['findings']
    require(type(findings) is dict and set(findings) == {
        'target', 'outgoing_cents', 'outgoing_by_account_cents'})
    require(positive_integer(findings['target']) and findings['target'] == data['target'])
    require(type(findings['outgoing_cents']) is int)
    totals = findings['outgoing_by_account_cents']
    require(type(totals) is dict and set(totals) == {str(account) for account in data['scope']})
    require(all(type(value) is int for value in totals.values()))
    require(findings['outgoing_cents'] == totals[str(data['target'])])
    require(type(observation['visible_records']) is int
            and observation['visible_records'] == len(data['transactions']))
    edges = observation['edges']
    require(type(edges) is list and len(edges) <= len(data['transactions']))
    seen = set()
    for edge in edges:
        require(type(edge) is dict and set(edge) == EDGE_FIELDS)
        require(positive_integer(edge['sender']) and edge['sender'] in data['scope']
                and positive_integer(edge['recipient']))
        pair = edge['sender'], edge['recipient']
        require(pair not in seen)
        seen.add(pair)
        require(positive_integer(edge['count']) and edge['count'] <= len(data['transactions']))
        require(type(edge['total_cents']) is int and type(edge['max_cents']) is int)
        ids = edge['evidence_transaction_ids']
        require(type(ids) is list and 1 <= len(ids) <= 32
                and all(positive_integer(value) for value in ids) and len(set(ids)) == len(ids))
        require(type(edge['evidence_sampled']) is bool)
        require((edge['evidence_sampled'] and len(ids) == 32 and edge['count'] > len(ids))
                or (not edge['evidence_sampled'] and edge['count'] == len(ids)))
        require(edge['high_value_evidence_id'] is None or positive_integer(edge['high_value_evidence_id']))


def verify_observation(observation, data, broker, mode):
    """Return explicit coverage; never fall back between modes after a failure."""
    if mode not in MODES:
        raise ValueError('Unknown observation verification mode')
    validate_observation_schema(observation, data)
    if mode == 'strict':
        from demo.financial.worker import summarize
        if json.dumps(observation, sort_keys=True) != json.dumps(summarize(data), sort_keys=True):
            raise InvalidAction('observation_mismatch')
        return {
            'mode': mode, 'status': 'passed', 'schema_validated': True,
            'full_recomputation': True, 'account_totals_method': 'same_function_consistency',
            'edge_aggregates_method': 'same_function_consistency',
            'observation_omissions_checked': True,
            'limitation': 'Shared-function bugs and investigation completeness are not ruled out.',
        }

    # This index checks approved membership; it does not calculate payment groups.
    by_id = {row['id']: row for row in data['transactions']}
    checked_ids = set()
    sampled_edges = 0
    for edge in observation['edges']:
        ids = edge['evidence_transaction_ids']
        high_id = edge['high_value_evidence_id']
        for transaction_id in set(ids) | ({high_id} if high_id is not None else set()):
            row = by_id.get(transaction_id)
            if row is None or (row['sender'], row['recipient']) != (edge['sender'], edge['recipient']):
                raise InvalidAction('observation_evidence_mismatch')
            checked_ids.add(transaction_id)
        amounts = [by_id[transaction_id]['amount_cents'] for transaction_id in ids]
        if edge['max_cents'] < max(amounts):
            raise InvalidAction('observation_sample_amount_mismatch')
        if high_id is not None:
            amount = by_id[high_id]['amount_cents']
            if amount < data['threshold_cents'] or amount > edge['max_cents']:
                raise InvalidAction('observation_high_value_evidence_mismatch')
        if edge['evidence_sampled']:
            sampled_edges += 1
        elif edge['total_cents'] != sum(amounts) or edge['max_cents'] != max(amounts):
            raise InvalidAction('observation_evidence_aggregate_mismatch')

    # Independent final SQL verification still runs even if the model changes totals.
    if observation['findings'] != broker.reference_findings():
        raise InvalidAction('observation_findings_mismatch')
    return {
        'mode': mode, 'status': 'passed', 'schema_validated': True,
        'full_recomputation': False, 'account_totals_method': 'independent_sql',
        'evidence_ids_checked': len(checked_ids), 'edges_checked': len(observation['edges']),
        'sampled_edges': sampled_edges,
        'edge_aggregates_method': 'reported_evidence_consistency_only',
        'observation_omissions_checked': False,
        'limitation': ('Edge completeness, sample ordering, absent high-value indicators, and '
                       'sampled aggregate count/total/maximum are not fully verified. '
                       'Investigation completeness remains unknown.'),
    }
