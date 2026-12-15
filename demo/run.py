"""Run financial or software-incident workloads with optional cloud compute.

Defaults: local simulation, aggregate-payment strategy, adaptive resource plans,
strict verification, and automatic cleanup. No API keys are needed locally.
Incident mode uses fixed diagnostic rules and does not support LLM decisions.
"""

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

from microscope.budget import WorkspaceBudget
from microscope.configuration import ROOT
from microscope.orchestrator import run_workspace
from microscope.policy import PermissionPolicy
from microscope.resource_planner import ResourceLimits, ResourcePlanner
from .scenarios import SCENARIOS, seed, seed_scenario


def parse_target(request):
    """The rule-based demo accepts one explicit starting account, not free-form planning."""
    match = re.fullmatch(r'investigate (?:customer|account) (\d+)', request.strip(), re.I)
    if not match:
        raise ValueError('Rule-based request format: investigate account 1024')
    return int(match.group(1))


def replay(name):
    """Load immutable recorded evidence; never simulate a fresh cloud execution."""
    if name != 'release-validation':
        raise ValueError('Only release-validation is available; older replays are in release-evidence-archive')
    directory = ROOT / 'benchmarks/results'
    catalog = json.loads((directory / 'index.json').read_text())
    entry = catalog['artifacts'][name + '.json']
    path = directory / (name + '.json')
    import hashlib
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != entry['sha256']:
        raise ValueError('Recorded evidence does not match its provenance checksum')
    evidence = json.loads(content)
    report = {'mode': 'historical replay', 'executed': False,
            'notice': 'Recorded evidence only. No task, model request, or cloud execution was started.',
            'provenance': entry, 'recorded_evidence': evidence}
    if name == 'release-validation':
        # Keep the full source artifact and expose the exact recorded cloud sample.
        samples = [sample for sample in evidence['samples']
                   if sample.get('case') == 'default_aggregate_cloud']
        if len(samples) != 1:
            raise ValueError('Recorded release evidence must contain exactly one aggregate cloud sample')
        report['selected_sample'] = samples[0]
    return report


def execute(args):
    """Select a decision provider independently from the execution backend."""
    if args.workload == 'incident':
        from .incident.run import execute as execute_incident
        return execute_incident(args)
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
                                   verification=verification, resource_planner=resources)
    except BaseException:
        # The orchestrator owns cleanup once called; seeding failures also release local state.
        backend.close()
        raise
    report['scenario'] = scenario
    report['execution_environment'] = 'archil_cloud' if args.cloud else 'local_simulation'
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workload', choices=('financial', 'incident'), help='Default: financial')
    parser.add_argument('--incident-case', choices=('failing', 'healthy'), help='Synthetic incident fixture (default: failing)')
    parser.add_argument('--diagnostic-trials', type=int, choices=(1, 2, 4), help='Parallel CPU-heavy burst trials (incident only; default: 2)')
    environment = parser.add_mutually_exclusive_group()
    environment.add_argument('--cloud', action='store_true', help='Use real Archil MicroVMs (requires Archil key)')
    environment.add_argument('--replay', nargs='?', const='release-validation',
                             choices=('release-validation',),
                             help='Read historical evidence without API calls (default: release aggregate cloud sample)')
    parser.add_argument('--agent', choices=('aggregate', 'deterministic', 'llm'),
                        help='Decision provider (default: aggregate; llm requires model configuration)')
    parser.add_argument('--request', help='Starting request (default: investigate account 1024)')
    parser.add_argument('--scenario', choices=('baseline', *SCENARIOS))
    parser.add_argument('--rows', type=int, help='Random rows for baseline source (default: 100000)')
    parser.add_argument('--verification', choices=('strict', 'targeted'),
                        help='Default: strict locally, targeted in cloud; coverage is recorded')
    parser.add_argument('--resource-policy', choices=('fixed', 'adaptive'), help='Default: adaptive')
    parser.add_argument('--allowed-accounts', help='Trusted comma-separated account grants')
    for name in ('rounds', 'accounts', 'resources', 'records', 'payload-bytes', 'depth', 'vcpu', 'memory-mib', 'allocation-units'):
        parser.add_argument('--max-' + name, type=int)
    parser.add_argument('--max-runtime-seconds', type=float)
    parser.add_argument('--out', default='report.json', help='Output JSON (default: report.json)')
    args = parser.parse_args(argv)
    if Path(args.out).resolve().is_relative_to((ROOT / 'benchmarks/results').resolve()):
        parser.error('Write new execution reports outside the curated historical evidence directory')
    if args.replay:
        if any(value is not None for key, value in vars(args).items() if key not in ('replay', 'out', 'cloud')):
            parser.error('Replay uses recorded settings; execution options cannot be applied to historical evidence')
        report = replay(args.replay)
    else:
        if args.workload == 'incident':
            if any(getattr(args, name) is not None for name in ('agent', 'request', 'scenario', 'rows', 'verification', 'allowed_accounts', 'max_accounts')):
                parser.error('Incident uses a registered rule-based diagnostic; financial/LLM options are not supported')
        elif args.incident_case is not None or args.diagnostic_trials is not None:
            parser.error('Incident fixture options require --workload incident')
        if args.rows is not None and (args.rows < 0 or args.scenario not in (None, 'baseline')):
            parser.error('--rows must be nonnegative and is only used by the baseline scenario')
        try:
            report = execute(args)
        except (ValueError, RuntimeError) as error:
            parser.error(str(error))
    Path(args.out).write_text(json.dumps(report, indent=2) + '\n')
    if args.replay:
        print(f'Historical replay: {args.replay}; no execution performed; report: {args.out}')
    else:
        print(f"{report['mode']}; strategy={report['agent']}; verification={report['verification_mode']}")
        print(f"{report['status']}: {report['reason']}; scope={report['scope']}; cleanup={report['cleanup']['verified']}")
        print(f'Report: {args.out}')
    return 0 if args.replay or report['status'] == 'completed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
