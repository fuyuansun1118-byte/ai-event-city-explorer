"""Offline fixtures test error handling and contracts, not real provider access."""
import json
import runpy
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.providers import probe_ticketmaster, probe_openai, ProviderError


@pytest.fixture(autouse=True)
def clean_keys(monkeypatch):
    for key in ['TICKETMASTER_API_KEY', 'OPENAI_API_KEY', 'OPENAI_MODEL', 'PREDICTHQ_API_TOKEN', 'EVENT_PROVIDER']:
        monkeypatch.delenv(key, raising=False)


def test_health_starts_without_keys_and_does_not_claim_live_access():
    with TestClient(app) as c:
        result = c.get('/health')
        assert result.status_code == 200
        assert result.json()['status'] == 'ok'
        assert result.json()['live_apis_verified'] is False
        assert c.get('/docs').status_code == 200


def test_config_does_not_expose_credentials(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'synthetic-secret-for-unit-test')
    with TestClient(app) as c:
        result = c.get('/config/status')
        assert result.json()['openai_configured'] is True
        assert 'synthetic-secret-for-unit-test' not in result.text


def test_missing_key_never_sends_a_request():
    def handler(request): raise AssertionError('Should not send')
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        for probe in [probe_ticketmaster, probe_openai]:
            with pytest.raises(ProviderError, match='not configured'): probe(c)


def test_ticketmaster_success_and_empty_are_different(monkeypatch):
    monkeypatch.setenv('TICKETMASTER_API_KEY', 'synthetic-ticketmaster-key')
    def handler(request):
        assert request.url.params['city'] == 'New York'
        assert request.url.params['size'] == '1'
        return httpx.Response(200, json={'_embedded':{'events':[{'id':'fixture-1','name':'Synthetic fixture event'}]}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert probe_ticketmaster(c)['event']['id'] == 'fixture-1'
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={}))) as c:
        result=probe_ticketmaster(c)
        assert result['authenticated'] and not result['event_found']


def test_provider_errors_never_echo_query_keys(monkeypatch):
    secret='synthetic-do-not-echo'
    monkeypatch.setenv('TICKETMASTER_API_KEY',secret)
    def handler(request): raise httpx.ConnectError(str(request.url),request=request)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ProviderError) as e:probe_ticketmaster(c)
        assert secret not in str(e.value)
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(401,json={'message':secret}))) as c:
        with pytest.raises(ProviderError) as e:probe_ticketmaster(c)
        assert secret not in str(e.value) and '401' in str(e.value)


def test_llm_uses_responses_and_requires_real_completed_text(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-openai-key')
    monkeypatch.setenv('OPENAI_MODEL','fixture-model')
    def handler(request):
        assert request.url.path == '/v1/responses'
        payload=json.loads(request.content)
        assert payload['store'] is False
        return httpx.Response(200,json={'status':'completed','model':'fixture-model','output':[
            {'type':'message','content':[{'type':'output_text','text':'Fixture reply'}]}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert probe_openai(c)['reply']=='Fixture reply'
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'status':'incomplete','output':[]}))) as c:
        with pytest.raises(ProviderError,match='unverified'):probe_openai(c)


def test_hidden_setup_writes_parseable_private_env(tmp_path,monkeypatch):
    import getpass
    from dotenv import dotenv_values
    source=Path(__file__).resolve().parents[1]/'scripts/configure_keys.py'
    sandbox=tmp_path/'scripts';sandbox.mkdir()
    target=sandbox/source.name;target.write_text(source.read_text())
    values=iter(['fixture-ticketmaster-123','sk-fixture-openai-123'])
    monkeypatch.setattr(getpass,'getpass',lambda prompt:next(values))
    monkeypatch.setattr('sys.argv', ['configure_keys.py','--provider','ticketmaster'])
    runpy.run_path(str(target))
    env=tmp_path/'.env';config=dotenv_values(env)
    assert config['TICKETMASTER_API_KEY']=='fixture-ticketmaster-123'
    assert config['OPENAI_API_KEY']=='sk-fixture-openai-123'
    assert env.stat().st_mode & 0o777 == 0o600


def test_predicthq_probe_validates_region_dates_and_keeps_token_out(monkeypatch):
    from datetime import datetime,timezone
    from app.providers import probe_predicthq
    secret='synthetic-phq-token'
    monkeypatch.setenv('PREDICTHQ_API_TOKEN',secret)
    def handler(request):
        assert request.url.host=='api.predicthq.com'
        assert request.headers['Authorization']=='Bearer '+secret
        assert secret not in str(request.url)
        assert request.url.params['within']=='30km@40.7128,-74.0060'
        assert request.url.params['start.tz']=='America/New_York'
        assert request.url.params['limit']=='3'
        return httpx.Response(200,json={'results':[{'id':'fixture-phq','title':'Synthetic concert fixture',
            'category':'concerts','start':datetime.now(timezone.utc).isoformat()}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        result=probe_predicthq(c)
    assert result['event_found'] is True
    assert secret not in json.dumps(result)


def test_predicthq_empty_or_historic_data_is_not_verified(monkeypatch):
    from app.providers import probe_predicthq
    monkeypatch.setenv('PREDICTHQ_API_TOKEN','synthetic-phq-token')
    for rows in [[],[{'id':'old','title':'Historic fixture','start':'2019-01-01T12:00:00Z'}]]:
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'results':rows}))) as c:
            result=probe_predicthq(c)
            assert result['authenticated'] and not result['event_found']
            assert 'coverage' in result['note']
