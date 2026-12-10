"""Settings for a public deployment: CORS, per-client rate limits, a daily cap on model calls, optional access token.

Everything here is off unless an environment variable turns it on, so local runs, tests and experiments behave
exactly as before. Provider keys (PREDICTHQ_API_TOKEN, OPENAI_API_KEY) stay on the server and are never returned.

    CORS_ALLOW_ORIGINS        comma-separated exact origins, e.g. https://my-app.lovable.app
    CORS_ALLOW_ORIGIN_REGEX   optional regex for preview origins, e.g. https://.*\\.lovable\\.app
    RATE_LIMIT_ENABLED        1 to enable the limits below (per client IP, sliding 60-second window)
    RATE_LIMIT_LLM_PER_MIN    default 6   (POST /llm/preferences, /llm/explanations)
    RATE_LIMIT_PLAN_PER_MIN   default 12  (POST /plan)
    RATE_LIMIT_EVENTS_PER_MIN default 20  (GET /events)
    LLM_DAILY_REQUEST_LIMIT   default 300 LLM requests per UTC day for the whole server (0 = no cap)
    API_ACCESS_TOKEN          optional; if set, every request except the public paths needs header X-API-Key
"""
import hmac
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

PUBLIC_PATHS = {'/health', '/deploy/status', '/docs', '/redoc', '/openapi.json'}
GROUPS = {'llm': ('RATE_LIMIT_LLM_PER_MIN', 6), 'plan': ('RATE_LIMIT_PLAN_PER_MIN', 12),
          'events': ('RATE_LIMIT_EVENTS_PER_MIN', 20)}


def _int(name, default):
    try:
        return int(os.getenv(name, '').strip() or default)
    except ValueError:
        return default


def _on(name):
    return os.getenv(name, '').strip().lower() in ('1', 'true', 'yes', 'on')


def group_of(path: str, method: str):
    if method == 'POST' and path in ('/llm/preferences', '/llm/explanations'):
        return 'llm'
    if method == 'POST' and path == '/plan':
        return 'plan'
    if method == 'GET' and path.startswith('/events'):
        return 'events'
    return None


def _error(status, code, message, retryable, headers=None):
    return JSONResponse({'error': {'code': code, 'message': message, 'retryable': retryable}},
                        status_code=status, headers=headers)


class Limiter:
    """In-memory limits for a single server process (they reset when the process restarts)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hits = defaultdict(deque)
        self.day, self.llm_today = None, 0

    def check(self, key, limit, window=60.0, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] >= window:
                q.popleft()
            if len(q) >= limit:
                return max(1, int(window - (now - q[0])) + 1)
            q.append(now)
            return None

    def take_llm_call(self, cap):
        today = datetime.now(timezone.utc).date()
        with self.lock:
            if today != self.day:
                self.day, self.llm_today = today, 0
            if cap and self.llm_today >= cap:
                return False
            self.llm_today += 1
            return True


def settings():
    origins = [o.strip().rstrip('/') for o in os.getenv('CORS_ALLOW_ORIGINS', '').split(',') if o.strip()]
    return {'cors_allow_origins': origins,
            'cors_allow_origin_regex': os.getenv('CORS_ALLOW_ORIGIN_REGEX', '').strip() or None,
            'rate_limit_enabled': _on('RATE_LIMIT_ENABLED'),
            'rate_limits_per_minute': {g: _int(env, d) for g, (env, d) in GROUPS.items()},
            'llm_daily_request_limit': _int('LLM_DAILY_REQUEST_LIMIT', 300),
            'access_token_required': bool(os.getenv('API_ACCESS_TOKEN', '').strip())}


def install_deployment(app: FastAPI, event_source=lambda: None):
    cfg, limiter = settings(), Limiter()
    token = os.getenv('API_ACCESS_TOKEN', '').strip()

    @app.middleware('http')
    async def guard(request: Request, call_next):
        if request.method == 'OPTIONS':
            return await call_next(request)
        path = request.url.path
        if token and path not in PUBLIC_PATHS and not hmac.compare_digest(
                request.headers.get('x-api-key', '').encode(), token.encode()):
            return _error(401, 'UNAUTHORIZED', 'Missing or wrong X-API-Key header.', False)
        group = group_of(path, request.method)
        if cfg['rate_limit_enabled'] and group:
            client = request.client.host if request.client else 'unknown'
            wait = limiter.check((group, client), cfg['rate_limits_per_minute'][group])
            if wait:
                return _error(429, 'RATE_LIMITED', f'Too many {group} requests; try again in {wait} s.', True,
                              {'Retry-After': str(wait)})
            if group == 'llm' and not limiter.take_llm_call(cfg['llm_daily_request_limit']):
                return _error(429, 'DAILY_LLM_LIMIT', 'Daily limit for model requests reached; try again tomorrow.',
                              False)
        return await call_next(request)

    # Added last, so it is the outermost layer: 401/429 responses carry CORS headers too.
    if cfg['cors_allow_origins'] or cfg['cors_allow_origin_regex']:
        app.add_middleware(CORSMiddleware, allow_origins=cfg['cors_allow_origins'],
                           allow_origin_regex=cfg['cors_allow_origin_regex'], allow_credentials=False,
                           allow_methods=['GET', 'POST', 'OPTIONS'], allow_headers=['Content-Type', 'X-API-Key'],
                           max_age=600)

    @app.get('/deploy/status')
    def deploy_status():
        """Public deployment facts: deployed commit, data source and protection settings (never keys)."""
        return {'commit': (os.getenv('RENDER_GIT_COMMIT') or os.getenv('GIT_COMMIT') or '').strip() or None,
                'event_source': event_source(),
                'llm_mode': 'fixture' if os.getenv('LLM_MODE', '').strip().lower() == 'fixture' else 'openai',
                **cfg, 'llm_requests_today': limiter.llm_today if limiter.day == datetime.now(timezone.utc).date()
                else 0}

    return limiter
