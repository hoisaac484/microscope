"""Shared setup, measurements, redaction, and cleanup for opt-in cloud tests."""

import hashlib
import json
import os
import re
import shlex
import statistics
import sys
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load_sdk():
    """Load only Archil settings from .env, without executing shell commands."""
    environment_file = ROOT / '.env'
    if environment_file.exists():
        for line in environment_file.read_text().splitlines():
            line = line.strip()
            if line.startswith('export '):
                line = line[7:].lstrip()
            name, separator, value = line.partition('=')
            name = name.strip()
            if separator and name in ('ARCHIL_API_KEY', 'ARCHIL_REGION'):
                parts = shlex.split(value, comments=True)
                if len(parts) != 1:
                    raise ValueError('Invalid Archil setting in .env')
                os.environ.setdefault(name, parts[0])
    if not os.environ.get('ARCHIL_API_KEY'):
        raise RuntimeError('Set ARCHIL_API_KEY locally before running cloud tests')
    os.environ.setdefault('ARCHIL_REGION', 'aws-us-east-1')
    import archil
    return archil


def redacted(value):
    """Remove management credentials and disk identifiers from public evidence."""
    text = json.dumps(value)
    secret = os.environ.get('ARCHIL_API_KEY')
    if secret:
        text = text.replace(json.dumps(secret)[1:-1], '[REDACTED]')
    text = re.sub(r'dsk-[A-Za-z0-9_-]+', '[DISK ID REDACTED]', text)
    return json.loads(text)


def save_report(path, report):
    """Write evidence atomically, including failures and cleanup outcomes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(redacted(report), indent=2) + '\n')
    temporary.replace(path)


def metadata(experiment):
    """Record the environment and exact code fingerprints used for this run."""
    return {
        'experiment': experiment,
        'started_at_utc': datetime.now(timezone.utc).isoformat(),
        'local_python': sys.version.split()[0],
        'archil_sdk': version('archil'),
        'region': os.environ['ARCHIL_REGION'],
        'image': 'python:3.13',
        'code_sha256': {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(ROOT.glob('*.py'))
        },
        'billing_units': None,
        'billing_note': 'Actual billed units and costs were not retrieved.',
        'samples': [],
    }


def summary(values):
    """Describe a small sample without presenting a misleading p95."""
    return {
        'n': len(values),
        'median': statistics.median(values),
        'min': min(values),
        'max': max(values),
    }


class DiskPool:
    """Own only disks created by this run; record and verify their deletion."""

    def __init__(self, archil, report):
        self.archil = archil
        self.report = report
        self.disks = []
        self.inventory = []
        private_directory = ROOT / '.venv'
        private_directory.mkdir(exist_ok=True)
        self.inventory_path = private_directory / f'phase2-resources-{uuid.uuid4().hex}.json'
        self.report['resources'] = []

    def persist(self):
        self.inventory_path.write_text(json.dumps(self.inventory, indent=2))
        self.inventory_path.chmod(0o600)

    def create(self, label):
        name = f'microscope-phase2-{uuid.uuid4().hex[:12]}'
        record = {'label': label, 'name': name, 'status': 'creation_pending'}
        self.inventory.append(record)
        self.persist()
        started = time.perf_counter()
        disk = self.archil.create_disk(name=name).disk
        record.update(id=disk.id, status='created')
        self.disks.append((disk, record))
        public_record = {
            'label': label,
            'create_s': time.perf_counter() - started,
            'cleanup_verified': False,
        }
        self.report['resources'].append(public_record)
        self.persist()
        return disk, public_record

    def close(self):
        """Never list or delete pre-existing account resources."""
        for disk, record in reversed(self.disks):
            public = next(r for r in self.report['resources'] if r['label'] == record['label'])
            started = time.perf_counter()
            try:
                disk.delete()
                try:
                    self.archil.get_disk(disk.id)
                except self.archil.ArchilError as error:
                    if error.status != 404:
                        raise
                else:
                    raise RuntimeError('Deleted disk is still retrievable')
                record['status'] = 'deleted_verified_404'
                public['cleanup_verified'] = True
            except Exception as error:
                record['status'] = 'cleanup_failed'
                public['cleanup_error'] = type(error).__name__
            public['cleanup_s'] = time.perf_counter() - started
            self.persist()
        self.report['cleanup_verified'] = (
            len(self.inventory) == len(self.disks)
            and all(r['cleanup_verified'] for r in self.report['resources'])
        )


def execute(disk, command, cpus=1, memory_mib=2048, deny_network=True):
    """Run a bounded command, preserving API timing and observed wall time."""
    from archil import SandboxEgressPolicy, SandboxNetwork
    options = dict(base_image='python:3.13', vcpu_count=cpus, mem_size_mib=memory_mib)
    if deny_network:
        options['network'] = SandboxNetwork(egress=SandboxEgressPolicy(default='deny', allow=[]))
    started = time.perf_counter()
    result = disk.exec(command, **options)
    timing = {
        'wall_s': time.perf_counter() - started,
        'sdk_timing_ms': asdict(result.timing),
        'exit_code': result.exit_code,
    }
    if result.exit_code != 0:
        raise RuntimeError(f'Remote command failed ({result.exit_code}): {result.stderr[:2000]}')
    return result, timing


def run_experiment(name, output, operation):
    """Always save partial evidence and attempt cleanup when an experiment fails."""
    archil = load_sdk()
    report = metadata(name)
    pool = DiskPool(archil, report)
    try:
        operation(pool, report)
        report['status'] = 'passed'
    except Exception as error:
        report['status'] = 'failed'
        report['error'] = redacted(str(error))
        print(f'{name}: FAILED ({type(error).__name__})', flush=True)
    finally:
        pool.close()
        if not report['cleanup_verified']:
            report['status'] = 'failed'
        report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        save_report(output, report)
    print(f"{name}: {report['status']}; cleanup={report['cleanup_verified']}; report={output}", flush=True)
    return 0 if report['status'] == 'passed' else 1
