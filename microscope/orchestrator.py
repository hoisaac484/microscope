"""Budget-controlled execution loop with independent permission and result checks."""

import hashlib
import json
import sqlite3
import time
from copy import deepcopy
from pathlib import Path

from microscope.backends.local import BackendError, BackendTimeout, LocalBackend, MAX_RESULT_BYTES
from demo.broker import ScopedBroker
from .budget import BudgetExceeded, BudgetManager
from .policy import InvalidAction, PermissionPolicy, PolicyDenied, validate_action
from .verification import MODES, verify_observation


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


def run_workspace(dbpath, target=1024, *, limits=None, policy=None, backend=None, clock=None,
                  provider=None, planner=None, request='Investigate downstream payments',
                  verification='strict', resource_planner=None):
    """Run until finish, escalation, denial, failure, or the first budget limit.

    Scope only commits after a complete proposed snapshot passes every limit.
    Cleanup is always attempted and reported separately from the execution budget.
    """
    if verification not in MODES:
        raise ValueError('Unknown observation verification mode')
    if provider is None and verification != 'strict':
        raise ValueError('Targeted observation verification requires a decision provider')
    budget = BudgetManager(limits, **({'clock': clock} if clock is not None else {}))
    policy = policy if policy is not None else PermissionPolicy()
    backend = backend if backend is not None else LocalBackend(compute_only=provider is not None)
    broker = None
    before = None
    report = {'mode': backend.mode, 'status': 'running', 'reason': None,
              'target': target, 'stages': [], 'policy_events': [], 'findings': None,
              'baseline_match': None,
              'numerical_verified': None, 'disclosure_complete': None,
              'investigation_complete': None, 'unreported_visible_leads': None,
              'controller_disclosure': None,
              'verification_mode': verification if provider is not None else 'legacy_actions',
              'agent': provider.name if provider is not None else 'legacy_deterministic'}
    current_stage = None
    pending_event = None
    try:
        before = hashlib.sha256(Path(dbpath).read_bytes()).hexdigest()
        budget.check_runtime()
        objective = request
        if planner is not None:
            task = planner.plan(request, budget.remaining_seconds)
            budget.check_runtime()
            report['plan'] = task
            if task['status'] != 'ready':
                report.update(status='escalated', reason='unsupported_task')
                return report
            target, objective = task['target'], task['objective']
            report['target'] = target
        broker = ScopedBroker(dbpath, target, policy, budget)
        data, payload, counters = broker.snapshot()
        while True:
            resource_decision = (resource_planner.plan(records=counters['records'], payload_bytes=len(payload))
                                 if resource_planner is not None else None)
            budget.reserve_round(**counters)
            current_stage = {'round': budget.rounds_used, 'scope': sorted(broker.scope),
                             'records': counters['records'], 'payload_bytes': len(payload),
                             'status': 'running'}
            report['stages'].append(current_stage)
            if resource_decision is not None:
                configure = getattr(backend, 'configure_resources', None)
                if configure is None:
                    raise BackendError('resource_configuration_not_supported')
                current_stage['resource_plan'] = resource_decision.as_dict()
                current_stage['resource_application'] = configure(resource_decision.profile)
                resource_planner.reserve(resource_decision)
                budget.check_runtime()
            output = backend.run(payload, budget.remaining_seconds)
            budget.check_runtime()
            if provider is None:
                # Preserve the earlier programmatic action-backend contract.
                action = parse_action(output)
            else:
                from demo.strategies.base import strict_json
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
                break
            if action['action'] in ('escalate', 'request_compute'):
                report['status'] = 'escalated'
                report['reason'] = ('human_approval_required' if action['action'] == 'escalate'
                                    else 'compute_changes_not_implemented')
                break

            pending_event = {'round': budget.rounds_used, 'account': action['account'],
                             'table': action['table'], 'approved': False}
            report['policy_events'].append(pending_event)
            visible_ids = {transaction['id'] for transaction in data['transactions']}
            proposed, snapshot = broker.propose_expansion(action, visible_ids)
            if resource_planner is not None:
                # Resource headroom must fit before the candidate scope is committed.
                _, next_payload, next_counters = snapshot
                resource_planner.plan(records=next_counters['records'], payload_bytes=len(next_payload))
            broker.scope = proposed
            data, payload, counters = snapshot
            pending_event.update(approved=True, depth=proposed[action['account']], reason='authorized_evidence')
            pending_event = None
    except (BudgetExceeded, BackendTimeout) as error:
        report.update(status='budget_exceeded', reason=str(error))
    except PolicyDenied as error:
        report.update(status='policy_denied', reason=str(error))
    except InvalidAction as error:
        report.update(status='invalid_action', reason=str(error))
    except BackendError as error:
        report.update(status='execution_failed', reason=str(error))
    except sqlite3.OperationalError:
        expired = budget.remaining_seconds <= 0
        report.update(status='budget_exceeded' if expired else 'execution_failed',
                      reason='runtime_limit_reached' if expired else 'source_query_failed')
    except Exception as error:
        report.update(status='execution_failed', reason=type(error).__name__)
    finally:
        if pending_event is not None:
            pending_event['reason'] = report['reason']
        if current_stage is not None and current_stage['status'] == 'running':
            current_stage.update(status='failed', reason=report['reason'])
        report['scope'] = sorted(broker.scope) if broker else []
        report['depths'] = {str(account): depth for account, depth in broker.scope.items()} if broker else {}
        report['budget'] = budget.snapshot()
        if resource_planner is not None:
            report['resource_planning'] = resource_planner.snapshot()
        client = getattr(provider, 'client', None) or getattr(planner, 'client', None)
        if client is not None:
            report['llm_calls'] = client.calls
        if broker is not None:
            broker.close()
        try:
            report['cleanup'] = backend.close()
        except Exception:
            report['cleanup'] = {'verified': False, 'status': 'cleanup_unverified'}
        try:
            report['source_unchanged'] = (before == hashlib.sha256(Path(dbpath).read_bytes()).hexdigest()
                                          if before is not None else None)
        except OSError:
            report['source_unchanged'] = False
        if report['source_unchanged'] is False:
            report.update(status='verification_failed', reason='source_modified')
        if report['status'] == 'completed' and not report['cleanup'].get('verified'):
            report.update(status='cleanup_failed', reason='cleanup_unverified')
    return report
