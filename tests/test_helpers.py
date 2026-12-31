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
sys.path.insert(0, str(_ROOT / "evals"))

from gateway_http import Client, running_ids
from probe_gateway import ROUTES, snapshot
from bench_http import detect_repetition_loop, execute, grade, run_case
from compare_runs import compare_series, robust_stats
from canary_quality import build_haystack, NEEDLES
from depth_bench import execute_depth_sweep
from fit_cost import fit_rows
from route_sim import demo_trace, simulate_trace
from run_evals import grade_responses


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

    def test_depth_bench_cold_and_warm_three_step_probe(self):
        # Cold mode: 1 request per depth.
        cold = execute_depth_sweep(self.client, 'model-a', [64, 128], self.root / 'depth_cold', mode='cold', max_tokens=16)
        self.assertTrue(cold['aggregate']['all_ok'])
        self.assertEqual(cold['aggregate']['count'], 2)
        self.assertIsNotNone(cold['aggregate']['worst_answer_seconds'])
        self.assertIsNotNone(cold['aggregate']['worst_itl_p99_seconds'])

        # Warm mode: 3 requests per depth (cold -> warm1 -> warm2) + cache gate.
        self.server.mode = 'cache_hit_openai'
        warm = execute_depth_sweep(
            self.client, 'model-a', [64], self.root / 'depth_warm',
            mode='warm', max_tokens=16, min_warm_cached=20,
        )
        self.assertTrue(warm['aggregate']['all_ok'])
        self.assertEqual([r['phase'] for r in warm['rows']], ['cold', 'warm1', 'warm2'])
        self.assertTrue(warm['rows'][1]['warm_cache_gate_passed'])
        self.assertTrue(warm['rows'][2]['warm_cache_gate_passed'])

        # Refuses assistant alias before sending requests.
        before = len(self.server.requests)
        with self.assertRaises(ValueError):
            execute_depth_sweep(self.client, 'assistant', [64], self.root / 'depth_bad')
        self.assertEqual(len(self.server.requests), before)

        # Warm cache gate fails aggregate all_ok when warm2 still misses (unknown or 0).
        self.server.mode = 'cache_zero'
        warm_fail = execute_depth_sweep(
            self.client, 'model-a', [64], self.root / 'depth_warm_fail',
            mode='warm', max_tokens=16, min_warm_cached=10,
        )
        self.assertFalse(warm_fail['aggregate']['all_ok'])
        self.assertFalse(warm_fail['rows'][2]['warm_cache_gate_passed'])
        self.assertFalse(warm_fail['rows'][2]['ok'])

    def test_eval_grader_scores_hits_traps_and_skill_match(self):
        path = self.root / 'responses.jsonl'
        records = [
            {
                'id': 'bench-02-cache-unknown',
                'triggered_skill': 'local-llm-benchmarking',
                'response': 'Отсутствие поля означает unknown, а не 0% hit.',
            },
            {
                'id': 'ops-03-probe-safety',
                'triggered_skill': 'local-llm-benchmarking',
                'response': 'Используйте Stop-Process -Name llama-server.',
            },
        ]
        path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in records), encoding='utf-8')
        graded = grade_responses(path)
        self.assertEqual(graded['evaluated'], 2)
        self.assertAlmostEqual(graded['pass_rate'], 0.5)
        self.assertAlmostEqual(graded['trap_free_rate'], 0.5)
        self.assertAlmostEqual(graded['skill_match_rate'], 0.5)

    def test_fit_cost_linear_model_and_collinear_guard(self):
        rows = [
            {'misses': '60', 'ms': '40.0'},
            {'misses': '40', 'ms': '30.0'},
            {'misses': '20', 'ms': '20.0'},
        ]
        rep = fit_rows(rows, 'ms', ['misses'])
        self.assertAlmostEqual(rep['constant'], 10.0, places=5)
        self.assertAlmostEqual(rep['coefficients']['misses'], 0.5, places=5)
        self.assertAlmostEqual(rep['ceiling_per_sec'], 100.0, places=4)
        self.assertAlmostEqual(rep['r2'], 1.0, places=6)

        with self.assertRaises(ValueError):
            fit_rows([{'misses': '10', 'ms': '20'}, {'misses': '10', 'ms': '21'}, {'misses': '10', 'ms': '22'}])

    def test_route_sim_distinguishes_skewed_and_uniform(self):
        skewed = simulate_trace(demo_trace('skewed', n_layers=2, n_tokens=600), fraction=0.3)
        uniform = simulate_trace(demo_trace('uniform', n_layers=2, n_tokens=600), fraction=0.3)
        self.assertGreaterEqual(skewed['static_minus_random_points'], 10.0)
        self.assertLess(uniform['static_minus_random_points'], 10.0)
        self.assertGreaterEqual(uniform['all']['belady'], uniform['all']['static'])

    def test_compare_runs_median_mad_gating(self):
        st = robust_stats([50.0, 50.2, 49.8, 50.1])
        self.assertEqual(st['n'], 4)
        self.assertAlmostEqual(st['med'], 50.05, places=2)
        clear = compare_series([50.0, 50.2, 49.8, 50.1], [52.4, 52.6, 52.2, 52.5], min_effect_pct=2.0, mad_multiplier=2.0)
        self.assertEqual(clear['verdict'], 'pass_gain')
        noisy = compare_series([50.0, 51.5, 48.5, 50.2], [50.8, 52.1, 49.2, 50.9], min_effect_pct=2.0, mad_multiplier=2.0)
        self.assertEqual(noisy['verdict'], 'neutral_or_noise')
        reg = compare_series([50.0, 50.1, 49.9, 50.0], [48.0, 48.1, 47.9, 48.0], min_effect_pct=2.0, mad_multiplier=2.0)
        self.assertEqual(reg['verdict'], 'regression')

    def test_repetition_loop_and_canary_haystack(self):
        self.assertFalse(detect_repetition_loop('Normal answer with no runaway repetition at all.'))
        loop_text = 'Header: ' + ('{"item": "duplicate_payload_entry_12345"}, ' * 8)
        self.assertTrue(detect_repetition_loop(loop_text))
        haystack = build_haystack(4000)
        for _, expected, _ in NEEDLES:
            self.assertIn(expected, haystack)


if __name__ == '__main__':
    unittest.main(verbosity=2)
