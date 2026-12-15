"""Independent structural and pool-capacity checks, without rerunning CPU trials."""

import hashlib
import json
import math

from microscope.policy import InvalidAction
from .scenario import CONFIG, DIAGNOSTIC, LOGS, SOURCE, SERVICE_SHA256

# Fixed known answer for the registered 50,000-iteration synthetic CPU workload.
CPU_CHECKSUM = '0de6b7f134c0da083d3fcd06be17ed008b7b699567c665a3a0606c4c0231b327'


def require(value):
    if not value:
        raise InvalidAction('incident_evidence_mismatch')


def verify(observation, data):
    stage = data['stage']
    common = {'stage', 'file_sha256', 'prior_artifacts', 'artifact'}
    extra = {'inspect': {'error_log_ids', 'component'},
             'diagnose': {'pool_size', 'concurrency', 'hypothesis'},
             'reproduce': {'parallel_trials', 'cpu_iterations', 'trials'}}[stage]
    require(type(observation) is dict and set(observation) == common | extra)
    require(observation['stage'] == stage)
    require(observation['file_sha256'] == {name: hashlib.sha256(content.encode()).hexdigest()
                                         for name, content in data['files'].items()})
    require(observation['prior_artifacts'] == data['prior_artifacts'])
    base = {key: value for key, value in observation.items() if key != 'artifact'}
    digest = hashlib.sha256(json.dumps(base, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    require(observation['artifact'] == {'key': f'incident-{stage}.json', 'sha256': digest})
    if stage == 'inspect':
        logs = [json.loads(line) for line in data['files'][LOGS].splitlines()]
        require(all(row['service'] == 'payments' and row['component'] == 'connection_pool'
                    and row['source_resource'] == SOURCE and row['config_resource'] == CONFIG for row in logs))
        errors = [row['id'] for row in logs if row['event'] == 'pool_acquire_timeout']
        require(observation['error_log_ids'] == errors)
        require(observation['component'] == ('connection_pool' if errors else None))
    else:
        require(hashlib.sha256(data['files'][SOURCE].encode()).hexdigest() == SERVICE_SHA256)
        config = json.loads(data['files'][CONFIG])
        require(set(config) == {'pool_size', 'concurrent_requests', 'acquire_timeout_ms'})
        require(type(config['pool_size']) is int and 1 <= config['pool_size'] <= 12)
        require(type(config['concurrent_requests']) is int and config['concurrent_requests'] == 12)
        require(type(config['acquire_timeout_ms']) is int and config['acquire_timeout_ms'] == 0)
        if stage == 'diagnose':
            require(type(observation['pool_size']) is int and observation['pool_size'] == config['pool_size'])
            require(type(observation['concurrency']) is int and observation['concurrency'] == config['concurrent_requests'])
            require(observation['hypothesis'] == ('pool_capacity_below_burst' if config['pool_size'] < 12 else 'unresolved'))
        else:
            spec = json.loads(data['files'][DIAGNOSTIC])
            require(type(observation['parallel_trials']) is int and observation['parallel_trials'] == spec['parallel_trials'])
            require(type(observation['cpu_iterations']) is int and observation['cpu_iterations'] == spec['cpu_iterations'] == 50000)
            trials = observation['trials']
            require(type(trials) is list and len(trials) == spec['parallel_trials'])
            for trial in trials:
                require(type(trial) is dict and set(trial) == {'before', 'after', 'elapsed_seconds'})
                elapsed = trial['elapsed_seconds']
                require(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= 0)
                for key, capacity in (('before', config['pool_size']), ('after', spec['concurrency'])):
                    outcome = trial[key]
                    require(type(outcome) is dict and set(outcome) == {'pool_size', 'requests', 'timeouts'})
                    require(type(outcome['pool_size']) is int and outcome['pool_size'] == capacity)
                    requests = outcome['requests']
                    require(type(requests) is list and len(requests) == spec['concurrency'])
                    for index, request in enumerate(requests):
                        require(type(request) is dict and set(request) == {'request', 'acquired', 'checksum'})
                        require(type(request['request']) is int and request['request'] == index)
                        require(type(request['acquired']) is bool)
                        require(request['checksum'] == (CPU_CHECKSUM if request['acquired'] else None))
                    successes = sum(request['acquired'] for request in requests)
                    require(successes == min(capacity, spec['concurrency']))
                    require(type(outcome['timeouts']) is int and outcome['timeouts'] == spec['concurrency'] - successes)
    return {'mode': 'diagnostic', 'status': 'passed', 'file_hashes_checked': True,
            'prior_artifact_digests_checked': True, 'full_computation_repeated': False,
            'method': 'source_membership_and_independent_capacity_invariants',
            'limitation': 'Checks the registered synthetic harness; not production root-cause proof or hardware attestation.'}
