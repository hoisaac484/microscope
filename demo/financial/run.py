"""Construct the financial workload and its optional decision provider."""

import re
import tempfile
from pathlib import Path

from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from .scenarios import seed, seed_scenario


def parse_target(request):
    """The rule-based demo accepts one explicit starting account, not free-form planning."""
    match = re.fullmatch(r'investigate (?:customer|account) (\d+)', request.strip(), re.I)
    if not match:
        raise ValueError('Rule-based request format: investigate account 1024')
    return int(match.group(1))


def execute(args, *, progress=None):
    """Select a decision provider independently from the execution backend."""
    limits = WorkspaceBudget(**{key: getattr(args, key) for key in WorkspaceBudget.__dataclass_fields__
                                if getattr(args, key) is not None})
    resources = ResourcePlanner(args.resource_policy or 'adaptive', ResourceLimits(**{
        key: getattr(args, key) for key in ResourceLimits.__dataclass_fields__ if getattr(args, key) is not None}))
    policy = (PermissionPolicy(frozenset(int(account) for account in args.allowed_accounts.split(',')))
              if args.allowed_accounts is not None else PermissionPolicy())
    agent = args.agent or 'aggregate'
    request = args.request or 'investigate account 1024'
    scenario = args.scenario or 'baseline'
    verification = args.verification or ('targeted' if args.cloud else 'strict')
    planner = None
    if agent == 'llm':
        # Model configuration and transport are loaded only on explicit opt-in.
        from .strategies.llm_client import LLMClient, load_llm_settings
        from .strategies.llm import LLMDecisionProvider
        from .task_planner import TaskPlanner
        client = LLMClient(load_llm_settings(), max_calls=limits.max_rounds + 1)
        provider, planner = LLMDecisionProvider(client), TaskPlanner(client)
        target = None
    else:
        from .strategies.aggregate import AggregatePaymentProvider
        from .strategies.deterministic import DeterministicProvider
        provider = AggregatePaymentProvider() if agent == 'aggregate' else DeterministicProvider()
        target = parse_target(request)
    if args.cloud:
        from microscope.configuration import load_archil_environment
        from microscope.backends.archil import ArchilBackend
        load_archil_environment()
        backend = ArchilBackend(compute_only=True)
    else:
        from microscope.backends.local import LocalBackend
        backend = LocalBackend(compute_only=True)
    try:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'mother.db'
            if scenario == 'baseline':
                seed(path, 100000 if args.rows is None else args.rows)
            else:
                seed_scenario(path, scenario)
            report = run_workspace(path, target, limits=limits, policy=policy, backend=backend,
                                   provider=provider, planner=planner, request=request,
                                   verification=verification, resource_planner=resources, progress=progress)
    except BaseException:
        # The orchestrator owns cleanup once called; seeding failures also release local state.
        backend.close()
        raise
    report['scenario'] = scenario
    report['execution_environment'] = 'archil_cloud' if args.cloud else 'local_simulation'
    return report
