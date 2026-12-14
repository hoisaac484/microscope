"""MicroScope: bounded task-specific workspace prototype (synthetic data only)."""
import argparse, hashlib, json, os, random, re, sqlite3, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from worker import analyze
ROOT=Path(__file__).resolve().parent

def seed(path, n=100000):
    rng=random.Random(42)
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE transactions(id INTEGER PRIMARY KEY,sender INTEGER,recipient INTEGER,amount_cents INTEGER); CREATE TABLE salaries(employee INTEGER, salary_cents INTEGER);')
        db.executemany('INSERT INTO transactions VALUES(?,?,?,?)',((i, rng.randrange(100,10000),rng.randrange(100,10000),rng.randrange(100,90000)) for i in range(1,n+1)))
        db.executemany('INSERT INTO transactions VALUES(?,?,?,?)',[(n+1,1024,2088,150000),(n+2,2088,3000,140000)])
        db.execute('INSERT INTO salaries VALUES(1,99999999)')
        db.executescript('CREATE INDEX tx_sender ON transactions(sender); CREATE INDEX tx_recipient ON transactions(recipient);')

def plan(request):
    # Bounded deterministic fallback; not an LLM or a general NL parser.
    m=re.fullmatch(r'investigate (?:customer|account) (\d+)',request.strip(),re.I)
    if not m: raise ValueError('Supported request: investigate customer 1024')
    return {'target':int(m.group(1)), 'operation':'investigate', 'vcpu':1,'memory_mib':2048}

class Broker:
    def __init__(self,path,target):
        if target != 1024: raise PermissionError('Demo principal is authorised for account 1024 only')
        self.db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
        self.db.row_factory=sqlite3.Row
        self.db.execute('BEGIN')
        self.target=target; self.scope={target}; self.events=[]
    def close(self): self.db.close()
    def extract(self):
        marks=','.join('?' for _ in self.scope); args=sorted(self.scope)*2
        rows=self.db.execute(f'SELECT id,sender,recipient,amount_cents FROM transactions WHERE sender IN ({marks}) OR recipient IN ({marks}) ORDER BY id',args)
        return {'target':self.target,'transactions':[dict(r) for r in rows]}
    def expand(self, table, account):
        # Explicit demo grant AND evidence of direct high-value outgoing transfer.
        allowed=table=='transactions' and type(account) is int and account==2088 and self.db.execute('SELECT 1 FROM transactions WHERE sender=? AND recipient=? AND amount_cents>=100000',(self.target,account)).fetchone() is not None
        self.events.append({'table':table,'account':account,'approved':allowed})
        if allowed:self.scope.add(account)
        return allowed

def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def local_run(work, data, stage):
    (work/'data.json').write_text(json.dumps(data))
    # Local simulation is NOT an isolation boundary.
    subprocess.run([sys.executable,str(ROOT/'worker.py'),str(work/'data.json'),str(stage)],check=True)
    return json.loads((work/'result.json').read_text())

class Cloud:
    def __init__(self):
        import archil
        self.archil=archil
        self.disk=archil.create_disk(name='microscope-'+uuid.uuid4().hex[:12]).disk
        print('Created task disk:',self.disk.id, file=sys.stderr)
    def run(self,work,data,stage):
        from archil import SandboxNetwork, SandboxEgressPolicy
        self.disk.put_object('data.json',json.dumps(data).encode())
        self.disk.put_object('worker.py',(ROOT/'worker.py').read_bytes())
        proc=self.disk.exec(f'python3 /mnt/archil/worker.py /mnt/archil/data.json {stage}',stream=True,base_image='python:3.13',vcpu_count=1,mem_size_mib=2048,network=SandboxNetwork(egress=SandboxEgressPolicy(default='deny',allow=[])))
        result=proc.wait()
        if result.exit_code!=0: raise RuntimeError(f'Cloud exec failed: {result.exit_code}')
        return json.loads(self.disk.get_object('result.json'))

def demo(dbpath,request,cloud=False):
    before=digest(dbpath); p=plan(request); broker=Broker(dbpath,p['target']); timings={}; stages=[]
    try:
        t=time.perf_counter(); backend=Cloud() if cloud else None; timings['backend_setup_s']=time.perf_counter()-t
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp); run=backend.run if backend else local_run
            for stage in (1,2):
                t=time.perf_counter(); data=broker.extract(); timings[f'extract_{stage}_s']=time.perf_counter()-t
                t=time.perf_counter(); result=run(work,data,stage); timings[f'execute_{stage}_s']=time.perf_counter()-t
                stages.append({'records':len(data['transactions']),'payload_bytes':len(json.dumps(data).encode()),'result':result})
                if stage==1 and result['next_request']:
                    broker.expand('transactions',result['next_request']['account'])
            broker.expand('salaries',1); broker.expand('transactions',9999)
            # Independent SQL aggregate over authorised scope, not worker output.
            ref=broker.db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM transactions WHERE sender=?',(p['target'],)).fetchone()[0]
            total=broker.db.execute('SELECT COUNT(*) FROM transactions').fetchone()[0]
            downstream=broker.db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM transactions WHERE sender=2088 AND recipient<>?',(p['target'],)).fetchone()[0]
        return {'mode':'archil' if cloud else 'local simulation','plan':p,'stages':stages,'policy_events':broker.events,'source_transaction_count':total,'baseline_outgoing_cents':ref,'baseline_match':stages[-1]['result']['outgoing_cents']==ref and stages[-1]['result']['downstream_outgoing_cents']==downstream, 'baseline_downstream_cents':downstream,'source_unchanged':before==digest(dbpath),'timings':timings,'retained_cloud_disk':backend.disk.id if backend else None}
    finally: broker.close()

if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('--cloud',action='store_true'); ap.add_argument('--rows',type=int,default=100000); ap.add_argument('--request',default='investigate customer 1024'); ap.add_argument('--out',default='report.json'); a=ap.parse_args()
    if a.cloud and not os.environ.get('ARCHIL_API_KEY'): ap.error('Set ARCHIL_API_KEY locally first')
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'mother.db'; seed(db,a.rows); result=demo(db,a.request,a.cloud)
    Path(a.out).write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
