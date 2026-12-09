"""Scheduling invariants, API boundaries and handoff tested on explicit fixtures."""
from copy import deepcopy
from datetime import datetime,timezone,date
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.main import app
from app.planner import PlanRequest,build_plan
from app.events import get_event_service

NOW=datetime(2026,12,9,12,tzinfo=timezone.utc)
DAY='2026-12-10'


def request(**extra):
    return PlanRequest.model_validate({'constraints':{'date':DAY,'available_start':'09:00','available_end':'23:00'},**extra})


def event(eid,start='10:00',end='11:00',**changes):
    result={'id':eid,'source_event_id':eid,'title':'Synthetic '+eid,'description':'Synthetic fixture',
        'category':'concerts','start_local':DAY+'T'+start+':00-05:00',
        'end_local':DAY+'T'+end+':00-05:00' if end else None,'time_confidence':'as_reported_by_provider',
        'price':None,'price_status':'unavailable','venue':'Fixture venue','source_url':None,'source':'Synthetic fixture'}
    result.update(changes);return result


def build(req,rows):return build_plan(req,rows,{'provider':'synthetic_test_fixture'},now=NOW)


def test_conflicts_buffer_boundary_and_ids_in_llm_context():
    rows=[event('a'),event('b','11:15','12:00'),event('c','11:30','12:30')]
    result=build(request(),rows);plan=result['validated_itinerary']
    assert plan['event_ids']==['a','c']
    assert plan['items'][1]['gap_from_previous_minutes']==30
    assert plan['time_constraints_passed'] and not plan['budget_verified']
    assert plan['total_ticket_cost_usd'] is None
    assert {x['id'] for x in result['llm_context']['eligible_events']}==set(plan['event_ids'])
    assert result['unselected_events']==[{'event_id':'b','reason':'time_or_buffer_conflict'}]


def test_strict_budget_unknown_prices_returns_empty_honestly():
    req=request(constraints={'date':DAY,'ticket_budget_usd':100,'strict_budget':True})
    result=build(req,[event('a')]);plan=result['validated_itinerary']
    assert result['status']=='empty' and not plan['event_ids']
    assert not plan['budget_verified'] and not plan['time_constraints_passed']
    assert result['rejection_counts']['price_not_verified']==1


def test_verified_budget_is_cumulative_decimal_and_indicative_is_unknown():
    req=request(constraints={'date':DAY,'ticket_budget_usd':0.3,'strict_budget':True})
    rows=[event('a',price=0.1,price_status='verified'),event('b','12:00','13:00',price=0.2,price_status='verified'),
          event('c','14:00','15:00',price=0.1,price_status='verified'),event('d','16:00','17:00',price=0,price_status='indicative')]
    result=build(req,rows);plan=result['validated_itinerary']
    assert plan['event_ids']==['a','b'] and plan['total_ticket_cost_usd']==0.3 and plan['budget_verified']
    assert result['rejection_counts']['price_not_verified']==1
    assert any(x['reason']=='combined_ticket_budget' for x in result['unselected_events'])


def test_duration_estimates_are_opt_in_and_source_end_remains_null():
    rows=[event('a',end=None)]
    assert build(request(),rows)['rejection_counts']['missing_end_time']==1
    result=build(request(allow_estimated_durations=True,estimated_duration_minutes=90),rows)
    assert result['validated_itinerary']['items'][0]['planned_end']==DAY+'T11:30:00-05:00'
    assert result['validated_itinerary']['has_estimated_end_times']
    assert result['llm_context']['eligible_events'][0]['end_local'] is None


def test_unknown_start_outside_window_and_exclusion():
    rows=[event('unknown',time_confidence='time_may_be_unknown'),event('late','22:30','23:30'),event('skip')]
    result=build(request(excluded_event_ids=['skip']),rows)
    assert result['status']=='empty'
    assert result['rejection_counts']=={'uncertain_start_time':1,'outside_available_hours':1,'excluded_by_user':1}


def test_revision_changes_plan_without_mutating_original_rows():
    rows=[event('a'),event('b','10:00','11:30')];original=deepcopy(rows)
    first=build(request(),rows);second=build(request(excluded_event_ids=['a']),rows)
    assert first['validated_itinerary']['event_ids']==['a']
    assert second['validated_itinerary']['event_ids']==['b']
    assert rows==original


