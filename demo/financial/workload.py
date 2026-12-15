"""Financial protocol plugged into the shared bounded workspace Controller."""

import hashlib
import json
import time
from copy import deepcopy
from pathlib import Path

from demo.financial.broker import ScopedBroker
from microscope.backends.local import MAX_RESULT_BYTES
from microscope.policy import InvalidAction, PermissionPolicy, validate_action
from microscope.verification import MODES, verify_observation
from microscope.workload import Expansion

def visible_uninvestigated_recipients(data):
    """Derive known outgoing recipients only from the approved source snapshot."""
    scope = set(data['scope'])
    return sorted({row['recipient'] for row in data['transactions']
                   if row['sender'] in scope and row['recipient'] not in scope})


def decision_state(data, budget, resource_planner):
    """Expose executed scope and remaining allowances without publishing grants."""
    return {
        'inspected_accounts': sorted(data['scope']),
        'visible_uninvestigated_recipients': visible_uninvestigated_recipients(data),
        'remaining_rounds': budget.limits.max_rounds - budget.rounds_used,
        'remaining_accounts': budget.limits.max_accounts - len(data['scope']),
        'remaining_allocation_units': (
            resource_planner.limits.max_allocation_units - resource_planner.allocation_units_used
            if resource_planner is not None else None),
        'scope_expansion_supported': True,
        'authorization_checked_on_request': True,
    }


