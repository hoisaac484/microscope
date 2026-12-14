"""Controller-side decision contract shared by deterministic and LLM strategies."""

import json
from typing import Protocol

from microscope.policy import InvalidAction

MAX_JSON_BYTES = 64 * 1024


def strict_json(output):
    """Parse bounded JSON without duplicate keys or non-finite numbers."""
    if not isinstance(output, bytes) or len(output) > MAX_JSON_BYTES:
        raise InvalidAction('invalid_json_size')

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result

    def reject(value):
        raise ValueError('non-finite number')

    try:
        return json.loads(output, object_pairs_hook=unique, parse_constant=reject)
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidAction('invalid_json') from None


class DecisionProvider(Protocol):
    """Propose one action; only the controller may approve or execute it."""

    name: str

    def decide(self, context: dict, timeout_seconds: float) -> dict:
        ...
