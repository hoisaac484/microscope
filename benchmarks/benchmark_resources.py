"""Compare 1/2/4-vCPU profiles with the exact same synthetic worker payload."""

import argparse
import json
import time

from .benchmark import MeasuredCloud
from .cloud_test_support import ROOT, run_experiment, summary


def make_dataset(records):
    """Build a fixed worker workload, independent of the source database size."""
    return {'target': 1024, 'transactions': [
        {'id': index + 1, 'sender': 1024 if index % 2 == 0 else 2088,
         'recipient': 2088 if index % 2 == 0 else 3000,
         'amount_cents': 150000 if index % 2 == 0 else 140000}
        for index in range(records)
    ]}


def experiment(pool, report, repetitions, records):
    data = make_dataset(records)
    profiles = [(1, 2048), (2, 4096), (4, 8192)]
    report.update(
        repetitions=repetitions, worker_records=records,
        payload_bytes=len(json.dumps(data).encode()),
        profiles=[{'vcpu': cpu, 'memory_mib': memory} for cpu, memory in profiles],
        limitations=[
            'CPU and RAM change together; their individual effects are not isolated.',
            'This Python worker is single-process and does not parallelize across CPUs.',
            'Three samples per profile are exploratory; image cache state is unknown.',
            'One reused disk; identical payload uploaded before every execution.',
            'Peak RSS includes the Python telemetry wrapper and worker.',
        ],
    )
    backend = MeasuredCloud(pool, 'resource-benchmark')
    for repetition in range(repetitions):
        # Rotate profile order between repetitions.
        order = profiles[repetition % 3:] + profiles[:repetition % 3]
        for cpus, memory in order:
            backend.cpus, backend.memory_mib = cpus, memory
            sample = {'vcpu': cpus, 'memory_mib': memory, 'repetition': repetition + 1}
            report['samples'].append(sample)
            print(f'Resource benchmark: vcpu={cpus}, memory={memory}, repetition={repetition + 1}', flush=True)
            started = time.perf_counter()
            result = backend.run(None, data, 2, require_previous=False)
            sample['total_s'] = time.perf_counter() - started
            sample['measurement'] = backend.measurements[-1]
            # Independent arithmetic baseline for this deliberately regular fixture.
            correct = (
                result['outgoing_cents'] == ((records + 1) // 2) * 150000
                and result['downstream_outgoing_cents'] == (records // 2) * 140000
                and result['visible_transactions'] == records
            )
            sample['baseline_match'] = correct
            if not correct:
                raise RuntimeError('Resource workload differs from its arithmetic baseline')
    report['summary_by_vcpu'] = {}
    for cpus, _ in profiles:
        samples = [sample for sample in report['samples'] if sample['vcpu'] == cpus]
        report['summary_by_vcpu'][str(cpus)] = {
            'total_s': summary([sample['total_s'] for sample in samples]),
            'exec_wall_s': summary([sample['measurement']['execution']['wall_s'] for sample in samples]),
            'worker_s': summary([sample['measurement']['observed']['worker_elapsed_s'] for sample in samples]),
            'peak_rss_kib': summary([sample['measurement']['observed']['process_peak_rss_kib'] for sample in samples]),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--records', type=int, default=100000)
    parser.add_argument('--out', default=str(ROOT / 'benchmarks/results/resources.json'))
    args = parser.parse_args()
    if args.repetitions < 1 or args.records < 1:
        parser.error('--repetitions and --records must be positive')
    return run_experiment('resource benchmark', args.out,
                          lambda pool, report: experiment(pool, report, args.repetitions, args.records))


if __name__ == '__main__':
    raise SystemExit(main())
