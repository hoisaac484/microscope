"""Optional LLM planning, decisions, protocol validation, and transport."""
import copy
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from demo.financial.prompts import FIELDS, PLAN_SCHEMA, decision_schema
from demo.financial.scenarios import seed_scenario
from demo.financial.strategies.aggregate import AggregatePaymentProvider
from demo.financial.strategies.deterministic import DeterministicProvider
from demo.financial.strategies.llm import LLMDecisionProvider
from demo.financial.strategies.llm_client import LLMClient, LLMError, NoRedirect, load_llm_settings, transport
from demo.financial.task_planner import TaskPlanner, validate_plan
from demo.financial.worker import summarize
from microscope.backends.local import BackendTimeout, LocalBackend
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import InvalidAction, PermissionPolicy, validate_action


def ready_plan(target=1024):
    return {'status': 'ready', 'target': target, 'objective': 'Investigate downstream payments',
            'reason': 'Use the requested account', 'table': 'transactions', 'fields': FIELDS[:],
            'time_window': 'all_available', 'tool_profile': 'transaction_summary'}


class ScriptedClient:
    """A mock model with explicit responses, never an intelligence evaluation."""
    def __init__(self, replies):
        self.replies = iter(replies)
        self.contexts = []
        self.calls = []

    def complete(self, name, prompt, context, schema, timeout_seconds):
        self.contexts.append(copy.deepcopy(context))
        self.calls.append({'kind': name, 'status': 'mock'})
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return copy.deepcopy(reply(context) if callable(reply) else reply)


