"""Budget-controlled execution loop with independent permission and result checks."""

import hashlib
import json
import sqlite3
from pathlib import Path

from infrastructure.local_backend import BackendError, BackendTimeout, LocalBackend, MAX_RESULT_BYTES
from .broker import ScopedBroker
from .budget import BudgetExceeded, BudgetManager
from .policy import InvalidAction, PermissionPolicy, PolicyDenied, validate_action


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


def run_workspace(dbpath, target=1024, *, limits=None, policy=None, backend=None, clock=None):
    """Run until finish, escalation, denial, failure, or the first budget limit.

    Scope only commits after a complete proposed snapshot passes every limit.
    Cleanup is always attempted and reported separately from the execution budget.
    """
    budget = BudgetManager(limits, **({'clock': clock} if clock is not None else {}))
    policy = policy if policy is not None else PermissionPolicy()
    backend = backend if backend is not None else LocalBackend()
    broker = None
    before = None
    report = {'mode': backend.mode, 'status': 'running', 'reason': None,
              'target': target, 'stages': [], 'policy_events': [], 'findings': None,
              'baseline_match': None}
    current_stage = None
    pending_event = None
    try:
        before = hashlib.sha256(Path(dbpath).read_bytes()).hexdigest()
        budget.check_runtime()
        broker = ScopedBroker(dbpath, target, policy, budget)
        data, payload, counters = broker.snapshot()
        while True:
            budget.reserve_round(**counters)
            current_stage = {'round': budget.rounds_used, 'scope': sorted(broker.scope),
                             'records': counters['records'], 'payload_bytes': len(payload),
                             'status': 'running'}
            report['stages'].append(current_stage)
            output = backend.run(payload, budget.remaining_seconds)
            budget.check_runtime()
            action = parse_action(output)
            current_stage.update(status='completed', action=action)
            if action['action'] == 'finish':
                reference = broker.reference_findings()
                budget.check_runtime()
                report['findings'] = action['findings']
                report['reference_findings'] = reference
                report['baseline_match'] = action['findings'] == reference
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
