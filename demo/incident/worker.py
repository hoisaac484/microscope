"""Standalone trusted incident worker; only the pinned synthetic service may run.

Each invocation reads prior artifacts from the workspace itself. The Controller
supplies expected digests, never the prior result bytes. CPU-heavy concurrent
bursts run only during reproduction, in a bounded number of child processes.
"""

import argparse
import hashlib
import importlib.util
import json
import re
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

LOGS = 'logs/payment.jsonl'
SOURCE = 'source/payment_service.py'
CONFIG = 'config/payment.json'
DIAGNOSTIC = 'diagnostics/burst.json'
APPROVED = {LOGS, SOURCE, CONFIG, DIAGNOSTIC}
SERVICE_SHA256 = '37555dda420c84ca8f973d6d27345e9bd13cc01f740063472b3ca61ff37c34e1'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def load_service(path):
    # Never execute arbitrary source, even when a caller grants a new file.
    if digest(Path(path).read_bytes()) != SERVICE_SHA256:
        raise ValueError('unregistered_service_source')
    spec = importlib.util.spec_from_file_location('synthetic_payment_service', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PaymentService


def burst(service_path, pool_size, concurrency, iterations):
    service = load_service(service_path)(pool_size)
    attempted = Barrier(concurrency)

    def request(index):
        acquired = service.acquire()
        try:
            # Hold successful acquisitions until every request has attempted one.
            # This avoids timing-based expectations about which requests win.
            attempted.wait(timeout=10)
            checksum = (hashlib.pbkdf2_hmac('sha256', b'synthetic-payment', b'incident-demo', iterations).hex()
                        if acquired else None)
            return {'request': index, 'acquired': acquired, 'checksum': checksum}
        finally:
            if acquired:
                service.release()

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        requests = list(executor.map(request, range(concurrency)))
    return {'pool_size': pool_size, 'requests': requests,
            'timeouts': sum(not item['acquired'] for item in requests)}


def diagnostic_trial(arguments):
    service_path, config, spec = arguments
    started = time.perf_counter()
    before = burst(service_path, config['pool_size'], spec['concurrency'], spec['cpu_iterations'])
    after = burst(service_path, spec['concurrency'], spec['concurrency'], spec['cpu_iterations'])
    return {'before': before, 'after': after, 'elapsed_seconds': time.perf_counter() - started}


def investigate(data, work):
    work = work.resolve()
    stage = data['stage']
    if stage not in ('inspect', 'diagnose', 'reproduce'):
        raise ValueError('unknown_incident_stage')
    files = data['files']
    if set(files) - APPROVED or set(files) != set(data['scope']):
        raise ValueError('unapproved_input_path')
    prior = {}
    for key, expected in data['prior_artifacts'].items():
        if not re.fullmatch(r'incident-(inspect|diagnose)\.json', key):
            raise ValueError('invalid_artifact_key')
        path = work / key
        if path.is_symlink() or digest(path.read_bytes()) != expected:
            raise ValueError('persistent_artifact_mismatch')
        prior[key] = expected
    hashes = {}
    for name, content in files.items():
        path = work / 'approved' / name
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            raise ValueError('symlink_in_workspace')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        hashes[name] = digest(content.encode())
    result = {'stage': stage, 'file_sha256': hashes, 'prior_artifacts': prior}
    logs = [json.loads(line) for line in files[LOGS].splitlines()]
    failures = [row['id'] for row in logs if row['event'] == 'pool_acquire_timeout']
    if stage == 'inspect':
        result.update(error_log_ids=failures, component='connection_pool' if failures else None)
    elif stage == 'diagnose':
        if digest(files[SOURCE].encode()) != SERVICE_SHA256:
            raise ValueError('unregistered_service_source')
        config = json.loads(files[CONFIG])
        result.update(pool_size=config['pool_size'], concurrency=config['concurrent_requests'],
                      hypothesis='pool_capacity_below_burst' if config['pool_size'] < config['concurrent_requests'] else 'unresolved')
    else:
        config, spec = json.loads(files[CONFIG]), json.loads(files[DIAGNOSTIC])
        if (set(spec) != {'parallel_trials', 'concurrency', 'cpu_iterations', 'version'}
                or type(spec['parallel_trials']) is not int or spec['parallel_trials'] not in (1, 2, 4)
                or spec['concurrency'] != 12 or spec['cpu_iterations'] != 50000 or spec['version'] != 1
                or type(config['pool_size']) is not int or not 1 <= config['pool_size'] <= 12
                or config['acquire_timeout_ms'] != 0):
            raise ValueError('unsupported_diagnostic_spec')
        args = (str(work / 'approved' / SOURCE), config, spec)
        with ProcessPoolExecutor(max_workers=spec['parallel_trials']) as executor:
            trials = list(executor.map(diagnostic_trial, [args] * spec['parallel_trials']))
        result.update(parallel_trials=spec['parallel_trials'], cpu_iterations=spec['cpu_iterations'], trials=trials)
    artifact = canonical(result)
    key = f'incident-{stage}.json'
    (work / key).write_bytes(artifact)
    result['artifact'] = {'key': key, 'sha256': digest(artifact)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('--observe', action='store_true')
    parser.add_argument('--execution-id')
    args = parser.parse_args()
    if args.execution_id and not re.fullmatch(r'[0-9a-f]{32}', args.execution_id):
        parser.error('Invalid execution ID')
    path = Path(args.input)
    result = investigate(json.loads(path.read_text()), path.parent)
    output = path.with_name('result.json')
    if args.execution_id:
        output = path.with_name(f'result-{args.execution_id}.json')
        result = {'execution_id': args.execution_id, 'observation': result}
    output.write_text(json.dumps(result))


if __name__ == '__main__':
    main()
