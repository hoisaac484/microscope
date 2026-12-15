"""Domain-independent execution, budget reservations, and workspace lifecycle."""

import sqlite3
import time
from copy import deepcopy

from .backends.local import BackendError, BackendTimeout, LocalBackend
from .budget import BudgetExceeded, BudgetManager
from .policy import InvalidAction, PolicyDenied
from .workload import Workload


def run_workload(workload: Workload, *, limits=None, backend=None, clock=None, resource_planner=None, progress=None):
    """Run a trusted adapter with shared enforcement before every dispatch/commit."""
    budget = BudgetManager(limits, **({'clock': clock} if clock is not None else {}))
    backend = backend if backend is not None else LocalBackend(compute_only=True, worker=workload.worker)
    report = workload.initial_report(backend)
    before = None
    current_stage = None

    def notify(event, **details):
        # Observers cannot mutate execution state or prevent resource cleanup.
        nonlocal progress
        if progress is not None:
            try:
                progress({'event': event, **deepcopy(details)})
            except Exception:
                progress = None

    try:
        if getattr(backend, 'worker', workload.worker) != workload.worker:
            raise BackendError('backend_worker_mismatch')
        notify('started', workload=workload.worker, mode=backend.mode)
        before = workload.source_digest()
        budget.check_runtime()
        snapshot = workload.start(budget, resource_planner, report)
        while snapshot is not None:
            data, payload, counters = snapshot
            decision = resource_planner.plan(**workload.resource_inputs(snapshot)) if resource_planner else None
            budget.reserve_round(**counters)
            current_stage = {'round': budget.rounds_used, 'scope': data['scope'],
                             'records': counters['records'], 'payload_bytes': len(payload), 'status': 'running'}
            report['stages'].append(current_stage)
            if decision is not None:
                configure = getattr(backend, 'configure_resources', None)
                if configure is None:
                    raise BackendError('resource_configuration_not_supported')
                current_stage['resource_plan'] = decision.as_dict()
                current_stage['resource_application'] = configure(decision.profile)
                resource_planner.reserve(decision)
                budget.check_runtime()
            notify('stage_started', stage=current_stage, phase=data.get('stage'))
            started = time.perf_counter()
            output = backend.run(payload, budget.remaining_seconds)
            notify('worker_returned', elapsed_seconds=time.perf_counter() - started)
            budget.check_runtime()
            expansion = workload.process(output, snapshot, current_stage, report)
            budget.check_runtime()
            notify('stage_verified', stage=current_stage)
            if expansion is None:
                break
            budget.check_round()
            budget.check_scope(**expansion.snapshot[2])
            if resource_planner is not None:
                resource_planner.plan(**workload.resource_inputs(expansion.snapshot))
            expansion.commit()
            notify('scope_expanded', added=sorted(set(expansion.snapshot[0]['scope']) - set(data['scope'])))
            snapshot = expansion.snapshot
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
        if workload.pending_event is not None:
            workload.pending_event['reason'] = report['reason']
        if current_stage is not None and current_stage['status'] == 'running':
            current_stage.update(status='failed', reason=report['reason'])
        if report['status'] not in ('running', 'completed'):
            notify('stopped', status=report['status'], reason=report['reason'])
        report['budget'] = budget.snapshot()
        if resource_planner is not None:
            report['resource_planning'] = resource_planner.snapshot()
        try:
            workload.finalize(report)
        except Exception:
            report.update(status='execution_failed', reason='workload_finalization_failed')
        try:
            workload.close()
        except Exception:
            report.update(status='execution_failed', reason='workload_cleanup_failed')
        notify('cleanup_started')
        try:
            report['cleanup'] = backend.close()
        except Exception:
            report['cleanup'] = {'verified': False, 'status': 'cleanup_unverified'}
        try:
            report['source_unchanged'] = before == workload.source_digest() if before is not None else None
        except Exception:
            report['source_unchanged'] = False
        if report['source_unchanged'] is False:
            report.update(status='verification_failed', reason='source_modified')
        if report['status'] == 'completed' and not report['cleanup'].get('verified'):
            report.update(status='cleanup_failed', reason='cleanup_unverified')
        notify('cleanup_finished', cleanup=report['cleanup'], source_unchanged=report['source_unchanged'])
    return report


def run_workspace(dbpath, target=1024, *, limits=None, policy=None, backend=None, clock=None,
                  provider=None, planner=None, request='Investigate downstream payments',
                  verification='strict', resource_planner=None, progress=None):
    """Backward-compatible financial entry point using the shared Controller."""
    from demo.financial.workload import FinancialWorkload
    workload = FinancialWorkload(dbpath, target, policy=policy, provider=provider, planner=planner,
                                 request=request, verification=verification)
    backend = backend if backend is not None else LocalBackend(compute_only=provider is not None)
    return run_workload(workload, limits=limits, backend=backend, clock=clock,
                        resource_planner=resource_planner, progress=progress)
