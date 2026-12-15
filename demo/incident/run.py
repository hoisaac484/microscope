"""Construct the synthetic incident source and select a registered backend."""

import tempfile
from pathlib import Path

from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workload
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from .scenario import seed_incident
from .workload import IncidentWorkload


def execute(args, *, progress=None):
    limits = WorkspaceBudget(**{key: getattr(args, key) for key in WorkspaceBudget.__dataclass_fields__
                                if getattr(args, key) is not None})
    resources = ResourcePlanner(args.resource_policy or 'adaptive', ResourceLimits(**{
        key: getattr(args, key) for key in ResourceLimits.__dataclass_fields__ if getattr(args, key) is not None}))
    if args.cloud:
        from microscope.configuration import load_archil_environment
        from microscope.backends.archil import ArchilBackend
        load_archil_environment()
        backend = ArchilBackend(compute_only=True, worker='incident', cleanup_timeout_seconds=30)
    else:
        from microscope.backends.local import LocalBackend
        backend = LocalBackend(compute_only=True, worker='incident')
    try:
        with tempfile.TemporaryDirectory(prefix='microscope-enterprise-') as directory:
            source = seed_incident(Path(directory) / 'enterprise',
                                   parallel_trials=args.diagnostic_trials or 2,
                                   healthy=args.incident_case == 'healthy')
            report = run_workload(IncidentWorkload(source), backend=backend, limits=limits,
                                  resource_planner=resources, progress=progress)
    except BaseException:
        backend.close()
        raise
    report['execution_environment'] = 'archil_cloud' if args.cloud else 'local_simulation'
    return report
