"""Run synthetic SSE cases sequentially. No model unload, profile changes or hidden retries."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError
from gateway_http import Client, running_ids


def _is_nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def detect_repetition_loop(text, min_block=32, repeats=4):
    """Detect degenerate tail repetition loops (e.g. runaway finish_reason=length)."""
    s = (text or '').strip()
    if len(s) < min_block * repeats:
        return False
    tail = s[-(min_block * repeats * 2):]
    for block_len in range(min_block, min(256, len(tail) // repeats) + 1, 8):
        chunk = tail[-block_len:]
        if tail.count(chunk) >= repeats:
            return True
    return False


def sample_gpu_telemetry():
    """Best-effort single nvidia-smi snapshot (clocks, temp, power, VRAM); returns None if unavailable."""
    try:
        r = subprocess.run(
            [
                'nvidia-smi',
                '--query-gpu=memory.used,memory.total,temperature.gpu,clocks.gr,clocks.mem,power.draw',
                '--format=csv,noheader,nounits',
            ],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return None
        v = [x.strip() for x in r.stdout.strip().splitlines()[0].split(',')]
        return {
            'used_mib': int(float(v[0])),
            'total_mib': int(float(v[1])),
            'temp_c': int(float(v[2])),
            'clock_gr_mhz': int(float(v[3])),
            'clock_mem_mhz': int(float(v[4])),
            'power_w': round(float(v[5]), 1),
        }
    except Exception:
        return None


def extract_cache_read(usage, timings):
    if isinstance(timings, dict) and _is_nonneg_int(timings.get('cache_n')):
        return timings['cache_n'], 'timings.cache_n'
    if isinstance(usage, dict):
        details = usage.get('prompt_tokens_details')
        if isinstance(details, dict) and _is_nonneg_int(details.get('cached_tokens')):
            return details['cached_tokens'], 'usage.prompt_tokens_details.cached_tokens'
        if _is_nonneg_int(usage.get('cached_tokens')):
            return usage['cached_tokens'], 'usage.cached_tokens'
    return None, None


def summarize_itl(chunk_times):
    if len(chunk_times) < 2:
        return None
    gaps = sorted(b - a for a, b in zip(chunk_times, chunk_times[1:]))
    def pct(p):
        idx = max(0, min(len(gaps) - 1, math.ceil(p * len(gaps)) - 1))
        return gaps[idx]
    return {'count': len(gaps), 'p50': pct(0.50), 'p95': pct(0.95), 'p99': pct(0.99), 'max': gaps[-1]}


def parse_json(text):
    def reject_constant(value):
        raise ValueError('Non-finite JSON number')
    return json.loads(text, parse_constant=reject_constant)


def json_equal(a, b):
    # bool is an int subclass in Python: compare JSON types as well as values.
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    return a == b


def grade(result, check):
    text, kind = result['content'].strip(), check['kind']
    if kind == 'exact':
        return text == check['expected']
    if kind == 'contains':
        return check['expected'] in text
    if kind == 'json_fields':
        try:
            value = parse_json(text)
            return isinstance(value, dict) and all(k in value and json_equal(value[k], v)
                                                  for k, v in check['expected'].items())
        except (ValueError, AttributeError):
            return False
    if kind == 'tool_call':
        if result.get('finish_reason') != 'tool_calls' or len(result['tool_calls']) != 1:
            return False
        for call in result['tool_calls']:
            if not call.get('id') or call.get('type') != 'function':
                return False
            fn = call.get('function', {})
            try:
                if fn.get('name') == check['name'] and json_equal(parse_json(fn['arguments']), check['arguments']):
                    return True
            except (ValueError, KeyError):
                pass
        return False
    raise ValueError('Unsupported check kind')


def read_stream(response, raw_file, client, started):
    if 'text/event-stream' not in response.headers.get('Content-Type', ''):
        raise ValueError('Expected SSE Content-Type')
    result = dict(content='', reasoning='', tool_calls=[], finish_reason=None, done=False,
                  first_reasoning_seconds=None, first_output_seconds=None, usage=None, timings=None, truncated=False,
                  cache_read_tokens=None, cache_read_source=None, cache_read_status='unknown', itl_seconds=None)
    tools, data_lines, chunk_times = {}, [], []

    def event(data):
        now = time.monotonic() - started
        if data == '[DONE]':
            result['done'] = True
            return
        item = parse_json(data)
        if item.get('error'):
            raise ValueError('SSE error event')
        for key in ('usage', 'timings'):
            if item.get(key) is not None:
                result[key] = item[key]
        if item.get('truncated') is True:
            result['truncated'] = True
        if 'id_slot' in item:
            result['id_slot'] = item['id_slot']
        for choice in item.get('choices', []):
            if choice.get('index', 0) != 0:
                raise ValueError('Only a single choice is supported')
            delta = choice.get('delta') or {}
            reasoning = delta.get('reasoning_content') or delta.get('reasoning') or ''
            if reasoning:
                result['reasoning'] += reasoning
                if result['first_reasoning_seconds'] is None:
                    result['first_reasoning_seconds'] = now
            content = delta.get('content') or ''
            calls = delta.get('tool_calls') or []
            if reasoning or content or calls:
                chunk_times.append(now)
            if (content or calls) and result['first_output_seconds'] is None:
                result['first_output_seconds'] = now
            result['content'] += content
            for call in calls:
                index = call.get('index', 0)
                target = tools.setdefault(index, {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                if call.get('id'):
                    target['id'] += call['id']
                for key in ('name', 'arguments'):
                    target['function'][key] += (call.get('function') or {}).get(key) or ''
            if choice.get('finish_reason'):
                result['finish_reason'] = choice['finish_reason']

    for raw in response:
        if time.monotonic() - started > client.timeout:
            raise TimeoutError('Wall-clock limit reached between SSE lines')
        line = raw.decode('utf-8')
        raw_file.write(client.clean(line))
        raw_file.flush()
        if not line.strip():
            if data_lines:
                event('\n'.join(data_lines))
                data_lines.clear()
                if result['done']:
                    break
        elif line.startswith('data:'):
            data_lines.append(line[5:].lstrip().rstrip('\r\n'))
    if data_lines:
        event('\n'.join(data_lines))
    result['tool_calls'] = [tools[k] for k in sorted(tools)]
    result['total_seconds'] = time.monotonic() - started
    cached, source = extract_cache_read(result['usage'], result['timings'])
    result['cache_read_tokens'] = cached
    result['cache_read_source'] = source
    result['cache_read_status'] = 'observed' if cached is not None else 'unknown'
    result['itl_seconds'] = summarize_itl(chunk_times)
    result['loop_detected'] = detect_repetition_loop(result['content'])
    return result


def validate_case(case):
    if not isinstance(case.get('id'), str) or not case['id']:
        raise ValueError('Case ID must be a nonempty string')
    request = case['request']
    model = request.get('model')
    if not isinstance(model, str) or not model or model == 'assistant':
        raise ValueError('Use an explicit concrete model ID, not assistant')
    if request.get('n', 1) != 1:
        raise ValueError('Only n=1 is supported')
    check = case.get('check', {})
    kind = check.get('kind')
    if kind not in ('exact', 'contains', 'json_fields', 'tool_call'):
        raise ValueError('A supported correctness check is required')
    if kind in ('exact', 'contains') and not isinstance(check.get('expected'), str):
        raise ValueError('Text checks require a string expected value')
    if kind == 'contains' and not check['expected']:
        raise ValueError('A contains check needs a nonempty expected string')
    if kind == 'json_fields' and (not isinstance(check.get('expected'), dict) or not check['expected']):
        raise ValueError('json_fields needs a nonempty expected object')
    if kind == 'tool_call' and (not check.get('name') or not isinstance(check.get('arguments'), dict)):
        raise ValueError('tool_call needs a name and an arguments object')
    if 'min_cached_tokens' in case and not _is_nonneg_int(case['min_cached_tokens']):
        raise ValueError('min_cached_tokens must be a non-negative integer')


def run_case(client, case, folder, allow_switch=False):
    validate_case(case)
    request = dict(case['request'])
    model = request['model']
    running = client.get('/running')
    if model not in running_ids(running) and not allow_switch:
        raise ValueError('Model is not running; this run does not permit loading/switching')
    request['stream'] = True
    request['stream_options'] = {**request.get('stream_options', {}), 'include_usage': True}
    folder.mkdir()
    client.write_json(folder / 'request.json', request)
    started = time.monotonic()
    try:
        with client.open('/v1/chat/completions', request) as response, (folder / 'response.sse').open('w', encoding='utf-8', newline='') as raw:
            result = read_stream(response, raw, client, started)
        allowed_finish = {'stop', 'tool_calls'} | ({'length'} if case.get('allow_length', False) else set())
        complete = (result['done'] and result['finish_reason'] in allowed_finish
                    and not result['truncated'] and not result.get('loop_detected', False))
        if 'expected_prompt_tokens' in case:
            complete = complete and (result.get('usage') or {}).get('prompt_tokens') == case['expected_prompt_tokens']
        if 'expected_slot' in case:
            complete = complete and result.get('id_slot') == case['expected_slot']
        if 'min_cached_tokens' in case:
            complete = (complete and result.get('cache_read_status') == 'observed'
                        and result.get('cache_read_tokens') >= case['min_cached_tokens'])
        result.update(case_id=case['id'], requested_model=model,
                      protocol_complete=bool(complete), check_passed=grade(result, case['check']))
        result['passed'] = result['protocol_complete'] and result['check_passed']
    except Exception as error:
        result = {'case_id': case['id'], 'requested_model': model, 'passed': False,
                  'error_type': type(error).__name__, 'total_seconds': time.monotonic() - started}
        if isinstance(error, HTTPError):
            result['http_status'] = error.code
    client.write_json(folder / 'result.json', result)
    return result


def execute(client, cases_path, out, allow_switch=False):
    source = cases_path.read_bytes()
    cases = [parse_json(line) for line in source.decode('utf-8-sig').splitlines() if line.strip()]
    if not cases or len({c['id'] for c in cases}) != len(cases):
        raise ValueError('Provide nonempty cases with unique IDs')
    for case in cases:
        validate_case(case)
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(time_utc=datetime.now(timezone.utc).isoformat(),
                    base_url=client.base, cases_sha256=hashlib.sha256(source).hexdigest(), allow_switch=allow_switch,
                    gpu_pre=sample_gpu_telemetry(),
                    note='Client timing only; obtain runtime throughput and tokenization separately')
    client.write_json(out / 'manifest.json', manifest)
    rows = []
    for index, case in enumerate(cases):
        try:
            row = run_case(client, case, out / f'{index:03}', allow_switch)
        except Exception as error:
            row = {'case_id': case.get('id'), 'passed': False, 'error_type': type(error).__name__,
                   'error': client.clean(str(error))}
        rows.append(row)
        client.write_json(out / 'summary.json', rows)
        if not row['passed']:
            break
    manifest['gpu_post'] = sample_gpu_telemetry()
    client.write_json(out / 'manifest.json', manifest)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base-url', required=True)
    p.add_argument('--cases', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--token-env', default='LLAMA_SWAP_API_KEY')
    p.add_argument('--timeout', type=float, default=600)
    p.add_argument('--allow-switch', action='store_true')
    a = p.parse_args()
    client = Client(a.base_url, a.token_env, a.timeout)
    rows = execute(client, a.cases, a.out, a.allow_switch)
    print(client.clean(json.dumps(rows, ensure_ascii=False, indent=2)))
    return 0 if all(r['passed'] for r in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
