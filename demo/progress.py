"""Human-readable CLI progress; worker output and private data are never streamed."""


class TerminalProgress:
    """Display verified stage facts without printing payloads, keys, or disk IDs."""

    def __init__(self):
        self.workload = None
        self.cloud = False

    def line(self, text):
        print(text, flush=True)

    def __call__(self, event):
        kind = event['event']
        if kind == 'started':
            self.workload = event['workload']
            self.cloud = event['mode'].startswith('archil')
            environment = 'Archil Cloud' if self.cloud else 'local simulation'
            self.line(f'MicroScope | {self.workload} | {environment}')
        elif kind == 'stage_started':
            stage = event['stage']
            titles = {'inspect': 'Inspect application logs', 'diagnose': 'Diagnose source and configuration',
                      'reproduce': 'Reproduce failure and test counterfactual'}
            title = titles.get(event['phase'], 'Analyze approved transactions')
            self.line(f"\n[Stage {stage['round']}] {title}")
            scope = ', '.join(str(item) for item in stage['scope'])
            self.line(f'  Approved scope: {scope}')
            self.line(f"  Input: {stage['records']} records; {stage['payload_bytes']:,} bytes")
            plan = stage.get('resource_plan')
            if plan:
                profile = plan['profile']
                label = 'Requested compute' if self.cloud else 'Compute plan (not enforced locally)'
                self.line(f"  {label}: {profile['vcpu']} vCPU / {profile['memory_mib']} MiB ({profile['name']})")
            execution = 'Archil execution' if self.cloud else 'local worker'
            self.line(f'  Running {execution}; waiting for result...')
        elif kind == 'worker_returned':
            self.line(f"  Result received in {event['elapsed_seconds']:.2f}s; verifying evidence...")
        elif kind == 'stage_verified':
            stage = event['stage']
            if stage.get('verification', {}).get('status') == 'passed':
                self.line('  Verification passed.')
            observation = stage.get('observation', {})
            prior = observation.get('prior_artifacts', {})
            if prior:
                self.line(f'  Persistence verified: {len(prior)} prior artifact(s) read from workspace.')
            if observation.get('stage') == 'inspect':
                self.line(f"  Found {len(observation['error_log_ids'])} pool-acquisition timeout events.")
            elif observation.get('stage') == 'diagnose':
                self.line(f"  Pool capacity: {observation['pool_size']}; concurrent requests: {observation['concurrency']}.")
            elif observation.get('stage') == 'reproduce':
                for number, trial in enumerate(observation['trials'], 1):
                    self.line(f"  Trial {number}: {trial['before']['timeouts']} timeouts before -> "
                              f"{trial['after']['timeouts']} with the test configuration.")
            if observation.get('artifact'):
                self.line('  Stage artifact recorded in workspace.')
            if stage.get('action', {}).get('action') == 'request_data':
                self.line('  Checking the next data request against permissions and budgets...')
            elif stage.get('action', {}).get('action') == 'request_resources':
                self.line('  Checking the next file request against permissions and budgets...')
        elif kind == 'scope_expanded':
            self.line('  Expansion approved: ' + ', '.join(str(item) for item in event['added']))
        elif kind == 'stopped':
            self.line(f"\n[Stopped] {event['status']}: {event['reason']}")
        elif kind == 'cleanup_started':
            self.line('\n[Cleanup] Releasing the owned workspace...')
        elif kind == 'cleanup_finished':
            cleanup = event['cleanup']
            self.line(f"[Cleanup] {'Verified' if cleanup.get('verified') else 'Unverified'}: "
                      f"{cleanup.get('status', 'unspecified')}")
            state = event['source_unchanged']
            self.line('[Source] ' + ('Unchanged' if state is True else 'Changed' if state is False else 'Not verified'))
