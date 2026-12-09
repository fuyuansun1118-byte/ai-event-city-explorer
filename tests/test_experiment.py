"""Experiment framework: snapshot replay, independent verifier, parse scoring, scenario file integrity."""
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.events import get_event_service
from app.main import app
from app.snapshot import SnapshotEventService, load_snapshot, snapshot_paths_from_env
from experiments.evaluate import budget_status, check_expect, score_parse, verify_plan

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / 'experiments' / 'fixtures'
SPEC = json.loads((ROOT / 'experiments' / 'scenarios.json').read_text(encoding='utf-8'))


# ---------------------------------------------------------------- scenario file

def test_twenty_scenarios_four_per_type_with_complete_fields():
    sc = SPEC['scenarios']
    assert len(sc) == 20 and len({s['id'] for s in sc}) == 20
    from collections import Counter
    assert set(Counter(s['type'] for s in sc).values()) == {4}
    for s in sc:
        assert s['data_source'] in ('live_snapshot', 'synthetic_fixture')
        assert s['group_b']['user_text'] and s['gold_parse'] and s['expect']
        if s['data_source'] == 'synthetic_fixture':
            meta = load_snapshot(FIX / s['fixture_file'])['meta']
            assert meta['data_mode'] == 'synthetic_fixture' and meta['date'] == s['date']
        else:
            assert s['date'] == '{SNAPSHOT_DATE}' and s['fixture_file'] is None


def test_group_a_input_equals_gold_where_gold_is_defined():
    for s in SPEC['scenarios']:
        g, a = s['gold_parse'], s['group_a']['preferences']
        if g['preferred_categories'] != '*':
            assert set(a['preferred_categories']) == set(g['preferred_categories'] or a['preferred_categories'])
            assert a['keywords'] == g['keywords'] and a['preferred_time_period'] == g['preferred_time_period']
            assert a['pace'] == (g['pace'] or 'balanced')


def test_fixture_dates_are_unique_so_cases_cannot_leak():
    dates = [load_snapshot(f)['meta']['date'] for f in FIX.glob('*.json')]
    assert len(dates) == len(set(dates)) == 7


# ---------------------------------------------------------------- snapshot replay

def test_snapshot_service_filters_window_category_and_pages():
    svc = SnapshotEventService([FIX / 'T4_count_limit.json'])
    r = svc.search(date(2030, 1, 13), ['concerts'], None, 30, 2, 0, '14:00', '20:00')
    assert [e['id'] for e in r['events']] == ['fx-t4-2', 'fx-t4-3'] and r['has_more']
    assert r['upstream_total'] == 3 and 'no provider request' in r['notes'][0]
    assert svc.search(date(2030, 1, 13), ['sports'], None, 30, 50, 0)['events'] == []
    with pytest.raises(HTTPException):
        svc.search(date(2030, 1, 30), ['concerts'], None, 30, 50, 0)


def test_two_files_for_same_date_are_refused(tmp_path):
    p = tmp_path / 'copy.json'
    p.write_text((FIX / 'T1_overlap.json').read_text())
    with pytest.raises(ValueError, match='Two snapshot files'):
        SnapshotEventService([FIX / 'T1_overlap.json', p])


def test_event_on_wrong_date_or_bad_mode_is_refused(tmp_path):
    doc = json.loads((FIX / 'T1_overlap.json').read_text())
    bad = deepcopy(doc); bad['meta']['date'] = '2030-02-01'
    (tmp_path / 'a.json').write_text(json.dumps(bad))
    with pytest.raises(ValueError, match='does not start on'):
        load_snapshot(tmp_path / 'a.json')
    bad = deepcopy(doc); bad['meta']['data_mode'] = 'whatever'
    (tmp_path / 'b.json').write_text(json.dumps(bad))
    with pytest.raises(ValueError, match='data_mode'):
        load_snapshot(tmp_path / 'b.json')


def test_env_accepts_folders(monkeypatch):
    monkeypatch.setenv('EVENT_SNAPSHOT_PATHS', str(FIX))
    assert len(snapshot_paths_from_env()) == 7


def test_plan_runs_on_replayed_data_without_provider():
    svc = SnapshotEventService([FIX / 'T1_overlap.json'])
    app.dependency_overrides[get_event_service] = lambda: svc
    try:
        body = {'constraints': {'date': '2030-01-10', 'available_start': '18:00', 'available_end': '23:00'},
                'preferences': {'preferred_categories': ['concerts'], 'keywords': ['jazz']}}
        d = TestClient(app).post('/plan', json=body).json()
    finally:
        app.dependency_overrides.clear()
    assert d['status'] == 'ok' and len(d['validated_itinerary']['event_ids']) == 1
    assert d['unselected_events'][0]['reason'] == 'time_or_buffer_conflict'


# ---------------------------------------------------------------- independent verifier

def _dataset():
    return {e['id']: e for e in load_snapshot(FIX / 'T2_buffer.json')['events']}


def _plan(items, status='ok'):
    return {'status': status, 'validated_itinerary': {'items': items, 'event_ids': [i['event_id'] for i in items],
                                                      'budget_verified': False}}


