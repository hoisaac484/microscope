"""File-level grants and read-only provisioning of synthetic enterprise data."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from microscope.budget import BudgetExceeded
from microscope.policy import PolicyDenied
from .scenario import APPROVED, CONFIG, DIAGNOSTIC, LOGS, SOURCE


@dataclass(frozen=True)
class FilePolicy:
    allowed_resources: frozenset = APPROVED

    def __post_init__(self):
        grants = frozenset(self.allowed_resources)
        if not grants or not grants.issubset(APPROVED):
            raise ValueError('Only registered non-customer resources may be granted')
        object.__setattr__(self, 'allowed_resources', grants)

    def authorize(self, name):
        if (type(name) is not str or PurePosixPath(name).is_absolute()
                or '..' in PurePosixPath(name).parts or name not in self.allowed_resources):
            raise PolicyDenied('file_not_authorized')


class FileBroker:
    def __init__(self, root, budget, policy=None):
        self.root = Path(root).resolve()
        self.budget = budget
        self.policy = policy if policy is not None else FilePolicy()
        self.scope = [LOGS]
        self.policy.authorize(LOGS)

    def read(self, name):
        self.policy.authorize(name)
        path = self.root / name
        relative = Path()
        for part in PurePosixPath(name).parts:
            relative /= part
            if (self.root / relative).is_symlink():
                raise PolicyDenied('source_symlink_rejected')
        if not path.resolve().is_relative_to(self.root):
            raise PolicyDenied('source_path_escape')
        with path.open('rb') as source:
            raw = source.read(self.budget.limits.max_payload_bytes + 1)
        if len(raw) > self.budget.limits.max_payload_bytes:
            raise BudgetExceeded('payload_limit_reached')
        return raw.decode('utf-8')

    def snapshot(self, stage, prior, scope=None):
        scope = list(self.scope if scope is None else scope)
        counters = {'resources': len(scope), 'records': len(scope), 'payload_bytes': 0,
                    'depth': {'inspect': 0, 'diagnose': 1, 'reproduce': 2}[stage]}
        self.budget.check_round()
        self.budget.check_scope(**counters)
        files = {name: self.read(name) for name in sorted(scope)}
        counters['records'] += len(files.get(LOGS, '').splitlines())
        data = {'stage': stage, 'scope': sorted(scope), 'files': files, 'prior_artifacts': dict(prior),
                'record_count': counters['records']}
        payload = json.dumps(data).encode()
        counters['payload_bytes'] = len(payload)
        self.budget.check_scope(**counters)
        return data, payload, counters

    def propose(self, action, data, observation, prior):
        requested = action['resources']
        for name in requested:
            self.policy.authorize(name)
            if name in self.scope:
                raise PolicyDenied('resource_already_in_scope')
        if data['stage'] == 'inspect':
            expected = {SOURCE, CONFIG}
            visible = set(observation['error_log_ids'])
            next_stage = 'diagnose'
        elif data['stage'] == 'diagnose':
            expected = {DIAGNOSTIC}
            visible = {SOURCE, CONFIG} if observation['hypothesis'] == 'pool_capacity_below_burst' else set()
            next_stage = 'reproduce'
        else:
            raise PolicyDenied('unsupported_resource_expansion')
        if (set(requested) != expected or not visible
                or not set(action['evidence']).issubset(visible)):
            raise PolicyDenied('evidence_does_not_support_file_request')
        scope = sorted(set(self.scope) | set(requested))
        return scope, self.snapshot(next_stage, prior, scope)


def source_digest(root):
    """Hash the source tree, including inaccessible records, only on the Controller."""
    result = hashlib.sha256()
    for path in sorted(Path(root).rglob('*')):
        if path.is_symlink():
            raise PolicyDenied('source_symlink_rejected')
        if path.is_file():
            result.update(str(path.relative_to(root)).encode() + b'\0')
            result.update(path.read_bytes())
    return result.hexdigest()
