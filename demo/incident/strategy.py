"""Rule-based, evidence-dependent incident decisions; never arbitrary commands."""

from microscope.policy import InvalidAction
from .scenario import CONFIG, DIAGNOSTIC, SOURCE


def validate_action(action):
    if type(action) is not dict or type(action.get('action')) is not str:
        raise InvalidAction('invalid_incident_action')
    fields = {'request_resources': {'action', 'resources', 'evidence', 'reason'},
              'finish': {'action', 'reason'}, 'escalate': {'action', 'reason'}}
    kind = action['action']
    if kind not in fields or set(action) != fields[kind]:
        raise InvalidAction('unsupported_incident_action_fields')
    if type(action['reason']) is not str or not action['reason'].strip() or len(action['reason']) > 1000:
        raise InvalidAction('invalid_incident_reason')
    if kind == 'request_resources':
        for key in ('resources', 'evidence'):
            values = action[key]
            if (type(values) is not list or not 1 <= len(values) <= 32
                    or any(type(value) is not str or not value or len(value) > 128 for value in values)
                    or len(set(values)) != len(values)):
                raise InvalidAction('invalid_incident_request')
    return action


class IncidentStrategy:
    name = 'incident_rules'

    def decide(self, observation):
        if observation['stage'] == 'inspect':
            if not observation['error_log_ids']:
                return {'action': 'finish', 'reason': 'No pool timeouts in the approved log sample'}
            return {'action': 'request_resources', 'resources': [SOURCE, CONFIG],
                    'evidence': observation['error_log_ids'], 'reason': 'Inspect the component referenced by timeout logs'}
        if observation['stage'] == 'diagnose':
            if observation['hypothesis'] != 'pool_capacity_below_burst':
                return {'action': 'escalate', 'reason': 'The registered diagnostic does not explain these logs'}
            return {'action': 'request_resources', 'resources': [DIAGNOSTIC], 'evidence': [SOURCE, CONFIG],
                    'reason': 'Reproduce pool exhaustion and test an isolated configuration counterfactual'}
        return {'action': 'finish', 'reason': 'The bounded reproduction and counterfactual have been checked'}