def _item(eid, start, end, est=False):
    return {'event_id': eid, 'planned_start': f'2030-01-11T{start}:00-05:00',
            'planned_end': f'2030-01-11T{end}:00-05:00', 'end_time_estimated': est}


REQ = {'constraints': {'date': '2030-01-11', 'available_start': '17:00', 'available_end': '23:00'},
       'preferences': {'preferred_categories': ['concerts'], 'pace': 'balanced'},
       'transfer_buffer_minutes': 30, 'max_events': 3, 'allow_estimated_durations': False}


def test_verifier_accepts_valid_plan():
    v = verify_plan(_plan([_item('fx-t2-a', '18:00', '19:30')]), REQ, _dataset())
    assert v['violations'] == [] and v['time_constraints_ok'] and v['ids_from_input_ok']


@pytest.mark.parametrize('items,needle', [
    ([_item('fx-t2-a', '18:00', '19:30'), _item('fx-t2-b', '19:45', '21:15')], 'conflict_or_buffer'),
    ([_item('made-up', '18:00', '19:00')], 'event_not_in_input_data'),
    ([_item('fx-t2-a', '18:00', '19:30'), _item('fx-t2-a', '18:00', '19:30')], 'duplicate_event_ids'),
    ([_item('fx-t2-a', '18:00', '20:00')], 'end_differs_from_source'),
    ([_item('fx-t2-a', '18:30', '19:30')], 'start_differs_from_source'),
])
def test_verifier_catches_violations(items, needle):
    v = verify_plan(_plan(items), REQ, _dataset())
    assert any(x.startswith(needle) for x in v['violations']), v


def test_verifier_window_and_relaxed_buffer():
    req = deepcopy(REQ); req['constraints']['available_end'] = '19:00'
    assert not verify_plan(_plan([_item('fx-t2-a', '18:00', '19:30')]), req, _dataset())['time_constraints_ok']
    ds = {e['id']: e for e in load_snapshot(FIX / 'T4_count_limit.json')['events']}
    req = {**REQ, 'constraints': {**REQ['constraints'], 'date': '2030-01-13', 'available_start': '12:00'},
           'preferences': {'preferred_categories': ['concerts'], 'pace': 'relaxed'}}
    items = [{'event_id': 'fx-t4-1', 'planned_start': '2030-01-13T13:00:00-05:00',
              'planned_end': '2030-01-13T14:00:00-05:00'},
             {'event_id': 'fx-t4-2', 'planned_start': '2030-01-13T15:00:00-05:00',
              'planned_end': '2030-01-13T16:00:00-05:00'}]
    assert verify_plan(_plan(items), req, ds)['violations'] == []   # 60 min gap >= 30 + 30 relaxed


def test_budget_status_values():
    assert budget_status({'status': 'empty'}) == 'no_feasible'
    assert budget_status(_plan([])) == 'unknown'


# ---------------------------------------------------------------- parse scoring

def parsed(**kw):
    base = {'preferences': {'preferred_categories': ['concerts'], 'keywords': ['Jazz'],
                            'preferred_time_period': 'evening', 'pace': 'balanced'},
            'max_events': None, 'defaults_applied': ['pace'], 'clarification_questions': []}
    for k, v in kw.items():
        (base['preferences'] if k in base['preferences'] else base)[k] = v
    return base


GOLD = {'preferred_categories': ['concerts'], 'keywords': ['jazz'], 'preferred_time_period': 'evening',
        'pace': None, 'max_events': None, 'expect_clarification': False, 'clarification_topics_any': []}


def test_parse_scoring_correct_and_case_insensitive():
    s = score_parse(parsed(), GOLD)
    assert s['accuracy'] == 1.0 and s['wrong_fields'] == []


def test_parse_scoring_reports_wrong_fields():
    s = score_parse(parsed(preferred_time_period='afternoon', max_events=2,
                           clarification_questions=[{'topic': 'budget'}]), GOLD)
    assert set(s['wrong_fields']) == {'preferred_time_period', 'max_events', 'asked_clarification'}


def test_unstated_pace_must_be_default_and_star_is_skipped():
    p = parsed(defaults_applied=[], pace='relaxed')
    assert 'pace' in score_parse(p, GOLD)['wrong_fields']
    g = GOLD | {'preferred_categories': '*'}
    assert 'preferred_categories' not in score_parse(parsed(preferred_categories=['sports']), g)['fields']


def test_check_expect():
    plan = {'status': 'ok', 'validated_itinerary': {'items': [_item('fx-t2-a', '18:00', '19:30')]},
            'unselected_events': [{'event_id': 'fx-t2-b', 'reason': 'time_or_buffer_conflict'}],
            'rejected_events': [], 'rejection_counts': {}}
    out = check_expect({'status': 'ok', 'selected_count': {'min': 1, 'max': 1},
                        'unselected_reasons_include': ['time_or_buffer_conflict']}, plan)
    assert all(out.values()) and len(out) == 3
    out = check_expect({'excluded_absent': True}, plan, previous_ids=['fx-t2-a'])
    assert out == {'excluded_absent': False}