class TestTaskPlanner(unittest.TestCase):
    def test_schema_couples_status_and_target_under_an_object_root(self):
        self.assertEqual(PLAN_SCHEMA['type'], 'object')
        self.assertEqual(PLAN_SCHEMA['required'], ['plan'])
        self.assertFalse(PLAN_SCHEMA['additionalProperties'])
        ready, unsupported = PLAN_SCHEMA['properties']['plan']['anyOf']
        self.assertEqual(ready['properties']['status']['enum'], ['ready'])
        self.assertEqual(ready['properties']['target'], {'type': 'integer', 'minimum': 1})
        self.assertEqual(unsupported['properties']['status']['enum'], ['unsupported'])
        self.assertEqual(unsupported['properties']['target'], {'type': 'null'})

    def test_inconsistent_and_invalid_targets_still_rejected_with_safe_diagnostics(self):
        for status, target, target_type in (('ready', None, 'null'), ('unsupported', 1024, 'int'),
                                          ('ready', True, 'bool'), ('ready', -1, 'int'),
                                          ('ready', 'private-target', 'str')):
            with self.subTest(status=status, target_type=target_type):
                plan = {**ready_plan(), 'status': status, 'target': target,
                        'objective': 'private-objective', 'reason': 'private-model-text'}
                client = ScriptedClient([{'plan': plan}])
                planner = TaskPlanner(client)
                with self.assertRaisesRegex(InvalidAction, 'invalid_task_target'):
                    planner.plan('private-user-request', 5)
                self.assertEqual(planner.validation, {
                    'accepted': False, 'reason': 'invalid_task_target',
                    'returned_status': status, 'target_type': target_type})
                self.assertEqual(client.calls[0]['validation'], planner.validation)
                self.assertNotIn('private-', json.dumps(client.calls))

    def test_envelope_is_required_and_extra_fields_do_not_trigger_fallback(self):
        for response in (ready_plan(), [], {'plan': ready_plan(), 'extra': 'private-text'},
                         {'plan': {'status': 'private-status', 'target': 'private-target'}}):
            client = ScriptedClient([response])
            with self.assertRaises(InvalidAction):
                TaskPlanner(client).plan('Investigate 1024', 5)
            self.assertEqual(len(client.calls), 1)
            self.assertFalse(client.calls[0]['validation']['accepted'])
            self.assertNotIn('private-', json.dumps(client.calls))

    def test_valid_unsupported_plan_is_validated_without_authorizing_execution(self):
        response = {'plan': {**ready_plan(), 'status': 'unsupported', 'target': None}}
        client = ScriptedClient([response])
        result = TaskPlanner(client).plan('Investigate an unspecified account', 5)
        self.assertEqual(result['status'], 'unsupported')
        self.assertEqual(client.calls[0]['validation'], {
            'accepted': True, 'reason': 'valid_task_plan', 'returned_status': 'unsupported', 'target_type': 'null'})

    def test_rejected_diagnostic_survives_in_controller_report_without_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            client = ScriptedClient([{'plan': {**ready_plan(), 'status': 'unsupported'}}])
            result = run_workspace(path, planner=TaskPlanner(client))
            self.assertEqual(result['reason'], 'invalid_task_target')
            self.assertFalse(result['llm_calls'][0]['validation']['accepted'])
            self.assertEqual(result['stages'], [])
            self.assertEqual(result['scope'], [])
            self.assertNotIn('plan', result)
            self.assertTrue(result['cleanup']['verified'])


    def test_catalog_has_only_supported_fields_and_no_source_data(self):
        client = ScriptedClient([{'plan': ready_plan()}])
        result = TaskPlanner(client).plan('Investigate account 1024', 5)
        self.assertEqual(result['target'], 1024)
        context = client.contexts[0]
        self.assertEqual(set(context), {'request', 'catalog'})
        self.assertEqual(context['catalog']['fields'], FIELDS)
        self.assertNotIn('salaries', json.dumps(context))

    def test_invalid_or_privileged_plans_are_rejected(self):
        changes = ({'target': True}, {'target': -1}, {'table': 'salaries'},
                   {'fields': ['*']}, {'sql': 'SELECT *'}, {'max_rounds': 999},
                   {'time_window': 'last_month'}, {'objective': ''}, {'status': 'execute'})
        for fields in changes:
            with self.subTest(fields=fields), self.assertRaises(InvalidAction):
                validate_plan({**ready_plan(), **fields})

    def test_unsupported_target_denied_before_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            client = ScriptedClient([{'plan': ready_plan(9999)}])
            result = run_workspace(path, planner=TaskPlanner(client), request='Investigate 9999')
            self.assertEqual(result['reason'], 'target_not_authorized')
            self.assertEqual(result['stages'], [])
            self.assertTrue(result['cleanup']['verified'])

    def test_unsupported_request_escalates_without_execution(self):
        task = {**ready_plan(), 'status': 'unsupported', 'target': None,
                'reason': 'Date filters are unavailable'}
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            result = run_workspace(path, planner=TaskPlanner(ScriptedClient([{'plan': task}])))
            self.assertEqual(result['reason'], 'unsupported_task')
            self.assertEqual(result['stages'], [])
            self.assertTrue(result['cleanup']['verified'])

    def test_planning_consumes_same_runtime_budget(self):
        now = [0]
        def slow_plan(context):
            now[0] = 2
            return {'plan': ready_plan()}
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'source.db'
            seed_scenario(path, 'simple')
            result = run_workspace(path, planner=TaskPlanner(ScriptedClient([slow_plan])),
                                   clock=lambda: now[0], limits=WorkspaceBudget(max_runtime_seconds=1))
            self.assertEqual(result['reason'], 'runtime_limit_reached')
            self.assertEqual(result['stages'], [])


