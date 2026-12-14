"""Trusted analysis worker: read the approved JSON and return findings.

Suggested reading order: main() -> analyze() -> result.json.
This code never opens the source database; it uses only the supplied records.
"""

import json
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


def main():
    """Read the input path and stage from CLI arguments, then write result.json."""
    input_path = Path(sys.argv[1])
    stage = int(sys.argv[2])
    data = json.loads(input_path.read_text())

    result = analyze(data, data["target"], stage)

    output_path = input_path.with_name("result.json")
    output_path.write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
