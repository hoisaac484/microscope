"""Propose one initial account using only a small, supported task catalog."""

from core.policy import InvalidAction, positive_integer
from .prompts import FIELDS, PLAN_SCHEMA, PLANNER_PROMPT


def validate_plan(plan):
    if type(plan) is not dict or set(plan) != set(PLAN_SCHEMA['properties']):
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


class TaskPlanner:
    def __init__(self, client):
        self.client = client

    def plan(self, request, timeout_seconds):
        if type(request) is not str or not request.strip() or len(request) > 4096:
            raise InvalidAction('invalid_task_request')
        context = {'request': request, 'catalog': {
            'table': 'transactions', 'fields': FIELDS,
            'time_window': 'all_available', 'tool_profile': 'transaction_summary',
            'initial_accounts': 1,
        }}
        return validate_plan(self.client.complete('task_plan', PLANNER_PROMPT, context,
                                                 PLAN_SCHEMA, timeout_seconds))
