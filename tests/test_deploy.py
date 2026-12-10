"""Deployment layer: CORS, rate limits, daily model-call cap, access token. Off by default."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.deploy import Limiter, install_deployment

ENV = ('CORS_ALLOW_ORIGINS', 'CORS_ALLOW_ORIGIN_REGEX', 'RATE_LIMIT_ENABLED', 'RATE_LIMIT_LLM_PER_MIN',
       'RATE_LIMIT_PLAN_PER_MIN', 'RATE_LIMIT_EVENTS_PER_MIN', 'LLM_DAILY_REQUEST_LIMIT', 'API_ACCESS_TOKEN')


def make(monkeypatch, **env):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    app = FastAPI()

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.post('/llm/preferences')
    def prefs():
        return {'ok': True}

    @app.post('/plan')
    def plan():
        return {'ok': True}

    @app.get('/events')
    def events():
        return {'ok': True}

    install_deployment(app, event_source=lambda: 'live_predicthq')
    return TestClient(app)


def test_everything_off_by_default(monkeypatch):
    c = make(monkeypatch)
    assert all(c.post('/llm/preferences').status_code == 200 for _ in range(30))
    r = c.get('/health', headers={'Origin': 'https://x.lovable.app'})
    assert 'access-control-allow-origin' not in r.headers
    s = c.get('/deploy/status').json()
    assert s['rate_limit_enabled'] is False and s['access_token_required'] is False and s['llm_mode'] == 'openai'


def test_cors_allows_only_listed_origins(monkeypatch):
    c = make(monkeypatch, CORS_ALLOW_ORIGINS='https://my-app.lovable.app, https://example.com/')
    pre = c.options('/llm/preferences', headers={'Origin': 'https://my-app.lovable.app',
                                                 'Access-Control-Request-Method': 'POST',
                                                 'Access-Control-Request-Headers': 'content-type'})
    assert pre.status_code == 200 and pre.headers['access-control-allow-origin'] == 'https://my-app.lovable.app'
    assert c.get('/health', headers={'Origin': 'https://example.com'}).headers['access-control-allow-origin'] \
        == 'https://example.com'
    assert 'access-control-allow-origin' not in c.get('/health', headers={'Origin': 'https://evil.test'}).headers


def test_cors_regex_for_preview_domains(monkeypatch):
    c = make(monkeypatch, CORS_ALLOW_ORIGIN_REGEX=r'https://[a-z0-9-]+\.lovable\.app')
    assert c.get('/health', headers={'Origin': 'https://id-preview-123.lovable.app'}).headers[
        'access-control-allow-origin'] == 'https://id-preview-123.lovable.app'
    assert 'access-control-allow-origin' not in c.get('/health', headers={'Origin': 'https://lovable.app.evil.test'}).headers


def test_rate_limit_per_group_with_retry_after_and_cors(monkeypatch):
    c = make(monkeypatch, RATE_LIMIT_ENABLED='1', RATE_LIMIT_LLM_PER_MIN='2', CORS_ALLOW_ORIGINS='https://a.test')
    h = {'Origin': 'https://a.test'}
    assert [c.post('/llm/preferences', headers=h).status_code for _ in range(3)] == [200, 200, 429]
    r = c.post('/llm/preferences', headers=h)
    assert r.json()['error']['code'] == 'RATE_LIMITED' and r.json()['error']['retryable'] is True
    assert int(r.headers['retry-after']) >= 1 and r.headers['access-control-allow-origin'] == 'https://a.test'
    assert c.post('/plan').status_code == 200 and c.get('/health').status_code == 200


def test_daily_llm_cap(monkeypatch):
    c = make(monkeypatch, RATE_LIMIT_ENABLED='1', RATE_LIMIT_LLM_PER_MIN='100', LLM_DAILY_REQUEST_LIMIT='2')
    codes = [c.post('/llm/preferences') for _ in range(3)]
    assert [r.status_code for r in codes] == [200, 200, 429] and codes[2].json()['error']['code'] == 'DAILY_LLM_LIMIT'
    assert c.get('/deploy/status').json()['llm_requests_today'] == 2


def test_access_token(monkeypatch):
    c = make(monkeypatch, API_ACCESS_TOKEN='s3cret')
    assert c.get('/health').status_code == 200 and c.get('/deploy/status').status_code == 200
    assert c.post('/plan').status_code == 401 and c.post('/plan', headers={'X-API-Key': 'wrong'}).status_code == 401
    assert c.post('/plan', headers={'X-API-Key': 's3cret'}).status_code == 200
    assert 's3cret' not in c.get('/deploy/status').text


def test_sliding_window():
    lim = Limiter()
    assert lim.check('k', 2, now=0) is None and lim.check('k', 2, now=1) is None
    assert lim.check('k', 2, now=2) == 59
    assert lim.check('k', 2, now=60.5) is None


def test_real_app_has_deploy_status():
    from app.main import app
    r = TestClient(app).get('/deploy/status').json()
    assert r['event_source'] in ('live_predicthq', 'snapshot_replay') and 'OPENAI' not in str(r)
