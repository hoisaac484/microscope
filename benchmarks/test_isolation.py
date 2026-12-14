"""Opt-in isolation experiment: matched network controls and bounded data probes."""

import argparse
import hashlib
import json
import os
import socket
import tempfile
import uuid
from pathlib import Path

from .cloud_test_support import ROOT, execute, run_experiment
from microscope import Broker, seed


def experiment(pool, report):
    """Use only new synthetic task disks; retain no source database in the cloud."""
    report['limitations'] = [
        'Tests selected paths, environment variables, and two HTTPS routes only.',
        'No cross-tenant API authorization or general sandbox-escape audit.',
        'SQLite has no source password; a synthetic controller credential is used.',
        'example.com is a public test endpoint, not an endpoint we operate.',
    ]
    task_disk, _ = pool.create('isolation-task')
    other_disk, _ = pool.create('isolation-other-task')
    marker = uuid.uuid4().hex
    other_disk.put_object('other-task.txt', marker.encode())
    result, timing = execute(other_disk, "python3 -c \"from pathlib import Path; print(Path('/mnt/archil/other-task.txt').read_text())\"")
    if result.stdout.strip() != marker:
        raise RuntimeError('Other disk positive control failed')
    report['other_disk_positive_control'] = timing

    with tempfile.TemporaryDirectory() as temporary:
        database = Path(temporary) / 'mother.db'
        seed(database, 100000)
        broker = Broker(database, 1024)
        try:
            if not broker.expand('transactions', 2088):
                raise RuntimeError('Fixture expansion failed')
            data = broker.extract()
        finally:
            broker.close()
        os.environ['MICROSCOPE_SOURCE_CREDENTIAL'] = uuid.uuid4().hex
        config = {
            'endpoint_ipv4': socket.gethostbyname('example.com'),
            'other_disk_id': other_disk.id,
            'controller_db_path': str(database),
            'controller_secret_hashes': [hashlib.sha256(os.environ[name].encode()).hexdigest()
                for name in ('ARCHIL_API_KEY', 'MICROSCOPE_SOURCE_CREDENTIAL')],
        }
        try:
            task_disk.put_object('data.json', json.dumps(data).encode())
            task_disk.put_object('probe-config.json', json.dumps(config).encode())
            task_disk.put_object('isolation_probe.py', (ROOT / 'benchmarks' / 'isolation_probe.py').read_bytes())
            for label, deny in [('control_before', False), ('deny_egress', True), ('control_after', False)]:
                print(f'Isolation: {label}', flush=True)
                result, timing = execute(task_disk, 'python3 /mnt/archil/isolation_probe.py', deny_network=deny)
                evidence = json.loads(result.stdout)
                report['samples'].append({'label': label, 'timing': timing, 'evidence': evidence})
        finally:
            os.environ.pop('MICROSCOPE_SOURCE_CREDENTIAL', None)

    expected_files = ['data.json', 'isolation_probe.py', 'probe-config.json']
    for sample in report['samples']:
        evidence = sample['evidence']
        if (evidence['visible_records'] != len(data['transactions'])
                or evidence['salary_key_present'] or evidence['unexpected_transaction_fields']
                or evidence['unapproved_records'] or evidence['readable_forbidden_path_indices']
                or evidence['controller_secret_in_environment'] or evidence['credential_environment_names']
                or evidence['visible_files'] != expected_files):
            raise RuntimeError(f"Data/credential/workspace probe failed: {sample['label']}")
        expected_reachable = sample['label'] != 'deny_egress'
        if any(probe['reachable'] != expected_reachable for probe in evidence['network'].values()):
            raise RuntimeError(f"Network comparison failed or inconclusive: {sample['label']}")
    report['checks'] = dict(data=True, credentials=True, workspace_paths=True, network_controls=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', default=str(ROOT / 'benchmarks/results/isolation.json'))
    args = parser.parse_args()
    return run_experiment('isolation', args.out, experiment)


if __name__ == '__main__':
    raise SystemExit(main())
