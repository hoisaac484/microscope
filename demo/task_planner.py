"""Propose one initial account using only a small, supported task catalog."""

from microscope.policy import InvalidAction, positive_integer
from .prompts import FIELDS, PLAN_SCHEMA, PLANNER_PROMPT, READY_PLAN_SCHEMA


def validate_plan(plan):
    if type(plan) is not dict or set(plan) != set(READY_PLAN_SCHEMA['properties']):
        raise InvalidAction('invalid_task_plan')
    if (plan['status'] not in ('ready', 'unsupported')
            or plan['table'] != 'transactions' or type(plan['fields']) is not list
            or len(plan['fields']) != len(FIELDS)
            or any(type(field) is not str for field in plan['fields'])
            or set(plan['fields']) != set(FIELDS)
            or plan['time_window'] != 'all_available'
            or plan['tool_profile'] != 'transaction_summary'):
        raise InvalidAction('unsupported_task_plan')
    for field in ('objective', 'reason'):
        if type(plan[field]) is not str or not plan[field].strip() or len(plan[field]) > 1000:
            raise InvalidAction('invalid_task_description')
    if ((plan['status'] == 'ready' and not positive_integer(plan['target']))
            or (plan['status'] == 'unsupported' and plan['target'] is not None)):
        raise InvalidAction('invalid_task_target')
    return plan


def plan_diagnostics(plan, accepted, reason):
    """Retain bounded categories only, never rejected text or actual target values."""
    status = plan.get('status') if type(plan) is dict else None
    if type(status) is not str or status not in ('ready', 'unsupported'):
        status = 'invalid_or_missing'
    if type(plan) is not dict or 'target' not in plan:
        target_type = 'missing'
    else:
        target_type = {type(None): 'null', bool: 'bool', int: 'int', float: 'float',
                       str: 'str', list: 'list', dict: 'dict'}.get(type(plan['target']), 'other')
    return {'accepted': accepted, 'reason': reason,
            'returned_status': status, 'target_type': target_type}


class TaskPlanner:
    def __init__(self, client):
        self.client = client
        self.validation = None

    def plan(self, request, timeout_seconds):
        self.validation = None
        if type(request) is not str or not request.strip() or len(request) > 4096:
            raise InvalidAction('invalid_task_request')
        context = {'request': request, 'catalog': {
            'table': 'transactions', 'fields': FIELDS,
            'time_window': 'all_available', 'tool_profile': 'transaction_summary',
            'initial_accounts': 1,
        }}
        call_index = len(self.client.calls)
        response = self.client.complete('task_plan', PLANNER_PROMPT, context, PLAN_SCHEMA, timeout_seconds)
        plan = response.get('plan') if type(response) is dict else None
        try:
            if type(response) is not dict or set(response) != {'plan'}:
                raise InvalidAction('invalid_task_plan_envelope')
            validated = validate_plan(plan)
        except InvalidAction as error:
            self.validation = plan_diagnostics(plan, False, str(error))
            raise
        else:
            self.validation = plan_diagnostics(plan, True, 'valid_task_plan')
            return validated
        finally:
            # Transport completion and application validation are separate outcomes.
            if len(self.client.calls) > call_index:
                self.client.calls[call_index]['validation'] = self.validation
