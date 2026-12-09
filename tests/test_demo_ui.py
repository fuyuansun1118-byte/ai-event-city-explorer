"""UI flow tests use synthetic data and a scripted HTTP boundary; no external calls."""
from copy import deepcopy
from datetime import date, datetime, timezone
import pytest
from streamlit.testing.v1 import AppTest
from ui.demo_flow import checked_preferences, checked_explanation, preference_updates, synchronize, DemoError
from app.planner import PlanRequest, build_plan

C={'city':'New York','date':'2026-12-10','timezone':'America/New_York','available_start':'09:00','available_end':'23:00','ticket_budget_usd':100.0,'strict_budget':False}
P={'constraints':C,'preferences':{'preferred_categories':['concerts'],'keywords':['jazz'],'pace':'relaxed','preferred_time_period':'evening'},'max_events':2,'defaults_applied':[],'clarification_questions':[],'requires_confirmation':True,'llm':{'source':'fixture','model':'fixture','usage':{'total_tokens':0}}}

def test_contract_and_invalidation():
    assert checked_preferences(deepcopy(P),C)
    assert not set(preference_updates(P)) & {'plan_day','available_start','available_end','plan_budget','plan_strict'}
    bad=deepcopy(P);bad['constraints']['ticket_budget_usd']=0
    with pytest.raises(DemoError): checked_preferences(bad,C)
    state={};synchronize(state,'a','b');state.update(pending_preferences=P,confirmed_preferences=P,plan_results={},explanation_results={})
    synchronize(state,'a','c');assert 'plan_results' not in state and 'confirmed_preferences' in state
    synchronize(state,'new','c');assert 'confirmed_preferences' not in state and 'pending_preferences' not in state

def test_ui_confirmation_plan_explanation_and_edit(monkeypatch):
    calls=[]
    def api(base,path,payload,**kw):
        calls.append(path)
        if path=='/llm/preferences':
            result=deepcopy(P);result['constraints']=payload['constraints'];return result
        if path=='/plan':
            day=payload['constraints']['date']
            row={'id':'a','title':'Synthetic jazz','description':'jazz','category':'concerts','start_local':day+'T18:00:00-05:00','end_local':day+'T19:00:00-05:00','time_confidence':'as_reported_by_provider','price':None,'price_status':'unavailable','venue':'Fixture','source_url':None}
            return build_plan(PlanRequest.model_validate(payload),[row],{'provider':'synthetic_test_fixture','retrieved_count':1},now=datetime(2026,1,1,tzinfo=timezone.utc))
        ctx=payload
        return {'data_mode':ctx['data_mode'],'summary':'Synthetic explanation','event_explanations':[{'event_id':i,'reason':'Matches jazz preference'} for i in ctx['validated_itinerary']['event_ids']],'tradeoffs':[],'warnings':['Price unknown'],'llm':P['llm']}
    monkeypatch.setattr('ui.demo_flow.backend_call',api)
    at=AppTest.from_file('ui/streamlit_app.py').run()
    assert not at.exception and not calls
    at.date_input(key='plan_day').set_value(date(2026,12,10)).run()
    at.text_area(key='demo_user_text').set_value('jazz').run()
    at.button(key='demo_parse').click().run()
    assert calls==['/llm/preferences'] and at.selectbox(key='plan_pace').value=='balanced'
    assert at.button(key='demo_plan').disabled
    at.button(key='demo_confirm').click().run()
    assert not at.exception and at.selectbox(key='plan_pace').value=='relaxed'
    assert calls==['/llm/preferences']
    at.button(key='demo_plan').click().run()
    assert not at.exception and calls[-1]=='/plan'
    at.button(key='demo_explain').click().run()
    assert not at.exception and calls[-1]=='/llm/explanations'
    assert any('TEST MODEL REPLY' in x.value for x in at.warning)
    at.number_input(key='plan_buffer').set_value(45).run()
    assert 'plan_results' not in at.session_state and 'explanation_results' not in at.session_state
    assert calls==['/llm/preferences','/plan','/llm/explanations']

def test_clarification_blocks_confirmation(monkeypatch):
    result=deepcopy(P);result['clarification_questions']=[{'question':'Which category?'}]
    def api(base,path,payload,**kw):
        result['constraints']=payload['constraints'];return result
    monkeypatch.setattr('ui.demo_flow.backend_call',api)
    at=AppTest.from_file('ui/streamlit_app.py').run()
    at.text_area(key='demo_user_text').set_value('something').run()
    at.button(key='demo_parse').click().run()
    assert at.button(key='demo_confirm').disabled and at.button(key='demo_plan').disabled
    at.button(key='demo_discard').click().run()
    assert not at.button(key='demo_plan').disabled

def test_explanation_ids_rejected():
    data={'event_explanations':[{'event_id':'wrong','reason':'text'}]}
    with pytest.raises(DemoError):checked_explanation(data,{'validated_itinerary':{'event_ids':['a']}})


def test_real_routes_fixture_contract(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.llm import FixtureClient, get_llm_client
    monkeypatch.setenv('LLM_USAGE_LOG','/private/tmp/city-demo-test-usage.jsonl')
    app.dependency_overrides[get_llm_client]=lambda:FixtureClient()
    try:
        api=TestClient(app)
        result=api.post('/llm/preferences',json={'user_text':'jazz','constraints':C})
        assert result.status_code==200
        assert checked_preferences(result.json(),C)['llm']['source']=='fixture'
        ctx=__import__('json').load(open('contracts/llm_explanation_request.example.json'))
        result=api.post('/llm/explanations',json=ctx)
        assert result.status_code==200
        assert checked_explanation(result.json(),ctx)['llm']['source']=='fixture'
    finally:app.dependency_overrides.clear()
