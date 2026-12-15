"""Trusted workload adapters and the fixed worker registry.

Adapters own domain schemas, evidence checks, and scoped data access. The shared
Controller owns execution, resource reservations, deadlines, and cleanup.
"""

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass
class Expansion:
    """A proposed snapshot; commit is called only after every budget check."""

    snapshot: tuple
    commit: Callable[[], None]


class Workload(Protocol):
    worker: str
    pending_event: dict | None

    def initial_report(self, backend): ...
    def source_digest(self): ...
    def start(self, budget, resource_planner, report): ...
    def resource_inputs(self, snapshot): ...
    def process(self, output, snapshot, stage, report): ...
    def finalize(self, report): ...
    def close(self): ...


def worker_path(name):
    """Return only a registered, repository-owned worker; never a supplied path."""
    programs = {'financial': 'demo/financial/worker.py', 'incident': 'demo/incident/worker.py'}
    if type(name) is not str or name not in programs:
        raise ValueError('Unknown registered worker')
    return programs[name]
