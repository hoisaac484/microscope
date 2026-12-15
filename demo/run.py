"""Run financial or software-incident workloads with optional cloud compute.

Defaults: local simulation, aggregate-payment strategy, adaptive resource plans,
strict verification, and automatic cleanup. No API keys are needed locally.
Incident mode uses fixed diagnostic rules and does not support LLM decisions.
"""

import argparse
import json
from pathlib import Path

from microscope.configuration import ROOT
from .financial.scenarios import SCENARIOS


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
    """Dispatch to an application without importing its optional strategy early."""
    if args.workload == 'incident':
        from .incident.run import execute as execute_workload
    else:
        from .financial.run import execute as execute_workload
    from .progress import TerminalProgress
    return execute_workload(args, progress=None if args.quiet else TerminalProgress())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quiet', action='store_true', help='Show only the final summary, without live progress')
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
        if any(value is not None for key, value in vars(args).items() if key not in ('replay', 'out', 'cloud', 'quiet')):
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