def parse_action(output):
    """Accept bounded JSON only, rejecting duplicate keys and non-finite numbers."""
    if not isinstance(output, bytes) or len(output) > MAX_RESULT_BYTES:
        raise InvalidAction('invalid_worker_output')

    def unique_object(pairs):
        value = {}
        for name, item in pairs:
            if name in value:
                raise InvalidAction('duplicate_action_key')
            value[name] = item
        return value

    def reject_constant(value):
        raise InvalidAction('non_finite_action_value')

    try:
        action = json.loads(output, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidAction('invalid_action_json') from None
    return validate_action(action)


class FinancialWorkload:
    worker = 'financial'

    def __init__(self, dbpath, target=1024, *, policy=None, provider=None, planner=None,
                 request='Investigate downstream payments', verification='strict'):
        if verification not in MODES:
            raise ValueError('Unknown observation verification mode')
        if provider is None and verification != 'strict':
            raise ValueError('Targeted observation verification requires a decision provider')
        self.dbpath, self.target = dbpath, target
        self.policy = policy if policy is not None else PermissionPolicy()
        self.provider, self.planner = provider, planner
        self.objective, self.verification = request, verification
        self.broker = None
        self.pending_event = None

    def source_digest(self):
        return hashlib.sha256(Path(self.dbpath).read_bytes()).hexdigest()

    def initial_report(self, backend):
        provider, target, verification = self.provider, self.target, self.verification
        return {'mode': backend.mode, 'workload': 'financial', 'status': 'running', 'reason': None,
                  'target': target, 'stages': [], 'policy_events': [], 'findings': None,
                  'baseline_match': None,
                  'numerical_verified': None, 'disclosure_complete': None,
                  'investigation_complete': None, 'unreported_visible_leads': None,
                  'controller_disclosure': None,
                  'verification_mode': verification if provider is not None else 'legacy_actions',
                  'agent': provider.name if provider is not None else 'legacy_deterministic'}

    def start(self, budget, resource_planner, report):
        self.budget, self.resource_planner = budget, resource_planner
        if self.planner is not None:
            task = self.planner.plan(self.objective, budget.remaining_seconds)
            budget.check_runtime()
            report['plan'] = task
            if task['status'] != 'ready':
                report.update(status='escalated', reason='unsupported_task')
                return None
            self.target, self.objective = task['target'], task['objective']
            report['target'] = self.target
        self.broker = ScopedBroker(self.dbpath, self.target, self.policy, budget)
        return self.broker.snapshot()

    def resource_inputs(self, snapshot):
        _, payload, counters = snapshot
        return {'records': counters['records'], 'payload_bytes': len(payload)}

    def process(self, output, snapshot, current_stage, report):
        data, payload, counters = snapshot
        broker, budget = self.broker, self.budget
        provider, verification = self.provider, self.verification
        resource_planner = self.resource_planner
        objective, target = self.objective, self.target
        if provider is None:
            # Preserve the earlier programmatic action-backend contract.
            action = parse_action(output)
        else:
            from microscope.protocol import strict_json
            observation = strict_json(output)
            started_verification = time.perf_counter()
            current_stage['verification'] = {'mode': verification, 'status': 'running'}
            try:
                current_stage['verification'] = verify_observation(observation, data, broker, verification)
            except Exception:
                current_stage['verification']['status'] = 'failed'
                raise
            finally:
                current_stage['verification']['elapsed_seconds'] = time.perf_counter() - started_verification
            budget.check_runtime()
            state = decision_state(data, budget, resource_planner)
            current_stage['decision_state'] = deepcopy(state)
            context = {
                'objective': objective, 'target': target,
                'approved_scope': sorted(broker.scope), 'depths': data['depths'],
                **state,
                'available_tools': ['request_data', 'finish', 'escalate'],
                'observation': observation,
            }
            if verification == 'targeted':
                # The model must not interpret partially checked aggregates as guarantees.
                context['observation_verification'] = {
                    key: value for key, value in current_stage['verification'].items()
                    if key != 'elapsed_seconds'
                }
            proposed_action = provider.decide(context, budget.remaining_seconds)
            budget.check_runtime()
            action = parse_action(json.dumps(proposed_action).encode())
        current_stage.update(status='completed', action=action)
        if action['action'] == 'finish':
            visible_leads = set(visible_uninvestigated_recipients(data))
            report['controller_disclosure'] = {
                'source': 'approved_snapshot',
                'inspected_accounts': sorted(broker.scope),
                'visible_uninvestigated_recipients': sorted(visible_leads),
                'objective_relevance_evaluated': False,
            }
            reported_leads = set(action['unresolved_leads'])
            unreported_leads = sorted(visible_leads - reported_leads)
            report['unreported_visible_leads'] = unreported_leads
            report['disclosure_complete'] = reported_leads == visible_leads
            if not reported_leads.issubset(visible_leads):
                raise InvalidAction('unresolved_lead_not_visible_or_already_in_scope')
            report['finish'] = {
                'reason': action['reason'],
                'unresolved_leads': action['unresolved_leads'],
                'visible_uninvestigated_leads': sorted(visible_leads),
                'unreported_visible_leads': unreported_leads,
                'explanation_evaluated': False,
            }
            reference = broker.reference_findings()
            budget.check_runtime()
            report['findings'] = action['findings']
            report['reference_findings'] = reference
            report['baseline_match'] = action['findings'] == reference
            report['numerical_verified'] = report['baseline_match']
            report['status'] = 'completed' if report['baseline_match'] else 'verification_failed'
            report['reason'] = 'worker_finished' if report['baseline_match'] else 'findings_mismatch'
            return None
        if action['action'] in ('escalate', 'request_compute'):
            report['status'] = 'escalated'
            report['reason'] = ('human_approval_required' if action['action'] == 'escalate'
                                else 'compute_changes_not_implemented')
            return None

        self.pending_event = {'round': budget.rounds_used, 'account': action['account'],
                         'table': action['table'], 'approved': False}
        report['policy_events'].append(self.pending_event)
        visible_ids = {transaction['id'] for transaction in data['transactions']}
        proposed, snapshot = broker.propose_expansion(action, visible_ids)

        def commit():
            broker.scope = proposed
            self.pending_event.update(approved=True, depth=proposed[action['account']], reason='authorized_evidence')
            self.pending_event = None
        return Expansion(snapshot, commit)

    def finalize(self, report):
        broker = self.broker
        report['scope'] = sorted(broker.scope) if broker else []
        report['depths'] = {str(account): depth for account, depth in broker.scope.items()} if broker else {}
        client = getattr(self.provider, 'client', None) or getattr(self.planner, 'client', None)
        if client is not None:
            report['llm_calls'] = client.calls

    def close(self):
        if self.broker is not None:
            self.broker.close()
