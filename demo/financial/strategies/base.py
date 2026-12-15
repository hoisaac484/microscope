"""Financial decision provider interface."""

from typing import Protocol

class DecisionProvider(Protocol):
    """Propose one action; only the controller may approve or execute it."""

    name: str

    def decide(self, context: dict, timeout_seconds: float) -> dict:
        ...