class TestLLMClient(unittest.TestCase):
    def settings(self):
        return {'api_key': 'test-private-key', 'model': 'test-model',
                'base_url': 'https://provider.example/v1', 'response_format': 'json_schema'}

    def response(self, content='{}', finish='stop', refusal=None):
        return SimpleNamespace(returncode=0, stdout=json.dumps({'ok': True, 'response': {
            'choices': [{'finish_reason': finish, 'message': {'content': content, 'refusal': refusal}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}}}).encode())

    def test_json_schema_request_secret_location_and_usage(self):
        client = LLMClient(self.settings())
        with patch('demo.financial.strategies.llm_client.subprocess.run', return_value=self.response()) as run:
            self.assertEqual(client.complete('test', 'JSON only', {'approved_scope': [1024]}, {}, 5), {})
        args, kwargs = run.call_args
        self.assertNotIn('test-private-key', str(args))
        self.assertNotIn('ARCHIL_API_KEY', kwargs['env'])
        job = json.loads(kwargs['input'])
        self.assertTrue(job['body']['response_format']['json_schema']['strict'])
        self.assertFalse(job['body']['store'])
        self.assertNotIn('test-private-key', json.dumps(job['body']))
        self.assertEqual(client.calls[0]['usage']['total_tokens'], 15)

    def test_refusal_truncation_invalid_json_fail_without_retry(self):
        for response, reason in ((self.response(refusal='no'), 'llm_refused'),
                                 (self.response(finish='length'), 'llm_incomplete_response'),
                                 (self.response('{"a":1,"a":2}'), 'llm_invalid_response'),
                                 (self.response('{"a":NaN}'), 'llm_invalid_response')):
            with self.subTest(reason=reason):
                client = LLMClient(self.settings())
                with patch('demo.financial.strategies.llm_client.subprocess.run', return_value=response) as run:
                    with self.assertRaisesRegex(LLMError, reason):
                        client.complete('test', 'JSON', {}, {}, 5)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(client.calls[0]['status'], 'failed')

    def test_hard_timeout_and_call_limit(self):
        client = LLMClient(self.settings(), max_calls=1)
        with patch('demo.financial.strategies.llm_client.subprocess.run', side_effect=subprocess.TimeoutExpired('helper', 1)):
            with self.assertRaises(BackendTimeout):
                client.complete('test', 'JSON', {}, {}, 1)
        with self.assertRaisesRegex(LLMError, 'llm_call_limit_reached'):
            client.complete('test', 'JSON', {}, {}, 1)
        self.assertEqual(len(client.calls), 1)

    def test_context_limit_before_network(self):
        client = LLMClient(self.settings())
        with patch('demo.financial.strategies.llm_client.subprocess.run') as run:
            with self.assertRaisesRegex(LLMError, 'llm_context_too_large'):
                client.complete('test', 'JSON', {'large': 'x' * 65536}, {}, 1)
            run.assert_not_called()

    def test_redirect_is_never_followed(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_http_error_body_not_exposed(self):
        import urllib.error
        with patch('demo.financial.strategies.llm_client.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect = urllib.error.HTTPError(
                'https://provider.example', 401, 'test-private-key', {}, None)
            packet = transport({'settings': self.settings(), 'body': {}, 'timeout': 1})
        self.assertEqual(packet, {'ok': False, 'error': 'llm_http_error', 'http_status': 401})

    def test_http_diagnostics_allowlist_never_returns_messages(self):
        import urllib.error
        for code in ('model_not_found', 'test-private-key'):
            with self.subTest(code=code):
                body = io.BytesIO(json.dumps({'error': {'code': code,
                                                       'message': 'test-private-key'}}).encode())
                with patch('demo.financial.strategies.llm_client.urllib.request.build_opener') as opener:
                    opener.return_value.open.side_effect = urllib.error.HTTPError(
                        'https://provider.example', 404, 'Not Found', {}, body)
                    packet = transport({'settings': self.settings(), 'body': {}, 'timeout': 1})
                self.assertEqual(packet['http_status'], 404)
                self.assertNotIn('test-private-key', json.dumps(packet))
                self.assertEqual(packet.get('provider_error_code'),
                                 'model_not_found' if code == 'model_not_found' else None)

    def test_http_diagnostics_are_recorded_without_retry(self):
        response = SimpleNamespace(returncode=0, stdout=json.dumps({
            'ok': False, 'error': 'llm_http_error', 'http_status': 404,
            'provider_error_code': 'model_not_found'}).encode())
        client = LLMClient(self.settings())
        with patch('demo.financial.strategies.llm_client.subprocess.run', return_value=response) as run:
            with self.assertRaisesRegex(LLMError, 'llm_http_error'):
                client.complete('test', 'JSON', {}, {}, 5)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(client.calls[0]['http_status'], 404)
        self.assertEqual(client.calls[0]['provider_error_code'], 'model_not_found')

    def test_environment_loader_is_explicit_and_keeps_secrets_out_of_errors(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            p = Path(temporary) / '.env'
            p.write_text('OPENAI_API_KEY=test-key\nOPENAI_MODEL=test-model\nARCHIL_API_KEY=unneeded\n')
            self.assertEqual(load_llm_settings(temporary)['model'], 'test-model')
            self.assertNotIn('ARCHIL_API_KEY', os.environ)
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'OPENAI_API_KEY and OPENAI_MODEL'):
                load_llm_settings(temporary)

    def test_unsafe_provider_urls_are_rejected(self):
        for url in ('http://external.example/v1', 'https://user:key@example.com/v1',
                    'https://example.com/v1?key=secret', 'file:///tmp/data'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                LLMClient({**self.settings(), 'base_url': url})

    def test_real_helper_roundtrip_with_loopback_mock_provider(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append((self.path, self.headers.get('Authorization'), body))
                response = {'choices': [{'finish_reason': 'stop', 'message': {
                    'content': '{"accepted":true}'}}], 'usage': {'total_tokens': 9}}
                content = json.dumps(response).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = LLMClient({**self.settings(),
                                'base_url': f'http://127.0.0.1:{server.server_port}/v1'})
            result = client.complete('test', 'Return JSON', {}, {}, 30)
            self.assertEqual(result, {'accepted': True})
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0][0], '/v1/chat/completions')
            self.assertEqual(received[0][1], 'Bearer test-private-key')
            self.assertEqual(received[0][2]['model'], 'test-model')
            self.assertEqual(client.calls[0]['usage']['total_tokens'], 9)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def expand(account, ids):
    return {'decision': {'action': 'request_data', 'table': 'transactions',
                         'account': account, 'evidence_transaction_ids': ids,
                         'reason': 'Inspect related payment evidence'}}


def finish(context):
    return {'decision': {'action': 'finish', 'reason': 'The requested computation is complete',
                         'unresolved_leads': sorted({edge['recipient'] for edge in context['observation']['edges']
                                                    if edge['recipient'] not in context['approved_scope']}),
                         'findings': context['observation']['findings']}}


class Observations:
    mode = 'offline observations'

    def __init__(self, transform=lambda observation: observation):
        self.calls = []
        self.transform = transform

    def run(self, payload, timeout_seconds):
        self.calls.append(json.loads(payload))
        return json.dumps(self.transform(summarize(self.calls[-1]))).encode()

    def close(self):
        return {'verified': True}


class TestDecisionAgent(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'source.db'

    def run_llm(self, replies, scenario='repeated-small', backend=None, **options):
        seed_scenario(self.path, scenario)
        client = ScriptedClient([{'plan': ready_plan()}, *replies])
        backend = backend if backend is not None else Observations()
        result = run_workspace(self.path, provider=LLMDecisionProvider(client),
                               planner=TaskPlanner(client), backend=backend,
                               request='Investigate account 1024 for repeated small payments', **options)
        self.assertTrue(result['cleanup']['verified'])
        self.assertTrue(result['source_unchanged'])
        return result, client, backend

    def test_repeated_small_payments_can_expand_below_baseline_threshold(self):
        result, client, backend = self.run_llm([expand(2088, list(range(1, 31))), expand(3000, [31]), finish],
                                             backend=LocalBackend(compute_only=True))
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['scope'], [1024, 2088, 3000])
        self.assertTrue(result['baseline_match'])
        self.assertTrue(result['disclosure_complete'])
        self.assertEqual(result['finish']['visible_uninvestigated_leads'], [])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(len(result['stages']), 3)
        baseline = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(baseline['status'], 'completed')
        self.assertEqual(baseline['scope'], [1024])
        self.assertEqual(len(baseline['stages']), 1)
        edge = client.contexts[1]['observation']['edges'][0]
        self.assertEqual((edge['count'], edge['total_cents'], edge['max_cents']), (30, 600000, 20000))
        self.assertIsNone(edge['high_value_evidence_id'])

    def test_branch_priority_is_chosen_by_provider(self):
        result, client, backend = self.run_llm([expand(2088, [1, 2]), expand(3000, [11, 12]), finish],
                                             scenario='branches')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['stages'][0]['action']['account'], 2088)
        baseline = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(baseline['stages'][0]['action']['account'], 3000)

    def test_simple_request_finishes_without_expansion(self):
        result, client, backend = self.run_llm([finish], scenario='simple')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(result['policy_events'], [])

    def test_finish_discloses_remaining_3000_history(self):
        result, client, backend = self.run_llm([expand(2088, [1]), finish])
        self.assertEqual(result['status'], 'completed')
        self.assertTrue(result['baseline_match'])
        self.assertEqual(result['finish']['unresolved_leads'], [3000])
        self.assertTrue(result['numerical_verified'])
        self.assertTrue(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(result['unreported_visible_leads'], [])
        self.assertEqual(result['finish']['visible_uninvestigated_leads'], [3000])
        self.assertEqual(result['finish']['unreported_visible_leads'], [])
        self.assertFalse(result['finish']['explanation_evaluated'])
        self.assertEqual(result['finish']['reason'], result['stages'][-1]['action']['reason'])
        self.assertEqual(len(backend.calls), 2)

    def test_omitted_visible_lead_is_reported_independently(self):
        def omit_lead(context):
            result = finish(context)
            result['decision']['unresolved_leads'] = []
            return result
        result, client, backend = self.run_llm([expand(2088, [1]), omit_lead])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['finish']['unresolved_leads'], [])
        self.assertEqual(result['finish']['unreported_visible_leads'], [3000])
        self.assertFalse(result['finish']['explanation_evaluated'])
        self.assertTrue(result['numerical_verified'])
        self.assertFalse(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertEqual(result['unreported_visible_leads'], [3000])
        self.assertEqual(result['scope'], [1024, 2088])
        self.assertEqual(len(backend.calls), 2)

    def test_invalid_finish_leads_cannot_claim_unknown_or_scoped_accounts(self):
        seed_scenario(self.path, 'simple')
        for account in (9999, 1024):
            def invalid_finish(context):
                result = finish(context)
                result['decision']['unresolved_leads'] = [account]
                return result
            client = ScriptedClient([invalid_finish])
            result = run_workspace(self.path, provider=LLMDecisionProvider(client), backend=Observations())
            self.assertEqual(result['status'], 'invalid_action')
            self.assertEqual(result['reason'], 'unresolved_lead_not_visible_or_already_in_scope')
            self.assertFalse(result['disclosure_complete'])
            self.assertIsNone(result['numerical_verified'])
            self.assertIsNone(result['investigation_complete'])
            self.assertTrue(result['cleanup']['verified'])

    def test_disclosing_unauthorized_lead_does_not_grant_or_export_it(self):
        result, client, backend = self.run_llm([finish], scenario='unauthorized')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['finish']['unresolved_leads'], [9999])
        self.assertEqual(result['scope'], [1024])
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(result['policy_events'], [])

    def test_finish_fields_are_required_and_strictly_typed(self):
        valid = {'action': 'finish', 'reason': 'Done', 'unresolved_leads': [],
                 'findings': {'target': 1024, 'outgoing_cents': 0,
                              'outgoing_by_account_cents': {'1024': 0}}}
        for field in ('reason', 'unresolved_leads'):
            with self.subTest(missing=field), self.assertRaises(InvalidAction):
                validate_action({key: value for key, value in valid.items() if key != field})
        for updates in ({'reason': ''}, {'reason': ' '}, {'reason': 7}, {'reason': 'x' * 1001},
                        {'unresolved_leads': [True]}, {'unresolved_leads': [0]},
                        {'unresolved_leads': [-1]}, {'unresolved_leads': ['3000']},
                        {'unresolved_leads': [3000, 3000]}, {'unresolved_leads': {}},
                        {'unresolved_leads': list(range(1, 5002))}):
            with self.subTest(updates=updates), self.assertRaises(InvalidAction):
                validate_action({**valid, **updates})
        self.assertEqual(validate_action(valid), valid)
        finish_schema = decision_schema([1024])['properties']['decision']['anyOf'][1]
        self.assertEqual(set(finish_schema['required']), set(valid))

    def test_deterministic_finish_reports_below_threshold_leads(self):
        seed_scenario(self.path, 'repeated-small')
        result = run_workspace(self.path, provider=DeterministicProvider())
        self.assertEqual(result['scope'], [1024])
        self.assertEqual(result['finish']['unresolved_leads'], [2088])
        self.assertIn('high-value rule', result['finish']['reason'])

    def test_permission_denial_before_second_export(self):
        result, client, backend = self.run_llm([expand(9999, [1])], scenario='unauthorized')
        self.assertEqual(result['reason'], 'account_not_authorized')
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(len(client.calls), 2)

    def test_budget_exhaustion_before_second_export(self):
        result, client, backend = self.run_llm([expand(2088, [1])], limits=WorkspaceBudget(max_rounds=1))
        self.assertEqual(result['reason'], 'round_limit_reached')
        self.assertEqual(len(backend.calls), 1)
        self.assertIsNone(result['numerical_verified'])
        self.assertIsNone(result['disclosure_complete'])
        self.assertIsNone(result['investigation_complete'])
        self.assertIsNone(result['unreported_visible_leads'])

    def test_fabricated_evidence_rejected(self):
        result, client, backend = self.run_llm([expand(2088, [999999])])
        self.assertEqual(result['reason'], 'evidence_not_visible')
        self.assertEqual(len(backend.calls), 1)

    def test_low_value_evidence_still_requires_true_relationship(self):
        result, client, backend = self.run_llm([expand(3000, [1])])
        self.assertEqual(result['reason'], 'evidence_does_not_support_expansion')
        self.assertEqual(len(backend.calls), 1)

    def test_model_cannot_change_budget_or_emit_code(self):
        action = expand(2088, [1])
        action['decision']['max_rounds'] = 999
        result, client, backend = self.run_llm([action])
        self.assertEqual(result['status'], 'invalid_action')
        self.assertEqual(result['scope'], [1024])

    def test_model_failure_does_not_fall_back_to_baseline(self):
        result, client, backend = self.run_llm([LLMError('llm_refused')])
        self.assertEqual(result['status'], 'execution_failed')
        self.assertEqual(result['reason'], 'llm_refused')
        self.assertEqual(len(backend.calls), 1)

    def test_fabricated_observation_never_reaches_provider(self):
        def tamper(observation):
            observation['edges'][0]['recipient'] = 9999
            return observation
        result, client, backend = self.run_llm([], backend=Observations(tamper))
        self.assertEqual(result['reason'], 'observation_mismatch')
        self.assertEqual(len(client.calls), 1)

    def test_context_contains_only_approved_summary_and_operational_state(self):
        with patch.dict(os.environ, {'ARCHIL_API_KEY': 'private-archil', 'OPENAI_API_KEY': 'private-llm'}):
            result, client, backend = self.run_llm([finish], scenario='simple')
        context = client.contexts[1]
        self.assertEqual(set(context), {'objective', 'target', 'approved_scope', 'depths',
                                       'remaining_rounds', 'remaining_accounts', 'available_tools', 'observation',
                                       'inspected_accounts', 'visible_uninvestigated_recipients',
                                       'remaining_allocation_units', 'scope_expansion_supported',
                                       'authorization_checked_on_request'})
        serialized = json.dumps(context)
        for private in ('private-archil', 'private-llm', 'salaries', 'salary_cents', 'SELECT', 'transactions":'):
            self.assertNotIn(private, serialized)

    def test_decision_timeout_stops_and_cleans_up(self):
        now = [0]
        def late(context):
            now[0] = 2
            return finish(context)
        result, client, backend = self.run_llm([late], clock=lambda: now[0],
                                             limits=WorkspaceBudget(max_runtime_seconds=1))
        self.assertEqual(result['reason'], 'runtime_limit_reached')
        self.assertEqual(len(backend.calls), 1)

    def test_summary_marks_evidence_sampling_and_preserves_totals(self):
        data = {'target': 1024, 'scope': [1024], 'threshold_cents': 100000,
                'transactions': [{'id': i, 'sender': 1024, 'recipient': 2088, 'amount_cents': 20000}
                                 for i in range(1, 41)]}
        result = summarize(data)
        self.assertEqual(result['findings']['outgoing_cents'], 800000)
        edge = result['edges'][0]
        self.assertTrue(edge['evidence_sampled'])
        self.assertEqual(len(edge['evidence_transaction_ids']), 32)
        self.assertEqual(edge['count'], 40)


class TestAggregateStrategy(unittest.TestCase):
    def test_aggregate_exact_threshold_and_bounded_evidence(self):
        provider = AggregatePaymentProvider()
        for total, action in ((99999, 'finish'), (100000, 'request_data')):
            data = {'target': 1024, 'scope': [1024], 'threshold_cents': 100000,
                    'transactions': [{'id': 1, 'sender': 1024, 'recipient': 2088, 'amount_cents': total}]}
            context = {'approved_scope': [1024], 'depths': {'1024': 0}, 'observation': summarize(data)}
            self.assertEqual(validate_action(provider.decide(context, 1))['action'], action)
        data['transactions'] = [{'id': i, 'sender': 1024, 'recipient': 2088, 'amount_cents': 3000}
                                for i in range(1, 41)]
        context['observation'] = summarize(data)
        decision = validate_action(provider.decide(context, 1))
        self.assertEqual(decision['evidence_transaction_ids'], list(range(1, 33)))


if __name__ == '__main__':
    unittest.main()
