"""Verify the local sample API can dispatch a task and read its worker result."""
import argparse
import json
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


def read_json(url, *, post=False):
    request = Request(url, method='POST' if post else 'GET')
    try:
        with urlopen(request, timeout=5) as response:
            return json.load(response)
    except HTTPError as exc:
        body = exc.read().decode('utf-8', errors='replace').strip()
        raise RuntimeError(
            f'Request to {url} failed with HTTP {exc.code}: {body or exc.reason}'
        ) from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:5000')
    parser.add_argument('--attempts', type=int, default=30)
    parser.add_argument('--poll-interval', type=float, default=1.0)
    args = parser.parse_args(argv)
    if args.attempts < 1:
        raise ValueError('--attempts must be at least 1')
    if args.poll_interval < 0:
        raise ValueError('--poll-interval must be non-negative')

    base = args.base_url.rstrip('/')
    task = read_json(base + '/api/process_data', post=True)
    task_id = task.get('task_id') if isinstance(task, dict) else None
    if not isinstance(task_id, str) or not task_id.strip():
        raise RuntimeError('Task submission did not return an identifier')
    task_url = base + '/api/tasks/' + quote(task_id, safe='')
    for attempt in range(args.attempts):
        payload = read_json(task_url)
        if payload == {'status': 'processed'}:
            print('Worker executed the sample task and the API returned its result.')
            return
        if isinstance(payload, dict) and payload.get('status') in ('failed', 'error'):
            raise RuntimeError(f'Worker task failed: {payload}')
        if attempt + 1 < args.attempts and args.poll_interval > 0:
            time.sleep(args.poll_interval)
    raise RuntimeError('Worker result was not available before the deadline')


if __name__ == '__main__':
    main()
