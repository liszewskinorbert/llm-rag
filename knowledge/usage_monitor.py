"""OpenAI API token capture and persistent cost estimates for Django RAG v4.15.0.

Does not collect prompts, responses or API keys. Only tracks HTTPS requests
sent to api.openai.com while an explicit capture context is active.
"""
from __future__ import annotations

from contextlib import contextmanager, closing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit
import logging
import sqlite3
import uuid

LOG = logging.getLogger(__name__)
_ACTIVE_CALLS = ContextVar('rag_openai_calls', default=None)
MILLION = Decimal(1_000_000)

# Standard USD prices per 1 million tokens, checked 2026-12-02.
# Other model names deliberately return unknown cost rather than wrong amounts.
PRICES = {
    'gpt-5.4-mini': {
        'input': Decimal('0.75'),
        'cached_input': Decimal('0.075'),
        'output': Decimal('4.50'),
        'version': '2026-12-02',
    },
}


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _int_or_none(value):
    try:
        value = int(value)
        return value if value >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _price_for_model(model):
    if model == 'gpt-5.4-mini' or (model or '').startswith('gpt-5.4-mini-'):
        return PRICES['gpt-5.4-mini']
    return None


def parse_usage(payload, requested_model=''):
    """Normalize Responses and Chat Completions API usage objects.

    Return None for absent usage. Never guess tokens from response length.
    """
    usage = _get(payload, 'usage')
    if usage is None:
        return None
    input_tokens = _int_or_none(_get(usage, 'input_tokens', _get(usage, 'prompt_tokens')))
    output_tokens = _int_or_none(_get(usage, 'output_tokens', _get(usage, 'completion_tokens')))
    if input_tokens is None or output_tokens is None:
        return None
    total_tokens = _int_or_none(_get(usage, 'total_tokens'))
    if total_tokens is None:
        total_tokens = input_tokens + output_tokens
    input_details = _get(usage, 'input_tokens_details', _get(usage, 'prompt_tokens_details', {}))
    output_details = _get(usage, 'output_tokens_details', _get(usage, 'completion_tokens_details', {}))
    cached = _int_or_none(_get(input_details, 'cached_tokens', 0))
    cached = min(input_tokens, cached if cached is not None else 0)
    reasoning = _int_or_none(_get(output_details, 'reasoning_tokens'))
    model = _get(payload, 'model') or requested_model or ''
    prices = _price_for_model(model)
    cost = None
    if prices is not None:
        cost = ((Decimal(input_tokens - cached) * prices['input'] +
                 Decimal(cached) * prices['cached_input'] +
                 Decimal(output_tokens) * prices['output']) / MILLION)
        cost = cost.quantize(Decimal('0.00000001'), rounding=ROUND_HALF_UP)
    return {
        'model': model, 'input_tokens': input_tokens, 'cached_input_tokens': cached,
        'output_tokens': output_tokens, 'reasoning_tokens': reasoning,
        'total_tokens': total_tokens, 'cost_usd': str(cost) if cost is not None else None,
        'price_version': prices['version'] if prices else None,
        'rate_input': str(prices['input']) if prices else None,
        'rate_cached_input': str(prices['cached_input']) if prices else None,
        'rate_output': str(prices['output']) if prices else None,
    }


@contextmanager
def capture_calls():
    """Capture only OpenAI requests made by the current thread/context."""
    calls = []
    token = _ACTIVE_CALLS.set(calls)
    try:
        yield calls
    finally:
        _ACTIVE_CALLS.reset(token)


def tracked_post(*args, **kwargs):
    """Drop-in replacement for requests.post in ai_providers.py.

    Returns the original Response unchanged. No prompt, response body or auth
    headers are persisted. Does not swallow HTTP errors from requests.
    """
    import requests
    url = args[0] if args else kwargs.get('url', '')
    capture = _ACTIVE_CALLS.get()
    tracked = capture is not None and urlsplit(str(url)).hostname == 'api.openai.com'
    response = requests.post(*args, **kwargs)
    if tracked and response.ok:
        try:
            body = response.json()
            request_json = kwargs.get('json') or {}
            requested_model = _get(request_json, 'model', '')
            record = parse_usage(body, requested_model)
            if record:
                capture.append(record)
            else:
                capture.append({'model': _get(body, 'model', requested_model),
                                'usage_missing': True})
        except (ValueError, TypeError, AttributeError) as exc:
            LOG.warning('Nie można odczytać metryk OpenAI usage: %s', exc)
            capture.append({'model': '', 'usage_missing': True})
    return response


