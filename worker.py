"""Trusted demo worker; only reads the scoped JSON, never the source DB."""
import json, sys
from pathlib import Path

def analyze(data, target, stage):
    tx = data['transactions']
    outgoing = [r for r in tx if r['sender']==target]
    related = sorted({r['recipient'] for r in outgoing if r['amount_cents'] >= 100000})
    return {'target':target,'stage':stage,'outgoing_cents':sum(r['amount_cents'] for r in outgoing),'related_accounts':related,'visible_transactions':len(tx),'salary_data_present':'salaries' in data,
            'downstream_outgoing_cents':sum(r['amount_cents'] for r in tx if r['sender'] in related and r['recipient'] != target) if stage==2 else None,
            'next_request': {'account':related[0]} if stage==1 and related else None}

if __name__=='__main__':
    p=Path(sys.argv[1]); stage=int(sys.argv[2]); data=json.loads(p.read_text())
    result=analyze(data,data['target'],stage)
    p.with_name('result.json').write_text(json.dumps(result,indent=2))