def test_keywords_are_soft_and_relaxed_pace_is_explicit():
    rows=[event('a'),event('jazz','12:00','13:00',title='Synthetic jazz concert'),event('c','15:00','16:00')]
    req=request(preferences={'keywords':[' JAZZ '],'preferred_categories':['concerts'],'pace':'relaxed'},max_events=6)
    result=build(req,rows);plan=result['validated_itinerary']
    assert plan['event_ids']==['a','jazz'] and plan['effective_max_events']==2
    assert plan['effective_transfer_buffer_minutes']==60
    assert plan['items'][1]['matched_keywords']==['jazz']


@pytest.mark.parametrize('constraints',[
    {'date':DAY,'available_start':'23:00','available_end':'09:00'},
    {'date':DAY,'available_start':'24:00'},
    {'date':DAY,'strict_budget':True},
    {'date':DAY,'ticket_budget_usd':float('nan')},
    {'date':'2026-03-08','available_start':'02:30'},
    {'date':'2026-11-01','available_start':'01:30'},
])
def test_invalid_constraints_are_rejected(constraints):
    with pytest.raises(ValidationError):request(constraints=constraints)


def test_dst_fallback_uses_elapsed_utc_for_transfer_gap():
    req=request(constraints={'date':'2026-11-01','available_start':'00:00','available_end':'04:00'})
    a=event('a',start_local='2026-11-01T01:00:00-04:00',end_local='2026-11-01T01:30:00-04:00')
    b=event('b',start_local='2026-11-01T01:00:00-05:00',end_local='2026-11-01T01:30:00-05:00')
    result=build_plan(req,[a,b],{},now=datetime(2026,10,31,tzinfo=timezone.utc))
    assert result['validated_itinerary']['event_ids']==['a','b']
    assert result['validated_itinerary']['items'][1]['gap_from_previous_minutes']==30


def test_current_day_already_started_is_excluded():
    req=request(constraints={'date':DAY})
    result=build_plan(req,[event('past'),event('future','20:00','21:00')],{},now=datetime(2026,12,10,18,tzinfo=timezone.utc))
    assert result['validated_itinerary']['event_ids']==['future']
    assert result['rejection_counts']['already_started']==1


def test_plan_route_has_bounded_windowed_pages_and_no_openai(monkeypatch):
    import app.planner as planner
    monkeypatch.setattr(planner,'utc_now',lambda:NOW)
    class FakeService:
        calls=[]
        def search(self,day,categories,keyword,radius,limit,page,**kwargs):
            self.calls.append((page,limit,kwargs))
            return {'events':[event('a' if page==0 else 'b','10:00' if page==0 else '12:00','11:00' if page==0 else '13:00')],
                'returned_count':1,'cached':False,'fetched_at':'fixture','upstream_total':999,'skipped_count':0,'has_more':True}
    fake=FakeService();app.dependency_overrides[get_event_service]=lambda:fake
    try:
        with TestClient(app) as client:
            result=client.post('/plan',json={'constraints':{'date':DAY},'max_pages':2})
        assert result.status_code==200;d=result.json()
        assert d['source']['search_truncated'] and d['source']['retrieved_count']==2
        assert len(fake.calls)==2 and fake.calls[0][1]==50
        assert fake.calls[0][2]=={'available_start':'09:00','available_end':'23:00'}
        assert d['llm_context']['validated_itinerary']==d['validated_itinerary']
    finally:app.dependency_overrides.clear()


def test_past_date_and_bad_input_do_not_call_provider(monkeypatch):
    import app.planner as planner
    monkeypatch.setattr(planner,'utc_now',lambda:NOW)
    class Fake:
        def search(self,*a,**k):raise AssertionError('No provider call allowed')
    app.dependency_overrides[get_event_service]=lambda:Fake()
    try:
        with TestClient(app) as c:
            assert c.post('/plan',json={'constraints':{'date':'2026-12-08'}}).status_code==422
            assert c.post('/plan',json={'constraints':{'date':DAY},'max_pages':6}).status_code==422
    finally:app.dependency_overrides.clear()