def summarize_calls(calls):
    known = [r for r in calls if not r.get('usage_missing')]
    missing = len(calls) - len(known)
    costs = [Decimal(r['cost_usd']) for r in known if r.get('cost_usd') is not None]
    return {
        'calls': len(calls), 'usage_missing_calls': missing,
        'input_tokens': sum(r['input_tokens'] for r in known),
        'cached_input_tokens': sum(r['cached_input_tokens'] for r in known),
        'output_tokens': sum(r['output_tokens'] for r in known),
        'total_tokens': sum(r['total_tokens'] for r in known),
        'cost_usd': str(sum(costs)) if len(costs) == len(known) and not missing and known else None,
        'models': ', '.join(sorted(set(r.get('model', '') for r in calls if r.get('model')))),
        'from_cache': False,
    }


def _connect(db_path):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.execute('PRAGMA busy_timeout=10000')
    conn.execute('''CREATE TABLE IF NOT EXISTS api_usage (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, owner_id TEXT NOT NULL,
        request_key TEXT NOT NULL, call_index INTEGER NOT NULL, model TEXT NOT NULL,
        input_tokens INTEGER, cached_input_tokens INTEGER, output_tokens INTEGER,
        reasoning_tokens INTEGER, total_tokens INTEGER, cost_usd TEXT,
        price_version TEXT, rate_input TEXT, rate_cached_input TEXT, rate_output TEXT,
        usage_missing INTEGER NOT NULL DEFAULT 0
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS usage_owner_date ON api_usage(owner_id, created_at)')
    return conn


def persist_calls(db_path, owner_id, request_key, calls):
    """Each actual API call is persisted even if a concurrent request shares the cache key."""
    if not calls:
        return 0
    now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
    with closing(_connect(db_path)) as conn:
        with conn:
            conn.executemany('''INSERT INTO api_usage (
            id,created_at,owner_id,request_key,call_index,model,
            input_tokens,cached_input_tokens,output_tokens,reasoning_tokens,
            total_tokens,cost_usd,price_version,rate_input,rate_cached_input,
            rate_output,usage_missing) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', [
            (uuid.uuid4().hex, now, str(owner_id), request_key, idx,
             record.get('model', ''), record.get('input_tokens'),
             record.get('cached_input_tokens'), record.get('output_tokens'),
             record.get('reasoning_tokens'), record.get('total_tokens'),
             record.get('cost_usd'), record.get('price_version'),
             record.get('rate_input'), record.get('rate_cached_input'),
             record.get('rate_output'), int(bool(record.get('usage_missing'))))
            for idx, record in enumerate(calls, 1)
        ])
    return len(calls)


def usage_totals(db_path, owner_id):
    """Totals in UTC. Unknown cost records are counted, not treated as $0."""
    if not Path(db_path).exists():
        return {'today': _empty_totals(), 'month': _empty_totals(), 'all': _empty_totals()}
    now = datetime.now(timezone.utc)
    today = now.strftime('%Y-%m-%d')
    month = now.strftime('%Y-%m')
    with closing(_connect(db_path)) as conn:
        rows = conn.execute('''SELECT created_at, input_tokens, cached_input_tokens,
            output_tokens, cost_usd, usage_missing FROM api_usage WHERE owner_id=?''',
            (str(owner_id),)).fetchall()
    periods = {'today': _empty_totals(), 'month': _empty_totals(), 'all': _empty_totals()}
    for dt, it, ct, ot, cost, missing in rows:
        for period in ('all', 'today', 'month'):
            if period == 'today' and not dt.startswith(today):
                continue
            if period == 'month' and not dt.startswith(month):
                continue
            item = periods[period]
            item['calls'] += 1
            item['input_tokens'] += it or 0
            item['cached_input_tokens'] += ct or 0
            item['output_tokens'] += ot or 0
            if missing or cost is None:
                item['unknown_cost_calls'] += 1
            else:
                item['cost_usd'] = str(Decimal(item['cost_usd']) + Decimal(cost))
    return periods


def _empty_totals():
    return {'calls': 0, 'input_tokens': 0, 'cached_input_tokens': 0,
            'output_tokens': 0, 'cost_usd': '0', 'unknown_cost_calls': 0}
