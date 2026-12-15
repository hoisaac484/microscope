"""Conservative Controller-owned resource planning for the registered worker.

Selections use approved input size and registered diagnostic parallelism, not
the full source or model claims.
The memory estimate is a heuristic, not measured RSS or a performance prediction.
"""

from dataclasses import asdict, dataclass

from microscope.budget import BudgetExceeded

MIB = 1024 * 1024
PROFILE_VALUES = {'small': (1, 2048), 'medium': (2, 4096), 'large': (4, 8192)}
PLANNER_VERSION = 'resource-planner-v1'


def positive_int(value):
    return type(value) is int and value > 0


@dataclass(frozen=True)
class ComputeProfile:
    name: str = 'small'
    vcpu: int = 1
    memory_mib: int = 2048

    def __post_init__(self):
        if (type(self.name) is not str or self.name not in PROFILE_VALUES
                or not positive_int(self.vcpu) or not positive_int(self.memory_mib)
                or (self.vcpu, self.memory_mib) != PROFILE_VALUES[self.name]):
            raise ValueError('Compute profile must match the Controller allowlist')

    @property
    def allocation_units(self):
        # A planning proxy normalized to 2 vCPU / 4096 MiB, never a billed amount.
        return max(1, (self.vcpu + 1) // 2, (self.memory_mib + 4095) // 4096)

    def as_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != {'name', 'vcpu', 'memory_mib'}:
            raise ValueError('Invalid compute profile fields')
        return cls(**value)


PROFILES = tuple(ComputeProfile(name, *values) for name, values in PROFILE_VALUES.items())


@dataclass(frozen=True)
class ResourceLimits:
    max_vcpu: int = 4
    max_memory_mib: int = 8192
    max_allocation_units: int = 10

    def __post_init__(self):
        if not all(positive_int(value) for value in asdict(self).values()):
            raise ValueError('Resource limits must be positive integers')
        if self.max_vcpu > 4 or self.max_memory_mib > 8192:
            raise ValueError('Resource limits exceed the supported profile catalog')
        if self.max_memory_mib < 2048:
            raise ValueError('Resource limits cannot accommodate the smallest profile')


@dataclass(frozen=True)
class ResourceDecision:
    profile: ComputeProfile
    records: int
    payload_bytes: int
    estimated_memory_mib: int
    reason: str
    workload: str = 'transaction_summary'
    parallel_tasks: int = 1

    def as_dict(self):
        return {**asdict(self), 'allocation_units': self.profile.allocation_units,
                'estimate_is_measured': False,
                'planner_version': PLANNER_VERSION}


class ResourcePlanner:
    """Select the smallest permitted profile per approved execution, then reserve it."""

    def __init__(self, mode='fixed', limits=None):
        if mode not in ('fixed', 'adaptive'):
            raise ValueError('Resource policy must be fixed or adaptive')
        self.mode = mode
        self.limits = limits if limits is not None else ResourceLimits()
        self.allocation_units_used = 0
        self.executions_reserved = 0

    def plan(self, *, records, payload_bytes, workload='transaction_summary', parallel_tasks=1):
        if workload not in ('transaction_summary', 'incident_inspection', 'incident_reproduction'):
            raise ValueError('Unsupported resource workload')
        if (type(parallel_tasks) is not int or parallel_tasks not in (1, 2, 4)
                or (workload != 'incident_reproduction' and parallel_tasks != 1)):
            raise ValueError('Unsupported registered workload parallelism')
        if (type(records) is not int or records < 0
                or type(payload_bytes) is not int or payload_bytes < 0):
            raise ValueError('Resource inputs must be nonnegative integer counts')
        # Cover Python/runtime overhead, JSON expansion, row objects and summary data.
        estimated_bytes = 256 * MIB + 12 * payload_bytes + 256 * records
        estimated_mib = (estimated_bytes + MIB - 1) // MIB
        candidates = PROFILES[:1] if self.mode == 'fixed' else PROFILES
        for profile in candidates:
            if profile.vcpu > self.limits.max_vcpu or profile.memory_mib > self.limits.max_memory_mib:
                continue
            if profile.vcpu < parallel_tasks:
                continue
            # Leave 25% of the requested memory outside the heuristic estimate.
            if estimated_mib > profile.memory_mib * 3 // 4:
                continue
            if self.allocation_units_used + profile.allocation_units > self.limits.max_allocation_units:
                raise BudgetExceeded('allocation_unit_limit_reached')
            reason = ('fixed_baseline_profile' if self.mode == 'fixed' else
                      'smallest_profile_with_estimated_memory_headroom')
            if workload == 'incident_reproduction':
                reason = 'bounded_cpu_trials_and_estimated_memory_headroom'
            return ResourceDecision(profile, records, payload_bytes, estimated_mib, reason, workload, parallel_tasks)
        raise BudgetExceeded('resource_profile_limit_reached')

    def reserve(self, decision):
        # Recheck the decision and current budget immediately before dispatch.
        if decision != self.plan(records=decision.records, payload_bytes=decision.payload_bytes,
                                 workload=decision.workload, parallel_tasks=decision.parallel_tasks):
            raise ValueError('Resource decision does not match Controller policy')
        self.allocation_units_used += decision.profile.allocation_units
        self.executions_reserved += 1

    def snapshot(self):
        return {'mode': self.mode, 'planner_version': PLANNER_VERSION,
                'limits': asdict(self.limits), 'allocation_units_used': self.allocation_units_used,
                'executions_reserved': self.executions_reserved,
                'units_are_billing_records': False,
                'estimation': '256 MiB + 12 * input bytes + 256 * record count; 25% memory headroom; incident CPU trials require one requested vCPU per parallel trial',
                'limitation': 'Uncalibrated sizing heuristic; no speedup, peak-RSS or cost claim.'}
