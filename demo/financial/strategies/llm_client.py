"""Bounded OpenAI-compatible Chat Completions transport, with no automatic retries.

Network I/O runs in a trusted controller subprocess. Its stdin carries the API
key, never command-line arguments or a MicroVM payload. The parent enforces a
wall-clock timeout even if DNS, TLS, or a streamed HTTP body stalls.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from microscope.configuration import ROOT, load_settings
from microscope.policy import InvalidAction
from microscope.backends.local import BackendError, BackendTimeout
from microscope.protocol import strict_json
from demo.financial.prompts import PROMPT_VERSION

MAX_HTTP_BYTES = 256 * 1024


class LLMError(BackendError):
    pass


def load_llm_settings(project_root=None):
    names = {'OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_MODEL', 'OPENAI_RESPONSE_FORMAT'}
    load_settings(names, project_root)
    if not os.environ.get('OPENAI_API_KEY') or not os.environ.get('OPENAI_MODEL'):
        raise RuntimeError('Set OPENAI_API_KEY and OPENAI_MODEL in your environment or local .env')
    settings = {'api_key': os.environ['OPENAI_API_KEY'], 'model': os.environ['OPENAI_MODEL'],
                'base_url': os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1',
                'response_format': os.environ.get('OPENAI_RESPONSE_FORMAT') or 'json_schema'}
    validate_settings(settings)
    return settings


def validate_settings(settings):
    url = urlsplit(settings['base_url'])
    local_http = url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1')
    if (not url.hostname or (url.scheme != 'https' and not local_http)
            or url.username or url.password or url.query or url.fragment):
        raise ValueError('OPENAI_BASE_URL must be HTTPS (HTTP allowed only on loopback), without URL credentials or query')
    if settings['response_format'] not in ('json_schema', 'json_object'):
        raise ValueError('OPENAI_RESPONSE_FORMAT must be json_schema or json_object')
    if not settings['api_key'] or not settings['model']:
        raise ValueError('LLM key and model are required')


class LLMClient:
    def __init__(self, settings, max_calls=6):
        validate_settings(settings)
        self.settings = dict(settings)
        self.max_calls = max_calls
        self.calls = []

    def complete(self, name, prompt, context, schema, timeout_seconds):
        if timeout_seconds <= 0:
            raise BackendTimeout('runtime_limit_reached')
        if len(self.calls) >= self.max_calls:
            raise LLMError('llm_call_limit_reached')
        content = json.dumps(context, ensure_ascii=False)
        input_bytes = len(content.encode('utf-8'))
        if input_bytes > 64 * 1024:
            raise LLMError('llm_context_too_large')
        response_format = {'type': self.settings['response_format']}
        if response_format['type'] == 'json_schema':
            response_format['json_schema'] = {'name': name, 'strict': True, 'schema': schema}
        else:
            # Compatibility mode still validates locally; it is never an automatic fallback.
            prompt += '\nRequired JSON schema: ' + json.dumps(schema)
        body = {'model': self.settings['model'], 'messages': [
            {'role': 'system', 'content': prompt}, {'role': 'user', 'content': content}],
            'response_format': response_format, 'max_completion_tokens': 2048,
            'stream': False, 'store': False, 'n': 1}
        timeout = min(timeout_seconds, 60)
        job = {'settings': self.settings, 'body': body, 'timeout': timeout}
        call = {'kind': name, 'status': 'started', 'context_bytes': input_bytes,
                'model': self.settings['model'], 'prompt_version': PROMPT_VERSION}
        self.calls.append(call)
        started = time.monotonic()
        try:
            environment = {name: os.environ[name] for name in ('PATH', 'LANG', 'LC_ALL', 'SYSTEMROOT')
                           if name in os.environ}
            result = subprocess.run(
                [sys.executable, '-m', 'demo.financial.strategies.llm_client', '--request'],
                input=json.dumps(job).encode(), capture_output=True, timeout=timeout,
                cwd=ROOT, env=environment, check=False,
            )
            if result.returncode or len(result.stdout) > MAX_HTTP_BYTES:
                raise LLMError('llm_transport_failed')
            packet = json.loads(result.stdout)
            if not packet.get('ok'):
                status = packet.get('http_status')
                if type(status) is int and 400 <= status <= 599:
                    call['http_status'] = status
                if packet.get('provider_error_code') in SAFE_ERROR_CODES:
                    call['provider_error_code'] = packet['provider_error_code']
                code = packet.get('error')
                if code not in ('llm_http_error', 'llm_network_error', 'llm_response_too_large'):
                    code = 'llm_transport_failed'
                raise LLMError(code)
            response = packet['response']
            usage = response.get('usage', {})
            call['usage'] = {key: value for key, value in usage.items()
                             if key in ('prompt_tokens', 'completion_tokens', 'total_tokens')
                             and type(value) is int and value >= 0}
            choices = response['choices']
            if len(choices) != 1:
                raise LLMError('llm_invalid_response')
            choice = choices[0]
            if choice['message'].get('refusal'):
                raise LLMError('llm_refused')
            if choice['finish_reason'] != 'stop':
                raise LLMError('llm_incomplete_response')
            value = choice['message']['content']
            if type(value) is not str:
                raise LLMError('llm_invalid_response')
            parsed = strict_json(value.encode())
            call['status'] = 'completed'
            return parsed
        except subprocess.TimeoutExpired:
            call['status'] = 'timeout'
            if timeout_seconds <= 60:
                raise BackendTimeout('runtime_limit_reached') from None
            raise LLMError('llm_request_timeout') from None
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, InvalidAction):
            call['status'] = 'failed'
            raise LLMError('llm_invalid_response') from None
        except LLMError:
            call['status'] = 'failed'
            raise
        finally:
            call['elapsed_seconds'] = time.monotonic() - started


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


SAFE_ERROR_CODES = {'invalid_api_key', 'insufficient_quota', 'model_not_found',
                    'invalid_json_schema', 'unsupported_parameter', 'invalid_value',
                    'rate_limit_exceeded', 'unsupported_value'}


def transport(job):
    """Make exactly one HTTP request; never return remote error bodies or secrets."""
    settings = job['settings']
    validate_settings(settings)
    request = urllib.request.Request(settings['base_url'].rstrip('/') + '/chat/completions',
                                     data=json.dumps(job['body']).encode(), headers={
                                         'Authorization': 'Bearer ' + settings['api_key'],
                                         'Content-Type': 'application/json'}, method='POST')
    try:
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=job['timeout']) as response:
            content = response.read(MAX_HTTP_BYTES + 1)
        if len(content) > MAX_HTTP_BYTES:
            return {'ok': False, 'error': 'llm_response_too_large'}
        return {'ok': True, 'response': json.loads(content)}
    except urllib.error.HTTPError as error:
        packet = {'ok': False, 'error': 'llm_http_error', 'http_status': error.code}
        try:
            code = json.loads(error.read(8192))['error']['code']
            if type(code) is str and code in SAFE_ERROR_CODES:
                packet['provider_error_code'] = code
        except Exception:
            pass
        return packet
    except Exception:
        return {'ok': False, 'error': 'llm_network_error'}


if __name__ == '__main__':
    try:
        packet = transport(json.loads(sys.stdin.buffer.read(256 * 1024)))
    except Exception:
        packet = {'ok': False, 'error': 'llm_transport_failed'}
    sys.stdout.write(json.dumps(packet))
