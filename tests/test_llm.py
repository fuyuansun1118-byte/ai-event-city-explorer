"""LLM module tests. Every model reply here is a scripted fixture, not real model output.

The explanation tests feed the real `llm_context` produced by app.planner.build_plan on
synthetic events, so the handoff between the rule planner and the LLM module is tested end to end.
"""
import json
from copy import deepcopy
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.llm import (FixtureClient, LLMResult, OpenAIClient, _OutputWithUsage, fabrication_problems,
                     get_llm_client)
from app.main import app
from app.planner import Constraints, PlanRequest, build_plan

NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
DAY = '2026-12-10'
CONSTRAINTS = {'date': DAY, 'available_start': '17:00', 'available_end': '23:00', 'ticket_budget_usd': 80}


def event(eid, start, end, **kw):
    return {'id': eid, 'source_event_id': eid, 'title': 'Synthetic ' + eid, 'description': 'Synthetic jazz fixture',
            'category': 'concerts', 'start_local': f'{DAY}T{start}:00-05:00',
            'end_local': f'{DAY}T{end}:00-05:00' if end else None, 'time_confidence': 'as_reported_by_provider',
            'price': None, 'price_status': 'unavailable', 'venue': 'Fixture venue', 'source_url': None,
            'source': 'Synthetic fixture'} | kw


ROWS = [event('a', '18:00', '19:30'), event('b', '20:00', None), event('c', '19:00', '21:00')]


def context(allow_estimates=True, **prefs):
    req = PlanRequest.model_validate({'constraints': CONSTRAINTS, 'allow_estimated_durations': allow_estimates,
                                      'transfer_buffer_minutes': 30,
                                      'preferences': {'preferred_categories': ['concerts'], 'keywords': ['jazz'],
                                                      'preferred_time_period': 'evening', 'pace': 'balanced'} | prefs})
    ctx = build_plan(req, deepcopy(ROWS), {'provider': 'synthetic_test_fixture'}, now=NOW)['llm_context']
    return ctx | {'data_mode': 'synthetic_fixture'}


