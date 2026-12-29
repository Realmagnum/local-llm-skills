"""Isolated protocol/lifecycle guard tests; only an ephemeral loopback fake server is contacted."""
import json
import os
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "skills" / "local-llm-ops" / "scripts"))
sys.path.insert(0, str(_ROOT / "skills" / "local-llm-benchmarking" / "scripts"))

from gateway_http import Client, running_ids
from probe_gateway import ROUTES, snapshot
from bench_http import execute, grade, run_case


class FakeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append(('GET', self.path))
        values = {
            '/health': 'OK', '/api/version': {'version': 'test'},
            '/v1/models': {'data': [{'id': 'model-a'}]},
            '/running': {'running': [{'model': 'model-a', 'cmd': 'DO-NOT-EXPOSE'}]},
            '/api/profiles': {'active': 'strata', 'profiles': {'strata': {'pins': {'assistant': 'model-a'}}}},
        }
        if self.server.mode == 'bad_schema':
            values['/running'] = {'unexpected': []}
        self.send_response(200 if self.path in values else 404)
        self.end_headers()
        value = values.get(self.path, {})
        self.wfile.write((value if isinstance(value, str) else json.dumps(value)).encode())

    def do_POST(self):
        self.server.calls.append(('POST', self.path))
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append(req)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        mode = self.server.mode
        def emit(value):
            self.wfile.write(('data: ' + json.dumps(value, ensure_ascii=False) + '\n\n').encode('utf-8'))
        self.wfile.write(b': heartbeat\n\n')
        if mode == 'tool':
            emit({'choices': [{'index': 0, 'delta': {'tool_calls': [{'index': 0, 'id': 'call_1',
                  'function': {'name': 'weather', 'arguments': '{"city":'}}]}}]})
            emit({'choices': [{'index': 0, 'delta': {'tool_calls': [{'index': 0,
                  'function': {'arguments': '"Москва"}'}}]}, 'finish_reason': 'tool_calls'}]})
        else:
            emit({'choices': [{'index': 0, 'delta': {'reasoning_content': 'thinking'}}]})
            text = 'wrong' if mode == 'wrong' else ('test-secret' if mode == 'secret' else '42')
            event = {'choices': [{'index': 0, 'delta': {'content': text},
                     'finish_reason': 'length' if mode == 'length' else 'stop'}]}
            if mode == 'truncated':
                event['truncated'] = True
            emit(event)
        usage = {'prompt_tokens': 30, 'completion_tokens': 3}
        final_event = {'choices': [], 'usage': usage}
        if mode == 'cache_hit_openai':
            usage['prompt_tokens_details'] = {'cached_tokens': 24}
        elif mode == 'cache_hit_llamacpp':
            final_event['timings'] = {'cache_n': 16, 'prompt_n': 14}
        elif mode == 'cache_zero':
            final_event['timings'] = {'cache_n': 0, 'prompt_n': 30}
        emit(final_event)
        if mode != 'incomplete':
            self.wfile.write(b'data: [DONE]\n\n')


class HelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), FakeHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.server.calls, self.server.requests, self.server.mode = [], [], 'normal'
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = Client(self.url, token_env='EXPERT_TEST_KEY', timeout=3)

    def case(self, model='model-a', **extras):
        return {'id': 'math', 'request': {'model': model, 'messages': [{'role': 'user', 'content': '17 + 25?'}],
                'max_tokens': 16}, 'check': {'kind': 'exact', 'expected': '42'}, **extras}

    def test_probe_uses_only_non_loading_routes_and_hides_commands(self):
        result = snapshot(self.client)
        self.assertEqual(self.server.calls, [('GET', route) for route in ROUTES])
        self.assertNotIn('DO-NOT-EXPOSE', json.dumps(result))
        self.assertEqual(result['routes']['/api/profiles']['result']['active'], 'strata')

    def test_default_refuses_loading_and_assistant_before_post(self):
        for model in ('model-b', 'assistant'):
            with self.assertRaises(ValueError):
                run_case(self.client, self.case(model), self.root / model)
        self.assertEqual(self.server.requests, [])

    def test_explicit_switch_flag_allows_a_different_id(self):
        row = run_case(self.client, self.case('model-b'), self.root / 'switch', allow_switch=True)
        self.assertTrue(row['passed'])
        self.assertEqual(self.server.requests[0]['model'], 'model-b')

    def test_sse_usage_and_reasoning_are_separate_from_answer(self):
        row = run_case(self.client, self.case(expected_prompt_tokens=30), self.root / 'ok')
        self.assertTrue(row['passed'])
        self.assertEqual(row['content'], '42')
        self.assertEqual(row['reasoning'], 'thinking')
        self.assertEqual(row['usage']['completion_tokens'], 3)
        self.assertLessEqual(row['first_reasoning_seconds'], row['first_output_seconds'])
        self.assertNotIn('tokens_per_second', row)

    def test_missing_done_length_truncation_and_wrong_counts_fail(self):
        for mode in ('incomplete', 'length', 'truncated'):
            self.server.mode = mode
            self.assertFalse(run_case(self.client, self.case(), self.root / mode)['passed'])
        self.server.mode = 'normal'
        self.assertFalse(run_case(self.client, self.case(expected_prompt_tokens=31), self.root / 'count')['passed'])

    def test_fragmented_unicode_tool_arguments(self):
        self.server.mode = 'tool'
        case = self.case()
        case['check'] = {'kind': 'tool_call', 'name': 'weather', 'arguments': {'city': 'Москва'}}
        self.assertTrue(run_case(self.client, case, self.root / 'tool')['passed'])

    def test_json_check_distinguishes_missing_null_boolean_and_number(self):
        result = {'content': '{"value":false}', 'tool_calls': []}
        self.assertFalse(grade(result, {'kind': 'json_fields', 'expected': {'value': 0}}))
        self.assertFalse(grade(result, {'kind': 'json_fields', 'expected': {'missing': None}}))
        self.assertTrue(grade(result, {'kind': 'json_fields', 'expected': {'value': False}}))
        self.assertFalse(grade({'content': '{"x":NaN}', 'tool_calls': []},
                               {'kind': 'json_fields', 'expected': {'x': None}}))

    def test_invalid_case_does_not_send_a_request(self):
        case = self.case()
        case['check'] = {'kind': 'contains', 'expected': ''}
        with self.assertRaises(ValueError):
            run_case(self.client, case, self.root / 'invalid')
        self.assertEqual(self.server.calls, [])

    def test_first_failure_stops_matrix_and_preserves_summary(self):
        self.server.mode = 'wrong'
        cases = self.root / 'cases.jsonl'
        cases.write_text('\n'.join(json.dumps(self.case(id=id)) for id in ('a', 'b')), encoding='utf-8')
        rows = execute(self.client, cases, self.root / 'run')
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]['passed'])
        self.assertEqual(len(self.server.requests), 1)
        self.assertTrue((self.root / 'run' / '000' / 'response.sse').exists())
        with self.assertRaises(FileExistsError):
            execute(self.client, cases, self.root / 'run')

    def test_credential_redaction_and_url_validation(self):
        self.server.mode = 'secret'
        with patch.dict(os.environ, {'EXPERT_TEST_KEY': 'test-secret'}):
            client = Client(self.url, 'EXPERT_TEST_KEY', 3)
            case = self.case()
            case['check']['expected'] = 'test-secret'
            folder = self.root / 'secret'
            self.assertTrue(run_case(client, case, folder)['passed'])
            for path in folder.iterdir():
                self.assertNotIn('test-secret', path.read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            Client('http://user:password@localhost:9292')

    def test_unknown_running_schema_is_not_assumed_idle(self):
        with self.assertRaises(ValueError):
            running_ids({'unexpected': []})
        self.server.mode = 'bad_schema'
        self.assertFalse(snapshot(self.client)['routes']['/running']['ok'])

    def test_extra_tool_or_missing_call_identity_fails(self):
        call = {'id': '1', 'type': 'function', 'function': {'name': 'f', 'arguments': '{}'}}
        check = {'kind': 'tool_call', 'name': 'f', 'arguments': {}}
        self.assertFalse(grade({'content': '', 'tool_calls': [call, call], 'finish_reason': 'tool_calls'}, check))
        self.assertFalse(grade({'content': '', 'tool_calls': [call], 'finish_reason': 'stop'}, check))

    def test_cache_telemetry_distinguishes_zero_hit_and_unknown(self):
        # No cache field -> status is unknown, not 0; min_cached_tokens=0 must fail.
        unknown = run_case(self.client, self.case(), self.root / 'cache_unknown')
        self.assertTrue(unknown['passed'])
        self.assertEqual(unknown['cache_read_status'], 'unknown')
        self.assertIsNone(unknown['cache_read_tokens'])
        self.assertFalse(run_case(self.client, self.case(min_cached_tokens=0), self.root / 'cache_unknown_req')['passed'])

        # Explicit 0 from llama-server timings.cache_n -> observed.
        self.server.mode = 'cache_zero'
        zero_ok = run_case(self.client, self.case(min_cached_tokens=0), self.root / 'cache_zero_ok')
        self.assertTrue(zero_ok['passed'])
        self.assertEqual(zero_ok['cache_read_status'], 'observed')
        self.assertEqual(zero_ok['cache_read_tokens'], 0)
        self.assertEqual(zero_ok['cache_read_source'], 'timings.cache_n')
        self.assertFalse(run_case(self.client, self.case(min_cached_tokens=1), self.root / 'cache_zero_fail')['passed'])

        # OpenAI prompt_tokens_details.cached_tokens hit.
        self.server.mode = 'cache_hit_openai'
        hit_oa = run_case(self.client, self.case(min_cached_tokens=20), self.root / 'cache_oa')
        self.assertTrue(hit_oa['passed'])
        self.assertEqual(hit_oa['cache_read_tokens'], 24)
        self.assertEqual(hit_oa['cache_read_source'], 'usage.prompt_tokens_details.cached_tokens')

        # llama-server timings.cache_n hit.
        self.server.mode = 'cache_hit_llamacpp'
        hit_lc = run_case(self.client, self.case(min_cached_tokens=16), self.root / 'cache_lc')
        self.assertTrue(hit_lc['passed'])
        self.assertEqual(hit_lc['cache_read_tokens'], 16)
        self.assertEqual(hit_lc['cache_read_source'], 'timings.cache_n')

        # Invalid min_cached_tokens fails before POST.
        for bad in (-1, True, '10'):
            with self.assertRaises(ValueError):
                run_case(self.client, self.case(min_cached_tokens=bad), self.root / f'bad_{bad}')

    def test_itl_percentiles_computed_for_multi_chunk_stream(self):
        row = run_case(self.client, self.case(), self.root / 'itl')
        self.assertTrue(row['passed'])
        itl = row['itl_seconds']
        self.assertIsNotNone(itl)
        self.assertEqual(itl['count'], 1)
        self.assertGreaterEqual(itl['p50'], 0.0)
        self.assertLessEqual(itl['p50'], itl['p95'])
        self.assertLessEqual(itl['p95'], itl['p99'])
        self.assertLessEqual(itl['p99'], itl['max'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
