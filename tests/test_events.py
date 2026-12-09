"""Synthetic fixtures; live-provider evidence is recorded separately."""
from datetime import date
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.events import EventService,get_event_service

DAY=date(2026,12,10)


def row(**changes):
    return dict(id='fixture-1',title='Synthetic concert',category='concerts',state='active',country='US',
        description='Fixture only',start='2026-12-11T01:00:00Z',end='2026-12-11T03:00:00Z',
        timezone='America/New_York',entities=[{'type':'venue','name':'Synthetic venue'}],
        geo={'geometry':{'type':'Point','coordinates':[-74,40.7]}},**changes)


@pytest.fixture
def client_factory(monkeypatch):
    monkeypatch.setenv('PREDICTHQ_API_TOKEN','synthetic-secret-phq')
    def factory(handler,ttl=300):
        svc=EventService(lambda:httpx.Client(transport=httpx.MockTransport(handler)),ttl=ttl)
        app.dependency_overrides[get_event_service]=lambda:svc
        return TestClient(app),svc
    yield factory
    app.dependency_overrides.clear()


def test_real_contract_local_day_cache_and_missing_prices(client_factory):
    calls=[]
    def handler(request):
        calls.append(request)
        assert request.url.params['start.gte']=='2026-12-10'
        assert request.url.params['start.lt']=='2026-12-11'
        assert request.url.params['start.tz']=='America/New_York'
        assert request.headers['Authorization']=='Bearer synthetic-secret-phq'
        return httpx.Response(200,json={'count':1,'next':None,'results':[row()]})
    c,_=client_factory(handler)
    r=c.get('/events',params={'date':DAY.isoformat()})
    assert r.status_code==200
    d=r.json();assert d['returned_count']==1 and not d['cached']
    e=d['events'][0]
    assert e['start_local']=='2026-12-10T20:00:00-05:00'
    assert e['price'] is None and e['price_status']=='unavailable'
    assert e['source_url'] is None
    assert 'synthetic-secret-phq' not in r.text
    assert c.get('/events',params={'date':DAY.isoformat()}).json()['cached']
    assert len(calls)==1


def test_unusable_duplicates_and_out_of_day_are_skipped(client_factory):
    a=row();b=row();b.update(id='outside',start='2026-12-10T01:00:00Z')
    c,_=client_factory(lambda r:httpx.Response(200,json={'results':[a,a,b,{'title':'bad'}]}))
    d=c.get('/events',params={'date':DAY.isoformat()}).json()
    assert d['returned_count']==1 and d['skipped_count']==3


def test_midnight_missing_end_and_unsafe_url_are_marked(client_factory):
    a=row();a.update(start='2026-12-10T05:00:00Z',end=None,url='javascript:alert(1)')
    c,_=client_factory(lambda r:httpx.Response(200,json={'results':[a]}))
    e=c.get('/events',params={'date':DAY.isoformat()}).json()['events'][0]
    assert e['time_confidence']=='time_may_be_unknown'
    assert e['end_local'] is None and e['source_url'] is None


@pytest.mark.parametrize('params',[{}, {'date':'not-a-date'},{'date':'2026-12-10','category':'fake'},
    {'date':'2026-12-10','limit':51},{'date':'2026-12-10','radius_km':0},
    {'date':'2026-12-10','page':20}])
def test_bad_inputs_do_not_call_upstream(client_factory,params):
    def handler(r):raise AssertionError('Should not call upstream')
    c,_=client_factory(handler)
    assert c.get('/events',params=params).status_code==422


@pytest.mark.parametrize('upstream,expected',[(403,503),(429,429),(500,502)])
def test_errors_hide_upstream_secrets(client_factory,upstream,expected):
    c,_=client_factory(lambda r:httpx.Response(upstream,json={'error':'synthetic-secret-phq'}))
    r=c.get('/events',params={'date':DAY.isoformat()})
    assert r.status_code==expected and 'synthetic-secret-phq' not in r.text


def test_no_results_explicitly_mentions_coverage(client_factory):
    c,_=client_factory(lambda r:httpx.Response(200,json={'count':0,'next':None,'results':[]}))
    d=c.get('/events',params={'date':DAY.isoformat()}).json()
    assert d['returned_count']==0
    assert any('subscription coverage' in x for x in d['notes'])


def test_cache_changes_with_token_and_pagination(client_factory,monkeypatch):
    calls=[]
    def handler(r):
        calls.append(r)
        return httpx.Response(200,json={'count':100,'next':'untrusted-do-not-follow','results':[row()]} )
    c,_=client_factory(handler)
    c.get('/events',params={'date':DAY.isoformat(),'limit':1,'page':1})
    assert calls[0].url.params['offset']=='1'
    monkeypatch.setenv('PREDICTHQ_API_TOKEN','another-synthetic-key')
    assert not c.get('/events',params={'date':DAY.isoformat(),'limit':1,'page':1}).json()['cached']
    assert len(calls)==2


def test_missing_key_returns_503(client_factory,monkeypatch):
    def handler(r):raise AssertionError('Should not call upstream')
    c,_=client_factory(handler)
    monkeypatch.delenv('PREDICTHQ_API_TOKEN')
    assert c.get('/events',params={'date':DAY.isoformat()}).status_code==503


def test_timeout_returns_504(client_factory):
    def handler(r):raise httpx.ReadTimeout('synthetic-secret-phq',request=r)
    c,_=client_factory(handler)
    r=c.get('/events',params={'date':DAY.isoformat()})
    assert r.status_code==504 and 'synthetic-secret-phq' not in r.text


def test_planning_window_is_sent_upstream_and_separately_cached(client_factory):
    calls=[]
    def handler(r):
        calls.append(r)
        return httpx.Response(200,json={'results':[],'next':None,'count':0})
    _,svc=client_factory(handler)
    svc.search(DAY,['concerts'],None,30,50,0,available_start='18:00',available_end='23:00')
    assert calls[-1].url.params['start.gte']=='2026-12-10T18:00:00'
    assert calls[-1].url.params['start.lt']=='2026-12-10T23:00:00'
    assert svc.search(DAY,['concerts'],None,30,50,0,available_start='18:00',available_end='23:00')['cached']
    svc.search(DAY,['concerts'],None,30,50,0)
    assert len(calls)==2