class Scripted:
    """Returns the queued replies in order and records every call."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, **kw):
        self.calls.append(kw)
        reply = self.replies.pop(0)
        return LLMResult(text=reply if isinstance(reply, str) else json.dumps(reply), model='scripted-model',
                         usage={'input_tokens': 100, 'output_tokens': 20, 'total_tokens': 120}, source='openai')


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv('LLM_USAGE_LOG', str(tmp_path / 'usage.jsonl'))
    def make(client):
        app.dependency_overrides[get_llm_client] = lambda: client
        return TestClient(app)
    yield make
    app.dependency_overrides.clear()


def prefs_reply(**kw):
    return {'preferred_categories': ['concerts'], 'keywords': ['jazz'], 'preferred_time_period': 'evening',
            'pace': 'relaxed', 'max_events': None, 'clarification_questions': []} | kw


# ------------------------------------------------------------ rule 1: constraints untouched

def test_preferences_echo_constraints_and_reject_model_trying_to_set_budget(api, tmp_path):
    llm = Scripted(prefs_reply(ticket_budget_usd=500), prefs_reply())
    r = api(llm).post('/llm/preferences', json={'user_text': '晚上想听爵士，安排轻松一点', 'constraints': CONSTRAINTS})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d['constraints'] == Constraints(**CONSTRAINTS).model_dump(mode='json')
    assert d['preferences'] == {'preferred_categories': ['concerts'], 'keywords': ['jazz'],
                                'preferred_time_period': 'evening', 'pace': 'relaxed'}
    assert d['llm']['attempts'] == 2 and d['llm']['usage']['total_tokens'] == 240
    assert 'ticket_budget_usd' in llm.calls[1]['input_text'] and 'rejected by backend validation' in llm.calls[1]['input_text']
    log = [json.loads(l) for l in (tmp_path / 'usage.jsonl').read_text().splitlines()]
    assert [e['ok'] for e in log] == [False, True] and log[1]['total_tokens'] == 120
    assert '爵士' not in (tmp_path / 'usage.jsonl').read_text()  # no user text in the cost log


def test_preference_output_plugs_straight_into_plan_request(api):
    d = api(Scripted(prefs_reply(max_events=2))).post(
        '/llm/preferences', json={'user_text': 'two jazz shows', 'constraints': CONSTRAINTS}).json()
    PlanRequest.model_validate({'constraints': d['constraints'], 'preferences': d['preferences'],
                                'max_events': d['max_events']})


def test_schema_has_no_constraint_fields(api):
    llm = Scripted(prefs_reply())
    api(llm).post('/llm/preferences', json={'user_text': 'jazz', 'constraints': CONSTRAINTS})
    props = set(llm.calls[0]['schema']['properties'])
    assert not props & {'date', 'available_start', 'available_end', 'ticket_budget_usd', 'strict_budget'}
    assert '"ticket_budget_usd": 80.0' in llm.calls[0]['input_text']


def test_model_questions_pass_through_and_backend_flags_period_outside_hours(api):
    q = {'topic': 'budget', 'question': '按表单的 80 美元，还是文字里的 50 美元？', 'reason': '两处预算不同'}
    llm = Scripted(prefs_reply(preferred_time_period='morning', clarification_questions=[q]))
    d = api(llm).post('/llm/preferences', json={'user_text': '早上去，预算50', 'constraints': CONSTRAINTS}).json()
    assert d['requires_confirmation'] and d['constraints']['ticket_budget_usd'] == 80.0
    assert [(x['topic'], x['source']) for x in d['clarification_questions']] == [('budget', 'model'),
                                                                                ('available_time', 'backend_rule')]


def test_empty_categories_and_null_pace_use_planner_defaults_openly(api):
    d = api(Scripted(prefs_reply(preferred_categories=[], pace=None))).post(
        '/llm/preferences', json={'user_text': 'anything fun', 'constraints': CONSTRAINTS}).json()
    assert d['defaults_applied'] == ['preferred_categories', 'pace'] and d['preferences']['pace'] == 'balanced'


@pytest.mark.parametrize('bad', [prefs_reply(preferred_categories=['nightclubs']), prefs_reply(max_events=9), 'not json'])
def test_invalid_output_twice_is_502(api, bad):
    r = api(Scripted(bad, bad)).post('/llm/preferences', json={'user_text': 'x', 'constraints': CONSTRAINTS})
    assert r.status_code == 502 and r.json()['error']['code'] == 'LLM_INVALID_OUTPUT' and r.json()['error']['retryable']


def test_bad_constraints_rejected_before_any_model_call(api):
    llm = Scripted()
    bad = CONSTRAINTS | {'available_start': '23:00', 'available_end': '17:00'}
    assert api(llm).post('/llm/preferences', json={'user_text': 'x', 'constraints': bad}).status_code == 422
    assert llm.calls == []


# ------------------------------------------------------------ rules 2 & 3: only explain the validated plan

def good_explanation(ids=('a', 'b'), **kw):
    return {'summary': 'An evening of jazz at a comfortable pace.',
            'event_explanations': [{'event_id': i, 'reason': f'Jazz concert matching your evening preference ({i}).'}
                                   for i in ids],
            'tradeoffs': ['Only concerts were considered.']} | kw


def test_planner_context_is_explained_and_caveats_come_from_data(api):
    ctx = context()
    assert ctx['validated_itinerary']['event_ids'] == ['a', 'b']   # c conflicts; b end is estimated
    llm = Scripted(good_explanation())
    r = api(llm).post('/llm/explanations', json=ctx)
    assert r.status_code == 200, r.text
    d = r.json()
    assert [x['event_id'] for x in d['event_explanations']] == ['a', 'b'] and d['data_mode'] == 'synthetic_fixture'
    w = ' '.join(d['warnings'])
    assert 'ticket price is unknown' in w and '"Synthetic b": end time is an estimate' in w
    assert 'no original listing link' in w and 'Budget compliance is not confirmed' in w
    enum = llm.calls[0]['schema']['properties']['event_explanations']['items']['properties']['event_id']['enum']
    assert enum == ['a', 'b']
    sent = json.loads(llm.calls[0]['input_text'].split('\n', 1)[1])
    assert sent['selected_events_in_order'][1]['source_end_local'] is None  # null stays null for the model


def test_chinese_warnings(api):
    d = api(Scripted(good_explanation())).post('/llm/explanations', json=context() | {'output_language': 'zh'}).json()
    assert any('票价未知' in w for w in d['warnings'])


def mutate(fn):
    ctx = context(); fn(ctx); return ctx


@pytest.mark.parametrize('ctx,detail', [
    (lambda: mutate(lambda c: c['validated_itinerary'].update(items=[], event_ids=[])), 'itinerary is empty'),
    (lambda: mutate(lambda c: c['validated_itinerary'].update(time_constraints_passed=False)), 'did not pass'),
    (lambda: mutate(lambda c: c['validated_itinerary']['event_ids'].reverse()), 'same event_ids in the same order'),
    (lambda: mutate(lambda c: c['eligible_events'].append(event('c', '19:00', '21:00'))), 'exactly the source records'),
    (lambda: mutate(lambda c: c['validated_itinerary']['items'][0].update(planned_start=f'{DAY}T18:30:00-05:00')),
     'does not match its source'),
    (lambda: mutate(lambda c: c['validated_itinerary']['items'][1].update(end_time_estimated=False)), 'not marked estimated'),
    (lambda: mutate(lambda c: c['validated_itinerary'].update(effective_transfer_buffer_minutes=60)), 'transfer buffer'),
])
def test_inconsistent_plans_are_refused_without_model_call(api, ctx, detail):
    llm = Scripted()
    r = api(llm).post('/llm/explanations', json=ctx())
    assert r.status_code == 422 and detail in r.json()['error']['message'], r.text
    assert llm.calls == []


def test_ids_outside_itinerary_are_rejected_even_if_they_are_real_events(api):
    bad = good_explanation(ids=('a', 'c'))
    llm = Scripted(bad, bad)
    assert api(llm).post('/llm/explanations', json=context()).status_code == 502
    assert 'not in the validated itinerary: c' in llm.calls[1]['input_text']


def test_each_selected_event_must_be_explained_once(api):
    llm = Scripted(good_explanation(ids=('a',)), good_explanation())
    assert api(llm).post('/llm/explanations', json=context()).json()['llm']['attempts'] == 2


# ------------------------------------------------------------ rule 4: null means unknown

@pytest.mark.parametrize('text,problem', [
    ('Tickets at www.example.com', 'link'), ('Book via https://tickets.example/b', 'link'),
    ('Event b costs about $30.', 'price'), ('门票 30 美元', 'price'),
    ('b ends at 10:00 pm.', 'time'),          # 22:00 is only the planner's ESTIMATED end
    ('Starts at 18:00, within your 80 USD budget.', 'price'),   # the budget is not a ticket price
    ('Tickets cost $80.', 'price'),
    ('The event is free.', 'price is unknown'), ('Fits your budget nicely.', 'price is unknown'),
    ('这场演出免费。', 'price is unknown'), ('票价在预算内。', 'price is unknown'), ('A cheap night out.', 'price is unknown'),
    ('b 晚上10点结束', 'time'), ('b ends at 21:15', 'time'),
])
def test_invented_links_prices_and_times_are_detected(text, problem):
    problems = fabrication_problems(text, [ROWS[0], ROWS[1]], Constraints(**CONSTRAINTS))
    assert any(problem in p for p in problems), problems


@pytest.mark.parametrize('text', ['Starts at 6 pm.', 'Starts at 18:00.', 'b 晚上8点开始', 'a 晚上7点半结束',
                                  'The price is not listed.', 'The price is unknown, so it is not necessarily free.',
                                  '票价未知，不代表免费。', '无法确认是否在预算内。',
                                  "We can't confirm it fits your budget.", 'This leaves your evening free.',
                                  'You will have free time before the show.', 'Feel free to leave early.'])
def test_source_facts_are_allowed(text):
    assert fabrication_problems(text, [ROWS[0], ROWS[1]], Constraints(**CONSTRAINTS)) == []


def test_unverified_price_cannot_be_quoted_even_if_present():
    rows = [event('x', '18:00', '19:00', price=25.0, price_status='indicative')]
    assert fabrication_problems('About $25.', rows, Constraints(**CONSTRAINTS))
    rows[0]['price_status'] = 'verified'
    assert fabrication_problems('About $25.', rows, Constraints(**CONSTRAINTS)) == []


def test_invented_time_triggers_retry(api):
    llm = Scripted(good_explanation(summary='Wrap up around 10:00 pm.'), good_explanation())
    d = api(llm).post('/llm/explanations', json=context()).json()
    assert d['llm']['attempts'] == 2 and 'pm' not in d['summary']
    assert 'states a time' in llm.calls[1]['input_text']


# ------------------------------------------------------------ OpenAI client

def openai_client(handler):
    return OpenAIClient(lambda: httpx.Client(transport=httpx.MockTransport(handler)))


def test_openai_request_shape_and_usage(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-synthetic-secret'); monkeypatch.setenv('OPENAI_MODEL', 'gpt-4.1-mini')
    seen = {}
    def handler(req):
        seen['body'], seen['auth'] = json.loads(req.content), req.headers['Authorization']
        return httpx.Response(200, json={'status': 'completed', 'model': 'gpt-4.1-mini-2025-04-14',
            'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"ok": true}'}]}],
            'usage': {'input_tokens': 321, 'output_tokens': 45, 'total_tokens': 366}})
    r = openai_client(handler).complete(task='t', instructions='i', input_text='x', schema_name='s', schema={})
    fmt = seen['body']['text']['format']
    assert fmt['type'] == 'json_schema' and fmt['strict'] is True and seen['body']['store'] is False
    assert seen['auth'] == 'Bearer sk-synthetic-secret'
    assert r.usage == {'input_tokens': 321, 'output_tokens': 45, 'total_tokens': 366}
    assert r.model == 'gpt-4.1-mini-2025-04-14'


def test_openai_incomplete_keeps_usage_for_cost_log(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-x'); monkeypatch.setenv('OPENAI_MODEL', 'm')
    h = lambda r: httpx.Response(200, json={'status': 'incomplete', 'output': [], 'usage': {'total_tokens': 9}})
    with pytest.raises(_OutputWithUsage) as e:
        openai_client(h).complete(task='t', instructions='', input_text='', schema_name='s', schema={})
    assert e.value.result.usage['total_tokens'] == 9


@pytest.mark.parametrize('status,expected,code,retryable', [
    (401, 503, 'LLM_AUTH_FAILED', False), (429, 429, 'LLM_RATE_LIMITED', True),
    (404, 503, 'LLM_MODEL_UNAVAILABLE', False), (500, 502, 'LLM_UNAVAILABLE', True)])
def test_openai_errors_map_and_hide_key(api, monkeypatch, status, expected, code, retryable):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-synthetic-secret'); monkeypatch.setenv('OPENAI_MODEL', 'm')
    c = openai_client(lambda r: httpx.Response(status, json={'error': 'sk-synthetic-secret'}))
    r = api(c).post('/llm/preferences', json={'user_text': 'jazz', 'constraints': CONSTRAINTS})
    assert r.status_code == expected and 'sk-synthetic-secret' not in r.text
    assert r.json() == {'error': {'code': code, 'message': r.json()['error']['message'], 'retryable': retryable}}


def test_missing_key_is_503(api, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    r = api(OpenAIClient()).post('/llm/preferences', json={'user_text': 'jazz', 'constraints': CONSTRAINTS})
    assert r.status_code == 503 and r.json()['error']['code'] == 'LLM_NOT_CONFIGURED'
    assert 'OPENAI_API_KEY' in r.json()['error']['message'] and r.json()['error']['retryable'] is False


# ------------------------------------------------------------ fixture mode and static contracts

def test_fixture_mode_is_clearly_labelled(api, monkeypatch):
    monkeypatch.setenv('LLM_MODE', 'fixture')
    assert isinstance(get_llm_client(), FixtureClient)
    c = api(FixtureClient())
    d = c.post('/llm/preferences', json={'user_text': '晚上想听爵士，安排轻松一点', 'constraints': CONSTRAINTS}).json()
    assert d['llm']['source'] == 'fixture' and 'Not a real model call' in d['llm']['notice']
    assert d['preferences']['preferred_categories'] == ['concerts'] and d['preferences']['pace'] == 'relaxed'
    e = c.post('/llm/explanations', json=context()).json()
    assert e['llm']['source'] == 'fixture'


def test_team_static_contract_example_is_accepted(api):
    ctx = json.load(open('contracts/llm_explanation_request.example.json'))
    d = api(Scripted(good_explanation(ids=('fixture-001',)))).post('/llm/explanations', json=ctx)
    assert d.status_code == 200, d.text
    assert set(d.json()) >= set(json.load(open('contracts/llm_explanation_response.example.json')))


# ------------------------------------------------------------ team JSON contract (simplified format)

TEAM_EXPLAIN_REQUEST = {
    'data_mode': 'synthetic_fixture',
    'preferences': {'preferred_categories': ['concerts'], 'keywords': ['jazz'],
                    'preferred_time_period': 'evening', 'pace': 'relaxed'},
    'eligible_events': [{'id': 'fixture-001', 'title': 'Synthetic Jazz Concert', 'category': 'concerts',
                         'description': 'A jazz performance used for testing.',
                         'start_local': '2026-12-10T19:00:00-05:00', 'end_local': '2026-12-10T21:00:00-05:00',
                         'venue': 'Synthetic Venue', 'price': None, 'price_status': 'unavailable',
                         'time_confidence': 'as_reported_by_provider', 'source_url': None}],
    'validated_itinerary': {'event_ids': ['fixture-001'], 'time_constraints_passed': True, 'budget_verified': False},
    'output_language': 'en'}


def test_team_simplified_explanation_request_and_response_shape(api):
    llm = Scripted(good_explanation(ids=('fixture-001',)))
    r = api(llm).post('/llm/explanations', json=TEAM_EXPLAIN_REQUEST)
    assert r.status_code == 200, r.text
    d = r.json()
    assert {'summary', 'event_explanations', 'tradeoffs', 'warnings'} <= set(d)
    assert d['event_explanations'][0]['event_id'] == 'fixture-001'
    assert any('ticket price is unknown' in w for w in d['warnings'])
    assert any('Budget compliance is not confirmed' in w for w in d['warnings'])


def test_team_preferences_request_shape(api):
    body = {'user_text': '晚上想听爵士，安排轻松一点',
            'constraints': {'city': 'New York', 'date': '2026-12-10', 'timezone': 'America/New_York',
                            'available_start': '18:00', 'available_end': '23:00',
                            'ticket_budget_usd': 100, 'strict_budget': False}}
    d = api(Scripted(prefs_reply())).post('/llm/preferences', json=body).json()
    assert {'preferences', 'clarification_questions', 'requires_confirmation'} <= set(d)
    # Two independent fields: no open questions, but the parsed preferences still need user confirmation.
    assert d['clarification_questions'] == [] and d['requires_confirmation'] is True


def test_simplified_request_still_enforces_ids_and_non_empty(api):
    bad = deepcopy(TEAM_EXPLAIN_REQUEST); bad['validated_itinerary']['event_ids'] = []
    r = api(Scripted()).post('/llm/explanations', json=bad)
    assert r.status_code == 422 and r.json()['error'] == {'code': 'EMPTY_ITINERARY',
                                                         'message': r.json()['error']['message'], 'retryable': False}
    bad = deepcopy(TEAM_EXPLAIN_REQUEST); bad['validated_itinerary']['time_constraints_passed'] = False
    assert api(Scripted()).post('/llm/explanations', json=bad).json()['error']['code'] == 'INVALID_ITINERARY'


def test_validation_errors_use_team_format_only_on_llm_routes(api):
    r = api(Scripted()).post('/llm/preferences', json={'constraints': CONSTRAINTS})
    assert r.status_code == 422 and r.json()['error']['code'] == 'INVALID_REQUEST'
    assert r.json()['error']['retryable'] is False
    other = TestClient(app).post('/plan', json={})
    assert other.status_code == 422 and 'detail' in other.json()   # teammate routes unchanged


# ------------------------------------------------------------ review findings (teammate)

def test_budget_amount_and_free_claim_are_rejected_when_price_is_null(api):
    """Source price null, user budget $100: "Tickets cost $100. The event is free." must not pass."""
    ctx = json.load(open('contracts/llm_explanation_request.example.json'))
    assert ctx['constraints']['ticket_budget_usd'] == 100 and ctx['eligible_events'][0]['price'] is None
    bad = good_explanation(ids=('fixture-001',), summary='Tickets cost $100. The event is free.')
    llm = Scripted(bad, bad)
    r = api(llm).post('/llm/explanations', json=ctx)
    assert r.status_code == 502 and r.json()['error']['code'] == 'LLM_INVALID_OUTPUT'
    feedback = llm.calls[1]['input_text']
    assert 'not a verified source price' in feedback and 'ticket price is unknown' in feedback


def test_window_outside_constraints_is_rejected_full_format(api):
    """Event 19:00-21:00 but constraints say 22:00-23:00: the full-format plan must be refused."""
    ctx = json.load(open('contracts/llm_explanation_request.example.json'))
    ctx['constraints'].update(available_start='22:00', available_end='23:00')
    llm = Scripted()
    r = api(llm).post('/llm/explanations', json=ctx)
    assert r.status_code == 422 and 'outside the available hours' in r.json()['error']['message']
    assert llm.calls == []


def test_window_and_date_rechecked_in_simplified_format(api):
    body = deepcopy(TEAM_EXPLAIN_REQUEST)
    body['constraints'] = {'date': '2026-12-10', 'available_start': '22:00', 'available_end': '23:00'}
    r = api(Scripted()).post('/llm/explanations', json=body)
    assert r.status_code == 422 and 'outside the available hours' in r.json()['error']['message']
    body['constraints'] = {'date': '2026-12-11', 'available_start': '18:00', 'available_end': '23:00'}
    r = api(Scripted()).post('/llm/explanations', json=body)
    assert r.status_code == 422 and 'requested date' in r.json()['error']['message']
    body['constraints'] = {'date': '2026-12-10', 'available_start': '18:00', 'available_end': '23:00'}
    assert api(Scripted(good_explanation(ids=('fixture-001',)))).post('/llm/explanations', json=body).status_code == 200


def test_simplified_format_rejects_overlapping_events(api):
    body = deepcopy(TEAM_EXPLAIN_REQUEST)
    second = dict(body['eligible_events'][0], id='fixture-002', title='Overlapping',
                  start_local='2026-12-10T20:00:00-05:00', end_local='2026-12-10T22:00:00-05:00')
    body['eligible_events'].append(second)
    body['validated_itinerary']['event_ids'] = ['fixture-001', 'fixture-002']
    r = api(Scripted()).post('/llm/explanations', json=body)
    assert r.status_code == 422 and 'overlap' in r.json()['error']['message']


def test_window_check_does_not_break_valid_planner_output(api):
    assert api(Scripted(good_explanation())).post('/llm/explanations', json=context()).status_code == 200


# ------------------------------------------------------------ keywords must be English search terms
# Phrasings below are deliberately NOT taken from experiments/scenarios.json (held out from the evaluation).

def test_non_english_keyword_is_retried_and_corrected(api):
    llm = Scripted(prefs_reply(keywords=['摇滚']), prefs_reply(keywords=['rock']))
    d = api(llm).post('/llm/preferences', json={'user_text': '周六想看摇滚现场', 'constraints': CONSTRAINTS}).json()
    assert d['preferences']['keywords'] == ['rock'] and d['llm']['attempts'] == 2
    assert 'translate every keyword into English' in llm.calls[1]['input_text']


def test_non_english_keywords_twice_fail_cleanly(api):
    bad = prefs_reply(keywords=['冰球比赛'])
    r = api(Scripted(bad, bad)).post('/llm/preferences', json={'user_text': '想看冰球', 'constraints': CONSTRAINTS})
    assert r.status_code == 502 and r.json()['error']['code'] == 'LLM_INVALID_OUTPUT'


def test_generic_words_are_dropped_and_reported(api):
    llm = Scripted(prefs_reply(keywords=['Stand-up  Comedy', 'show', 'evening', 'stand-up comedy']))
    d = api(llm).post('/llm/preferences', json={'user_text': '晚上看场脱口秀', 'constraints': CONSTRAINTS}).json()
    assert d['preferences']['keywords'] == ['stand-up comedy']
    assert d['dropped_keywords'] == ['show', 'evening'] and d['llm']['attempts'] == 1


def test_prompt_requires_english_keywords(api):
    llm = Scripted(prefs_reply())
    api(llm).post('/llm/preferences', json={'user_text': 'hockey tonight', 'constraints': CONSTRAINTS})
    assert 'ALWAYS translate' in llm.calls[0]['instructions']


def test_english_keyword_matches_english_event_text_in_planner():
    from app.llm import clean_keywords
    kw, _ = clean_keywords(['Jazz'])
    assert kw == ['jazz'] and kw[0] in 'Live Jazz Trio at the club'.casefold()


def test_prompt_rules_for_count_period_and_pace(api):
    llm = Scripted(prefs_reply())
    api(llm).post('/llm/preferences', json={'user_text': 'one hockey game', 'constraints': CONSTRAINTS})
    ins = llm.calls[0]['instructions']
    assert '一场' in ins and 'only if the TEXT names that time of day' in ins and 'not a pace' in ins


# ------------------------------------------------------------ backend guards (v3)
# Sentences written for these tests only; none appear in experiments/ or the blind set.

COUNT_POS = ['周日只想去一场livehouse', '帮我安排两个博物馆夜场', '最多排三项', '只选一个就够了', '给我留唯一的空档看电影',
             '就去一次跳蚤市场', 'I only want one gig tonight', 'Plan two things for Saturday', 'up to 3 stops please',
             'at most two activities', 'a single show is enough', 'Just one, please.', 'cap the day at 2 events',
             'No more than four outings', 'one comedy show will do']
COUNT_NEG = ['想去听听现场乐队', '周末看看艺术展', '安排得轻松一点', '下午到晚上都有空', '我有两个小时左右',
             'Find me some live music', 'Anything outdoorsy in the afternoon', 'I want a relaxed day',
             'Something fun near Brooklyn', 'I have about 3 hours', 'show me what is on tonight', '十点前回去']


@pytest.mark.parametrize('text', COUNT_POS)
def test_count_expressions_are_recognised(text):
    from app.llm import states_event_count
    assert states_event_count(text)


@pytest.mark.parametrize('text', COUNT_NEG)
def test_no_count_expression(text):
    from app.llm import states_event_count
    assert not states_event_count(text)


def test_max_events_removed_when_text_states_no_count(api):
    d = api(Scripted(prefs_reply(max_events=1))).post(
        '/llm/preferences', json={'user_text': '周末看看艺术展', 'constraints': CONSTRAINTS}).json()
    assert d['max_events'] is None and 'max_events 1 removed' in d['backend_adjustments'][0]


def test_max_events_kept_when_text_states_count(api):
    d = api(Scripted(prefs_reply(max_events=2))).post(
        '/llm/preferences', json={'user_text': '帮我安排两个博物馆夜场', 'constraints': CONSTRAINTS}).json()
    assert d['max_events'] == 2 and d['backend_adjustments'] == []


def test_all_categories_become_default(api):
    from app.events import CATEGORIES
    d = api(Scripted(prefs_reply(preferred_categories=list(CATEGORIES)))).post(
        '/llm/preferences', json={'user_text': 'whatever is on is fine', 'constraints': CONSTRAINTS}).json()
    assert 'preferred_categories' in d['defaults_applied']
    assert any('all categories' in x for x in d['backend_adjustments'])


def test_partial_category_choice_is_kept(api):
    d = api(Scripted(prefs_reply(preferred_categories=['concerts', 'sports']))).post(
        '/llm/preferences', json={'user_text': 'music or a game', 'constraints': CONSTRAINTS}).json()
    assert d['preferences']['preferred_categories'] == ['concerts', 'sports'] and d['backend_adjustments'] == []


# ------------------------------------------------------------ explanation claims (real-web test, 2026-12-10)
# Scripted model replies go through the real /llm/explanations endpoint; the backend checks are pattern rules,
# so these tests document what they catch, not a full semantic guarantee.

def expl(summary, reasons, tradeoffs=()):
    return {'summary': summary, 'event_explanations': [{'event_id': i, 'reason': r} for i, r in reasons.items()],
            'tradeoffs': list(tradeoffs)}


OK_REASONS = {'a': 'A jazz concert that matches your "jazz" keyword.', 'b': 'Another jazz concert later in the evening.'}


@pytest.mark.parametrize('bad_summary', [
    'Two jazz concerts, keeping travel and timing manageable.',
    'Two concerts close to each other, so getting between them is easy.',
    'Only three events fit the balanced pace and timing constraints.',
    'This is the best possible plan for your evening.',
    'We searched all events in New York to build this plan.',
])
def test_unsupported_travel_and_scarcity_claims_are_rejected_and_retried(api, bad_summary):
    good = expl('Two jazz concerts within your available hours, separated by the configured fixed buffer; '
                'real travel time is not checked. Events were selected up to the configured limit.', OK_REASONS)
    llm = Scripted(expl(bad_summary, OK_REASONS), good)
    r = api(llm).post('/llm/explanations', json=context())
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 2, r.text
    assert 'Unsupported claims' in llm.calls[1]['input_text']
    assert r.json()['summary'] == good['summary']


def test_bad_claim_twice_returns_error_not_text(api):
    bad = expl('Only two events fit tonight, keeping travel manageable.', OK_REASONS)
    r = api(Scripted(bad, bad)).post('/llm/explanations', json=context())
    assert r.status_code == 502 and 'Only two events' not in r.text


@pytest.mark.parametrize('ok_text', [
    'The plan fits your available hours and keeps the fixed 30-minute buffer; actual travel time is not verified.',
    'Events were selected up to the configured limit of 3; this does not mean only three events fit.',
    'A relaxed evening of jazz.',
])
def test_allowed_wording_passes_first_time(api, ok_text):
    r = api(Scripted(expl(ok_text, OK_REASONS))).post('/llm/explanations', json=context())
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 1, r.text


def test_unmatched_event_must_be_called_an_alternative(api):
    ctx = context(keywords=['basketball'])          # fixtures say "jazz", so both events match no keyword
    model_input = None
    bad = expl('Two concerts.', {'a': 'A concert that perfectly matches your basketball interest.',
                                 'b': 'Another great concert for you.'})
    good = expl('Two concerts.', {'a': 'An alternative within your selected concerts category; it does not match '
                                       'your "basketball" keyword.',
                                  'b': 'Also an alternative in the concerts category without a keyword match.'})
    llm = Scripted(bad, good)
    r = api(llm).post('/llm/explanations', json=ctx)
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 2, r.text
    feedback = llm.calls[1]['input_text']
    assert 'claims a match although it matched none of the keywords' in feedback
    assert 'must say it is an alternative' in feedback          # event b
    model_input = llm.calls[0]['input_text']
    assert model_input.count('"keyword_match": "unmatched"') == 2


def test_no_keywords_means_no_alternative_wording_required(api):
    ctx = context(keywords=[])
    llm = Scripted(expl('Two concerts.', {'a': 'A concert in your preferred category.', 'b': 'A later concert.'}))
    r = api(llm).post('/llm/explanations', json=ctx)
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 1
    assert llm.calls[0]['input_text'].count('"keyword_match": "not_requested"') == 2


def test_keyword_status_is_recomputed_not_taken_from_the_client(api):
    ctx = context(keywords=['basketball'])
    for item in ctx['validated_itinerary']['items']:      # a client claims matches that do not exist
        item['matched_keywords'] = ['basketball']; item['keyword_match_status'] = 'matched'
    good = expl('Two concerts.', {'a': 'An alternative in the concerts category; it does not match your keywords.',
                                  'b': 'Also an alternative without a keyword match.'})
    llm = Scripted(good)
    assert api(llm).post('/llm/explanations', json=ctx).status_code == 200
    assert '"keyword_match": "matched"' not in llm.calls[0]['input_text']


def test_all_events_match_claim_is_rejected_when_one_is_unmatched():
    from app.llm import claim_problems
    probs = claim_problems('All three events match your interests.', {'a': 'Jazz.', 'b': 'An alternative event.'},
                           [], {'a': 'matched', 'b': 'unmatched'}, ['jazz'])
    assert any('says all events match' in p for p in probs)
    assert claim_problems('Jazz all evening.', {'a': 'Jazz.'}, [], {'a': 'matched'}, ['jazz']) == []


# ------------------------------------------------------------ pace consistency (acceptance finding, 2026-12-11)
# context() uses pace "balanced". Pattern rules only: they catch explicit pace descriptions, not every wording.

@pytest.mark.parametrize('bad', [
    'Two jazz concerts at a relaxed pace.',                                        # the live acceptance sentence type
    'balancing your interest in jazz and a relaxed pace with varied musical styles.',
    'A busy schedule of jazz tonight.',
    'The pace is fairly relaxed.',
    'A fast-paced evening of jazz.',
    '晚上两场爵士，节奏轻松。',
])
def test_plan_described_with_another_pace_is_rejected_and_retried(api, bad):
    good = expl('Two jazz concerts at a balanced pace.', OK_REASONS)
    llm = Scripted(expl(bad, OK_REASONS), good)
    r = api(llm).post('/llm/explanations', json=context())
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 2, r.text
    assert 'describes the plan as a' in llm.calls[1]['input_text']
    assert r.json()['summary'] == good['summary']


@pytest.mark.parametrize('ok', [
    'Two jazz concerts at a balanced pace.',                                   # same pace
    'This is not a busy schedule.',                                            # negation
    "It isn't a relaxed pace, but it is balanced.",                            # negation
    'A more relaxed pace than a busy day would need fewer events.',            # comparison
    'Less packed than a busy itinerary.',                                      # comparison
    'Rather than a busy schedule, it keeps a balanced pace.',                  # contrast
    'Choose a relaxed pace if you want more downtime.',                        # suggestion, not this plan
    'Enjoy relaxing jazz in a calm venue.',                                    # ordinary adjectives
    'A slow-burning set and a busy bar scene.',                                # ordinary adjectives
    'The music is fast and the crowd is full of energy.',                      # ordinary adjectives
])
def test_negation_comparison_and_ordinary_adjectives_are_not_flagged(api, ok):
    r = api(Scripted(expl(ok, OK_REASONS))).post('/llm/explanations', json=context())
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 1, r.text


def test_matching_pace_word_is_allowed_for_relaxed_plans(api):
    ctx = context(pace='relaxed')
    reasons = {i: 'A jazz concert that matches your "jazz" keyword.' for i in ctx['validated_itinerary']['event_ids']}
    r = api(Scripted(expl('A relaxed pace, as you asked.', reasons))).post('/llm/explanations', json=ctx)
    assert r.status_code == 200 and r.json()['llm']['attempts'] == 1, r.text


def test_wrong_pace_after_retries_returns_existing_error_and_keeps_itinerary(api):
    ctx = context()
    before = deepcopy(ctx)
    bad = expl('Two jazz concerts at a relaxed pace.', OK_REASONS)
    llm = Scripted(bad, bad)
    r = api(llm).post('/llm/explanations', json=ctx)
    err = r.json()['error']
    assert r.status_code == 502 and err['code'] == 'LLM_INVALID_OUTPUT' and err['retryable'] is True
    assert 'itinerary itself is unaffected' in err['message'] and 'relaxed pace' not in r.text
    assert len(llm.calls) == 2 and ctx == before          # the request's itinerary is not altered


def test_pace_is_unchecked_without_a_known_pace():
    from app.llm import pace_problems
    assert pace_problems('A relaxed pace.', None) == []
