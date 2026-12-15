"""Incident adapter for the same Controller used by the financial workload."""

import json
from copy import deepcopy

from demo.strategies.base import strict_json
from microscope.policy import InvalidAction
from microscope.workload import Expansion
from .broker import FileBroker, source_digest
from .scenario import DIAGNOSTIC
from .strategy import IncidentStrategy, validate_action
from .verification import verify


class IncidentWorkload:
    worker = 'incident'

    def __init__(self, root, *, policy=None, strategy=None):
        self.root, self.policy = root, policy
        self.strategy = strategy if strategy is not None else IncidentStrategy()
        self.broker = None
        self.pending_event = None
        self.artifacts = {}

    def initial_report(self, backend):
        return {'mode': backend.mode, 'workload': 'software_failure_investigation',
                'status': 'running', 'reason': None, 'agent': self.strategy.name,
                'verification_mode': 'diagnostic', 'stages': [], 'policy_events': [],
                'findings': None, 'diagnostic_verified': False, 'investigation_complete': None,
                'objective': 'Reproduce the synthetic payment pool failure and test a configuration counterfactual',
                'limitations': ['Synthetic service only; the test does not diagnose a real company incident.',
                                'The counterfactual is isolated; no source or production configuration is changed.',
                                'Requested profiles are not measured hardware allocations or billing records.']}

    def source_digest(self):
        return source_digest(self.root)

    def start(self, budget, resource_planner, report):
        self.budget = budget
        self.broker = FileBroker(self.root, budget, self.policy)
        return self.broker.snapshot('inspect', {})

    def resource_inputs(self, snapshot):
        data, payload, counters = snapshot
        tasks = 1
        workload = 'incident_inspection'
        if data['stage'] == 'reproduce':
            spec = json.loads(data['files'][DIAGNOSTIC])
            if (type(spec) is not dict or set(spec) != {'parallel_trials', 'concurrency', 'cpu_iterations', 'version'}
                    or type(spec['parallel_trials']) is not int or spec['parallel_trials'] not in (1, 2, 4)
                    or type(spec['concurrency']) is not int or spec['concurrency'] != 12
                    or type(spec['cpu_iterations']) is not int or spec['cpu_iterations'] != 50000
                    or type(spec['version']) is not int or spec['version'] != 1):
                raise InvalidAction('unregistered_diagnostic_workload')
            workload, tasks = 'incident_reproduction', spec['parallel_trials']
        return {'records': counters['records'], 'payload_bytes': len(payload),
                'workload': workload, 'parallel_tasks': tasks}

    def process(self, output, snapshot, stage, report):
        data = snapshot[0]
        observation = strict_json(output)
        stage['verification'] = verify(observation, data)
        stage['observation'] = deepcopy(observation)
        self.budget.check_runtime()
        action = validate_action(self.strategy.decide(deepcopy(observation)))
        self.budget.check_runtime()
        stage.update(status='completed', phase=data['stage'], action=action)
        artifact = observation['artifact']
        self.artifacts[artifact['key']] = artifact['sha256']
        if action['action'] == 'finish':
            if data['stage'] == 'inspect' and not observation['error_log_ids']:
                report.update(status='completed', reason='no_timeout_observed',
                              findings={'cause': None, 'scope': 'approved_log_sample_only'})
                return None
            if data['stage'] != 'reproduce':
                raise InvalidAction('incident_premature_finish')
            report.update(status='completed', reason='synthetic_failure_reproduced', diagnostic_verified=True,
                          investigation_complete=True,
                          findings={'cause': 'pool_capacity_below_concurrent_burst',
                                    'pool_size': observation['trials'][0]['before']['pool_size'],
                                    'counterfactual_pool_size': observation['trials'][0]['after']['pool_size'],
                                    'timeouts_before': [trial['before']['timeouts'] for trial in observation['trials']],
                                    'timeouts_after': [trial['after']['timeouts'] for trial in observation['trials']],
                                    'scope': 'registered_synthetic_burst_harness_only',
                                    'production_fix_applied': False})
            return None
        if action['action'] == 'escalate':
            report.update(status='escalated', reason='diagnostic_requires_review')
            return None
        self.pending_event = {'round': self.budget.rounds_used, 'resources': action['resources'],
                              'evidence': action['evidence'], 'approved': False}
        report['policy_events'].append(self.pending_event)
        scope, proposed = self.broker.propose(action, data, observation, self.artifacts)

        def commit():
            self.broker.scope = scope
            self.pending_event.update(approved=True, reason='authorized_file_evidence')
            self.pending_event = None

        return Expansion(proposed, commit)

    def finalize(self, report):
        report['scope'] = sorted(self.broker.scope) if self.broker else []
        report['artifacts'] = dict(self.artifacts)
        observed = [stage.get('observation', {}) for stage in report['stages']]
        report['persistent_artifacts_verified'] = sorted({key for item in observed
                                                         for key in item.get('prior_artifacts', {})})
        report['customer_resources_provisioned'] = any(
            name.startswith('customers/') for stage in report['stages'] for name in stage['scope'])

    def close(self):
        pass
