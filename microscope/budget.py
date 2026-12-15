"""Controller-owned workspace limits; worker actions cannot change these values."""

import math
import time
from dataclasses import asdict, dataclass


class BudgetExceeded(RuntimeError):
    """A stable reason code indicating which workspace limit was reached."""


@dataclass(frozen=True)
class WorkspaceBudget:
    max_rounds: int = 5
    max_accounts: int = 10
    max_records: int = 5000
    max_payload_bytes: int = 5_000_000
    max_runtime_seconds: float = 120
    max_depth: int = 3
    max_resources: int = 10

    def __post_init__(self):
        for name in ('max_rounds', 'max_accounts', 'max_resources', 'max_records', 'max_payload_bytes'):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f'Invalid budget: {name}')
        if type(self.max_depth) is not int or self.max_depth < 0:
            raise ValueError('Invalid budget: max_depth')
        runtime = self.max_runtime_seconds
        if type(runtime) not in (int, float) or not math.isfinite(runtime) or runtime <= 0:
            raise ValueError('Invalid budget: max_runtime_seconds')


class BudgetManager:
    """Count attempted executions and cumulative input bytes before dispatch.

    Records are a workload-defined high-water mark in monotonically expanding
    snapshots. File resources and financial accounts have separate scope caps.
    Repeated transfers count again toward the byte budget.
    """

    def __init__(self, limits=None, clock=time.monotonic):
        self.limits = limits if limits is not None else WorkspaceBudget()
        self.clock = clock
        self.started_at = clock()
        self.rounds_used = 0
        self.payload_bytes_used = 0
        self.records_exposed = 0

    @property
    def elapsed_seconds(self):
        return max(0.0, self.clock() - self.started_at)

    @property
    def remaining_seconds(self):
        return max(0.0, self.limits.max_runtime_seconds - self.elapsed_seconds)

    def check_runtime(self):
        if self.remaining_seconds <= 0:
            raise BudgetExceeded('runtime_limit_reached')

    def check_round(self):
        self.check_runtime()
        if self.rounds_used >= self.limits.max_rounds:
            raise BudgetExceeded('round_limit_reached')

    def check_scope(self, *, records, payload_bytes, depth, accounts=0, resources=0):
        """Validate a proposed export without changing usage or granting access."""
        self.check_runtime()
        for value in (accounts, resources, records, payload_bytes, depth):
            if type(value) is not int or value < 0:
                raise ValueError('Scope counters must be nonnegative integers')
        checks = (
            (accounts > self.limits.max_accounts, 'account_limit_reached'),
            (resources > self.limits.max_resources, 'resource_count_limit_reached'),
            (records > self.limits.max_records, 'record_limit_reached'),
            (self.payload_bytes_used + payload_bytes > self.limits.max_payload_bytes,
             'payload_limit_reached'),
            (depth > self.limits.max_depth, 'depth_limit_reached'),
        )
        for exceeded, reason in checks:
            if exceeded:
                raise BudgetExceeded(reason)

    def reserve_round(self, **scope):
        """Charge a round before handing bytes to a backend, even if it fails."""
        self.check_round()
        self.check_scope(**scope)
        self.rounds_used += 1
        self.payload_bytes_used += scope['payload_bytes']
        self.records_exposed = max(self.records_exposed, scope['records'])

    def snapshot(self):
        return {
            'limits': asdict(self.limits),
            'rounds_used': self.rounds_used,
            'payload_bytes_used': self.payload_bytes_used,
            'records_exposed': self.records_exposed,
            'elapsed_seconds': self.elapsed_seconds,
            'remaining_seconds': self.remaining_seconds,
        }
