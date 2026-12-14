"""Strict action schema and trusted account grants, independent of worker claims."""

from dataclasses import dataclass


class InvalidAction(ValueError):
    pass


class PolicyDenied(PermissionError):
    pass


def positive_integer(value):
    return type(value) is int and value > 0


def validate_action(action):
    """Reject extra fields, ambiguous types, and unsupported action shapes."""
    if type(action) is not dict or type(action.get('action')) is not str:
        raise InvalidAction('invalid_action_shape')
    required = {
        'request_data': {'action', 'table', 'account', 'evidence_transaction_ids', 'reason'},
        'request_compute': {'action', 'vcpu', 'memory_mib', 'reason'},
        'finish': {'action', 'reason', 'unresolved_leads', 'findings'},
        'escalate': {'action', 'reason'},
    }
    kind = action['action']
    if kind not in required or set(action) != required[kind]:
        raise InvalidAction('unsupported_action_or_fields')
    if 'reason' in action:
        reason = action['reason']
        if type(reason) is not str or not reason.strip() or len(reason) > 1000:
            raise InvalidAction('invalid_reason')
    if kind == 'request_data':
        evidence = action['evidence_transaction_ids']
        if (type(action['table']) is not str or len(action['table']) > 64
                or not positive_integer(action['account'])
                or type(evidence) is not list or not 1 <= len(evidence) <= 32
                or not all(positive_integer(item) for item in evidence)
                or len(set(evidence)) != len(evidence)):
            raise InvalidAction('invalid_data_request')
    elif kind == 'request_compute':
        if not positive_integer(action['vcpu']) or not positive_integer(action['memory_mib']):
            raise InvalidAction('invalid_compute_request')
    elif kind == 'finish':
        leads = action['unresolved_leads']
        if (type(leads) is not list or len(leads) > 5000
                or not all(positive_integer(account) for account in leads)
                or len(set(leads)) != len(leads)):
            raise InvalidAction('invalid_unresolved_leads')
        findings = action['findings']
        if (type(findings) is not dict
                or set(findings) != {'target', 'outgoing_cents', 'outgoing_by_account_cents'}
                or not positive_integer(findings['target'])
                or type(findings['outgoing_cents']) is not int
                or type(findings['outgoing_by_account_cents']) is not dict):
            raise InvalidAction('invalid_findings')
        for account, amount in findings['outgoing_by_account_cents'].items():
            if (type(account) is not str or not account.isascii() or not account.isdecimal()
                    or account.startswith('0') or type(amount) is not int):
                raise InvalidAction('invalid_account_total')
    return action


@dataclass(frozen=True)
class PermissionPolicy:
    """Only controller-supplied grants authorize accounts; transfers do not."""

    allowed_accounts: frozenset = frozenset({1024, 2088, 3000})

    def __post_init__(self):
        accounts = frozenset(self.allowed_accounts)
        if not accounts or not all(positive_integer(account) for account in accounts):
            raise ValueError('Account grants must contain positive integers')
        object.__setattr__(self, 'allowed_accounts', accounts)

    def authorize_target(self, target):
        if not positive_integer(target) or target not in self.allowed_accounts:
            raise PolicyDenied('target_not_authorized')

    def expansion_depth(self, action, scope, database, visible_ids):
        """Verify every evidence ID against the read-only source snapshot."""
        account = action['account']
        if action['table'] != 'transactions':
            raise PolicyDenied('table_not_authorized')
        if account not in self.allowed_accounts:
            raise PolicyDenied('account_not_authorized')
        if account in scope:
            raise PolicyDenied('account_already_in_scope')
        evidence = action['evidence_transaction_ids']
        if not set(evidence).issubset(visible_ids):
            raise PolicyDenied('evidence_not_visible')
        placeholders = ','.join('?' for _ in evidence)
        rows = database.execute(
            f'SELECT id, sender, recipient, amount_cents FROM transactions WHERE id IN ({placeholders})',
            evidence,
        ).fetchall()
        if len(rows) != len(evidence):
            raise PolicyDenied('evidence_not_found')
        if any(row['sender'] not in scope or row['recipient'] != account for row in rows):
            raise PolicyDenied('evidence_does_not_support_expansion')
        return min(scope[row['sender']] + 1 for row in rows)
