"""LLM strategy consumes computed approved evidence on the controller only."""

from microscope.policy import InvalidAction, validate_action
from demo.financial.prompts import DECISION_PROMPT, decision_schema


class LLMDecisionProvider:
    name = 'llm'

    def __init__(self, client):
        self.client = client

    def decide(self, context, timeout_seconds):
        result = self.client.complete('workspace_decision', DECISION_PROMPT, context,
                                      decision_schema(context['approved_scope']), timeout_seconds)
        if type(result) is not dict or set(result) != {'decision'}:
            raise InvalidAction('invalid_decision_envelope')
        action = validate_action(result['decision'])
        if action['action'] not in ('request_data', 'finish', 'escalate'):
            raise InvalidAction('unsupported_agent_action')
        return action
