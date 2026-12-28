"""Read gateway status without touching upstream/load/inference endpoints."""
import argparse
from datetime import datetime, timezone
import json
from urllib.error import HTTPError
from gateway_http import Client, running_ids

ROUTES = ('/health', '/api/version', '/v1/models', '/running', '/api/profiles')


def snapshot(client):
    out = {'time_utc': datetime.now(timezone.utc).isoformat(), 'base_url': client.base, 'routes': {}}
    for route in ROUTES:
        try:
            value = client.get(route)
            if route == '/api/version':
                value = {k: value.get(k) for k in ('version', 'commit', 'build_date')}
            elif route == '/v1/models':
                value = [{'id': r.get('id'), 'status': r.get('status')} for r in value.get('data', [])]
            elif route == '/running':
                running_ids(value)  # Unknown schema must not look like an idle gateway.
                value = [{k: r.get(k) for k in ('model', 'state', 'status')} for r in value.get('running', [])]
            elif route == '/api/profiles':
                profiles = value.get('profiles', {})
                value = {'active': value.get('active'),
                         'profile_ids': list(profiles) if isinstance(profiles, dict) else
                         [r.get('id', r.get('name')) for r in profiles if isinstance(r, dict)]}
            out['routes'][route] = {'ok': True, 'result': value}
        except HTTPError as error:
            out['routes'][route] = {'ok': False, 'http_status': error.code}
        except Exception as error:
            out['routes'][route] = {'ok': False, 'error_type': type(error).__name__}
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base-url', required=True)
    p.add_argument('--token-env', default='LLAMA_SWAP_API_KEY')
    p.add_argument('--timeout', type=float, default=5)
    a = p.parse_args()
    c = Client(a.base_url, a.token_env, a.timeout)
    result = snapshot(c)
    print(c.clean(json.dumps(result, ensure_ascii=False, indent=2)))
    return 0 if all(r['ok'] for r in result['routes'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
