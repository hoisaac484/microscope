"""Trusted analysis worker: read the approved JSON and return findings.

Suggested reading order: main() -> analyze() -> result.json.
This code never opens the source database; it uses only the supplied records.
"""

import argparse
import json
import re
import sys
from pathlib import Path


def analyze(data, target, stage):
    """Calculate totals and, in stage one, request the first related account."""
    transactions = data["transactions"]

    # Step 1: Find payments sent by the target and calculate their total.
    outgoing_transactions = [
        transaction
        for transaction in transactions
        if transaction["sender"] == target
    ]
    outgoing_cents = sum(
        transaction["amount_cents"] for transaction in outgoing_transactions
    )

    # Step 2: Identify recipients of large transfers.
    # A set removes duplicates; sorting makes the follow-up choice repeatable.
    related_accounts = sorted({
        transaction["recipient"]
        for transaction in outgoing_transactions
        if transaction["amount_cents"] >= 100000
    })

    # Step 3: Stage one asks for more data; the Broker decides whether to allow it.
    next_request = None
    if stage == 1 and related_accounts:
        next_request = {"account": related_accounts[0]}

    # Step 4: In stage two, total payments from related accounts.
    # Exclude money sent back to the original target.
    downstream_outgoing_cents = None
    if stage == 2:
        downstream_outgoing_cents = sum(
            transaction["amount_cents"]
            for transaction in transactions
            if transaction["sender"] in related_accounts
            and transaction["recipient"] != target
        )

    return {
        "target": target,
        "stage": stage,
        "outgoing_cents": outgoing_cents,
        "related_accounts": related_accounts,
        "visible_transactions": len(transactions),
        "salary_data_present": "salaries" in data,
        "downstream_outgoing_cents": downstream_outgoing_cents,
        "next_request": next_request,
    }


def analyze_dynamic(data):
    """Propose one evidence-backed expansion, or finish when no new account remains.

    This deterministic strategy can propose a request; only the controller can
    authorize it. Already visited accounts are skipped to avoid cycles.
    """
    scope = set(data['scope'])
    candidates = [
        transaction for transaction in data['transactions']
        if transaction['sender'] in scope
        and transaction['recipient'] not in scope
        and transaction['amount_cents'] >= data['threshold_cents']
    ]
    if candidates:
        transfer = min(candidates, key=lambda transaction: (
            data['depths'][str(transaction['sender'])], transaction['id'],
        ))
        return {
            'action': 'request_data',
            'table': 'transactions',
            'account': transfer['recipient'],
            'evidence_transaction_ids': [transfer['id']],
            'reason': 'Follow a high-value outgoing transfer from the current scope',
        }

    totals = {
        str(account): sum(transaction['amount_cents'] for transaction in data['transactions']
                          if transaction['sender'] == account)
        for account in sorted(scope)
    }
    return {
        'action': 'finish',
        'findings': {'target': data['target'],
                     'outgoing_cents': totals[str(data['target'])],
                     'outgoing_by_account_cents': totals},
    }


def main():
    """Read scoped input and write the default or execution-specific result file."""
    input_path = Path(sys.argv[1])
    data = json.loads(input_path.read_text())

    output_path = input_path.with_name("result.json")
    if sys.argv[2] == '--dynamic':
        parser = argparse.ArgumentParser(description='Run the deterministic dynamic worker')
        parser.add_argument('--execution-id')
        args = parser.parse_args(sys.argv[3:])
        if args.execution_id is not None and not re.fullmatch(r'[0-9a-f]{32}', args.execution_id):
            parser.error('--execution-id must be 32 lowercase hexadecimal characters')
        result = analyze_dynamic(data)
        if args.execution_id is not None:
            output_path = input_path.with_name(f'result-{args.execution_id}.json')
            result = {'execution_id': args.execution_id, 'action': result}
    else:
        result = analyze(data, data["target"], int(sys.argv[2]))

    output_path.write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
