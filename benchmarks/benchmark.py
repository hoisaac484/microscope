"""Repeat the unchanged two-round demo across four synthetic source sizes."""

import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from benchmarks import legacy as microscope
from .cloud_test_support import ROOT, execute, run_experiment, summary


class MeasuredCloud:
    """Measure uploads, execution, downloads, and resources around the same worker."""

    def __init__(self, pool, label, cpus=1, memory_mib=2048):
        self.disk, self.resource_record = pool.create(label)
        self.cpus = cpus
        self.memory_mib = memory_mib
        self.measurements = []

    def run(self, work, data, stage, require_previous=None):
        """Match Cloud.run's interface so demo() keeps all its existing logic."""
        if require_previous is None:
            require_previous = stage == 2
        measurement = {'stage': stage, 'records': len(data['transactions'])}
        self.measurements.append(measurement)
        payload = json.dumps(data).encode()
        measurement['payload_bytes'] = len(payload)
        measurement['payload_sha256'] = hashlib.sha256(payload).hexdigest()
        started = time.perf_counter()
        self.disk.put_object('data.json', payload)
        self.disk.put_object('worker.py', (ROOT / 'demo' / 'financial' / 'worker.py').read_bytes())
        self.disk.put_object('benchmark_probe.py', (ROOT / 'benchmarks' / 'benchmark_probe.py').read_bytes())
        measurement['upload_s'] = time.perf_counter() - started

        _, measurement['execution'] = execute(
            self.disk, f'python3 /mnt/archil/benchmark_probe.py {stage} {int(require_previous)}',
            cpus=self.cpus, memory_mib=self.memory_mib,
        )
        started = time.perf_counter()
        result = json.loads(self.disk.get_object('result.json'))
        measurement['observed'] = json.loads(self.disk.get_object('metrics.json'))
        measurement['download_s'] = time.perf_counter() - started
        observed = measurement['observed']
        measurement['requested_resources_observed'] = (
            observed['cpu_count'] == self.cpus
            and observed['cpu_affinity_count'] == self.cpus
            and self.memory_mib * 0.85 <= observed['memory_total_mib'] <= self.memory_mib
        )
        if not measurement['requested_resources_observed']:
            raise RuntimeError('Observed CPU or memory does not match the requested profile')
        return result


def experiment(pool, report, repetitions):
    report.update(
        repetitions=repetitions,
        source_random_rows=[1000, 10000, 100000, 1000000],
        requested_profile={'vcpu': 1, 'memory_mib': 2048},
        method='Original demo() with a measured backend; original worker.py unchanged.',
        limitations=[
            'Three samples per group are exploratory; no p95 or cost advantage claim.',
            'Fresh disk per run; image cache state is unknown and not controlled.',
            'Timing includes a telemetry wrapper and is not identical to production timing.',
            'SDK timing may include client-side fallback estimation; see Archil ExecTiming.',
        ],
    )
    # Interleave source sizes across repetitions to reduce chronological bias.
    for repetition in range(repetitions):
        for rows in report['source_random_rows']:
            sample = {'random_rows': rows, 'repetition': repetition + 1}
            report['samples'].append(sample)
            print(f'Source benchmark: rows={rows}, repetition={repetition + 1}', flush=True)
            with tempfile.TemporaryDirectory() as temporary:
                database = Path(temporary) / 'mother.db'
                started = time.perf_counter()
                microscope.seed(database, rows)
                sample['seed_s'] = time.perf_counter() - started
                started = time.perf_counter()
                backend = MeasuredCloud(pool, f'source-{rows}-r{repetition + 1}')
                sample['stages'] = backend.measurements
                with patch.object(microscope, 'Cloud', return_value=backend):
                    result = microscope.demo(database, 'investigate customer 1024', cloud=True)
                sample['end_to_end_s'] = time.perf_counter() - started
                sample['disk_create_s'] = backend.resource_record['create_s']
                # demo's backend setup only measured the patched constructor lookup.
                # Retain independently measured disk creation instead.
                result['timings'].pop('backend_setup_s')
                result.pop('retained_cloud_disk')
                sample['report'] = result
                if not result['baseline_match'] or not result['source_unchanged']:
                    raise RuntimeError('Independent SQL or source integrity check failed')
                if [event['approved'] for event in result['policy_events']] != [True, False, False]:
                    raise RuntimeError('Policy decisions changed')
    report['summary_by_source_rows'] = {}
    for rows in report['source_random_rows']:
        samples = [sample for sample in report['samples'] if sample['random_rows'] == rows]
        report['summary_by_source_rows'][str(rows)] = {
            'source_transactions': rows + 2,
            'stage_records': [stage['records'] for stage in samples[0]['stages']],
            'end_to_end_s': summary([sample['end_to_end_s'] for sample in samples]),
            'disk_create_s': summary([sample['disk_create_s'] for sample in samples]),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--out', default=str(ROOT / 'benchmarks/runs/source-sizes.json'))
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error('--repetitions must be positive')
    return run_experiment('source-size benchmark', args.out,
                          lambda pool, report: experiment(pool, report, args.repetitions))


if __name__ == '__main__':
    raise SystemExit(main())
