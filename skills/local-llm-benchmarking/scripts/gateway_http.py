"""Small stdlib client. No implicit retries, redirects, config writes or model controls."""
import json
import os
from urllib.parse import urlsplit
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, base_url, token_env='LLAMA_SWAP_API_KEY', timeout=10):
        u = urlsplit(base_url)
        if u.scheme not in ('http', 'https') or not u.netloc or u.username or u.password or u.query or u.fragment:
            raise ValueError('Use an http(s) gateway URL without credentials, query or fragment')
        self.base = base_url.rstrip('/')
        if self.base.endswith('/v1'):
            self.base = self.base[:-3]
        self.token = os.environ.get(token_env, '').strip()
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect())

    def clean(self, value):
        return value.replace(self.token, '[REDACTED]') if self.token else value

    def open(self, route, payload=None):
        headers = {'Accept': 'application/json'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        data = None
        if payload is not None:
            headers.update({'Content-Type': 'application/json', 'Accept': 'text/event-stream'})
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(self.base + route, data=data, headers=headers)
        return self.opener.open(req, timeout=self.timeout)

    def get(self, route):
        with self.open(route) as response:
            raw = response.read()
            return raw.decode('utf-8') if route == '/health' else json.loads(raw)

    def write_json(self, path, value):
        path.write_text(self.clean(json.dumps(value, ensure_ascii=False, indent=2)) + '\n', encoding='utf-8')


def running_ids(data):
    if not isinstance(data, dict) or not isinstance(data.get('running'), list):
        raise ValueError('Unknown /running schema; inspect the installed gateway version')
    ids = set()
    for row in data['running']:
        if not isinstance(row, dict) or not isinstance(row.get('model'), str):
            raise ValueError('Unknown /running model schema')
        ids.add(row['model'])
    return ids
