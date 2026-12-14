"""Structured planning, transport failure handling, and local microscope.configuration."""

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

from demo.strategies.llm_client import LLMClient, LLMError, NoRedirect, load_llm_settings, transport
from demo.task_planner import TaskPlanner, validate_plan
from demo.prompts import FIELDS, PLAN_SCHEMA
from microscope.budget import WorkspaceBudget
from microscope.orchestrator import run_workspace
from microscope.policy import InvalidAction
from microscope.backends.local import BackendTimeout
from demo.scenarios import seed_scenario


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

    def test_planner_gate_requires_expected_target_and_proper_unsupported_status(self):
        from benchmarks.validate_planner import check_case
        for response, status, target, passed in (
            ({'plan': ready_plan()}, 'ready', 1024, True),
            ({'plan': ready_plan(2088)}, 'ready', 1024, False),
            ({'plan': ready_plan()}, 'unsupported', None, False),
            ({'plan': {**ready_plan(), 'status': 'unsupported'}}, 'ready', 1024, False),
            ({'plan': {**ready_plan(), 'status': 'unsupported', 'target': None}}, 'unsupported', None, True),
        ):
            sample = check_case(ScriptedClient([response]), 'Synthetic test', status, target)
            self.assertEqual(sample['passed'], passed)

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
        with patch('demo.strategies.llm_client.subprocess.run', return_value=self.response()) as run:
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
                with patch('demo.strategies.llm_client.subprocess.run', return_value=response) as run:
                    with self.assertRaisesRegex(LLMError, reason):
                        client.complete('test', 'JSON', {}, {}, 5)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(client.calls[0]['status'], 'failed')

    def test_hard_timeout_and_call_limit(self):
        client = LLMClient(self.settings(), max_calls=1)
        with patch('demo.strategies.llm_client.subprocess.run', side_effect=subprocess.TimeoutExpired('helper', 1)):
            with self.assertRaises(BackendTimeout):
                client.complete('test', 'JSON', {}, {}, 1)
        with self.assertRaisesRegex(LLMError, 'llm_call_limit_reached'):
            client.complete('test', 'JSON', {}, {}, 1)
        self.assertEqual(len(client.calls), 1)

    def test_context_limit_before_network(self):
        client = LLMClient(self.settings())
        with patch('demo.strategies.llm_client.subprocess.run') as run:
            with self.assertRaisesRegex(LLMError, 'llm_context_too_large'):
                client.complete('test', 'JSON', {'large': 'x' * 65536}, {}, 1)
            run.assert_not_called()

    def test_redirect_is_never_followed(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_http_error_body_not_exposed(self):
        import urllib.error
        with patch('demo.strategies.llm_client.urllib.request.build_opener') as opener:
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
                with patch('demo.strategies.llm_client.urllib.request.build_opener') as opener:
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
        with patch('demo.strategies.llm_client.subprocess.run', return_value=response) as run:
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
