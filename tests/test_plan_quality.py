"""Regression cases from the real-web test (2026-12-10): category matching, explained gaps, same-show duplicates,
missing venue/link fields. Explicit fixtures only; no provider or model calls."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.events import get_event_service, normalize_event
from app.main import app
from app.planner import PlanRequest, build_plan, show_key

NOW = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
DAY = '2026-12-10'


def ev(eid, start='13:00', end='14:00', category='sports', title=None, **extra):
    row = {'id': eid, 'source_event_id': eid, 'title': title or 'Event ' + eid, 'description': '',
           'category': category, 'start_local': f'{DAY}T{start}:00-05:00',
           'end_local': f'{DAY}T{end}:00-05:00' if end else None, 'time_confidence': 'as_reported_by_provider',
           'price': None, 'price_status': 'unavailable', 'venue': None, 'address': None, 'latitude': None,
           'longitude': None, 'source_url': None}
    row.update(extra)
    return row


def plan(rows, cats=('sports',), keywords=(), max_events=3, pace='balanced', truncated=False, start='09:00', end='23:00'):
    req = PlanRequest.model_validate({'constraints': {'date': DAY, 'available_start': start, 'available_end': end},
                                      'preferences': {'preferred_categories': list(cats), 'keywords': list(keywords),
                                                      'pace': pace}, 'max_events': max_events})
    return build_plan(req, rows, {'search_truncated': truncated}, now=NOW)


def cats_of(result, rows):
    by = {r['id']: r['category'] for r in rows}
    return [by[i] for i in result['validated_itinerary']['event_ids']]


# ---- category filtering and explained gaps

def test_single_sports_category_never_returns_other_categories():
    rows = [ev('show', '10:00', '11:00', 'performing-arts'), ev('photo', '11:30', '12:30', 'expos'),
            ev('game', '15:00', '17:00', 'sports')]
    r = plan(rows)
    assert cats_of(r, rows) == ['sports']
    assert r['rejection_counts']['category_not_selected'] == 2
    assert r['preference_coverage']['categories']['sports']['status'] == 'selected'


def test_no_sports_retrieved_is_explained_not_substituted():
    rows = [ev('show', '10:00', '11:00', 'performing-arts')]
    r = plan(rows)
    assert r['status'] == 'empty' and r['validated_itinerary']['event_ids'] == []
    assert r['preference_coverage']['categories']['sports']['status'] == 'not_retrieved'
    text = ' '.join(r['warnings'])
    assert 'No match for the "sports" category among the 1 events the provider returned' in text
    assert 'New York' not in text.split('No match')[1].split('.')[0]  # no claim about the whole city


def test_page_limit_is_distinguished_from_no_match():
    r = plan([ev('x', category='performing-arts')], truncated=True)
    assert r['preference_coverage']['categories']['sports']['status'] == 'not_retrieved_search_truncated'
    assert any('stopped at the page limit' in w for w in r['warnings'])


def test_sports_retrieved_but_outside_window_is_explained():
    r = plan([ev('late', '21:00', '22:30')], start='12:00', end='18:00')
    cov = r['preference_coverage']['categories']['sports']
    assert cov['status'] == 'none_fit_constraints' and 'outside_available_hours' in cov['main_reasons']
    assert any('none fit your constraints (mainly: outside_available_hours' in w for w in r['warnings'])


def test_multi_category_gap_is_reported_as_alternatives():
    rows = [ev('s1', '10:00', '11:00', 'performing-arts'), ev('s2', '12:00', '13:00', 'performing-arts'),
            ev('s3', '14:00', '15:00', 'performing-arts'), ev('g', '18:00', '21:00', 'sports')]
    r = plan(rows, cats=('sports', 'performing-arts'))
    assert cats_of(r, rows) == ['performing-arts'] * 3
    assert r['preference_coverage']['categories']['sports']['status'] == 'not_selected'
    assert any('alternatives' in w and 'any order' in w for w in r['warnings'])


def test_keyword_changes_the_choice_and_missing_keyword_is_reported():
    rows = [ev('a', '10:00', '11:00', title='Soccer match'), ev('b', '15:00', '17:00', title='Basketball game')]
    r = plan(rows, keywords=['basketball'], max_events=1)
    assert r['validated_itinerary']['event_ids'] == ['b']
    r2 = plan(rows, keywords=['hockey'], max_events=1)
    assert r2['preference_coverage']['keywords']['hockey']['status'] == 'not_retrieved'
    assert any('"hockey" keyword' in w for w in r2['warnings'])


def test_selected_events_without_keyword_match_are_flagged():
    rows = [ev('a', '10:00', '11:00', title='Basketball game'), ev('b', '15:00', '16:00', title='Fencing open')]
    r = plan(rows, keywords=['basketball'])
    assert r['validated_itinerary']['event_ids'] == ['a', 'b']
    assert r['preference_coverage']['selected_without_keyword_match'] == ['b']
    assert any('1 of the 2 selected events match none of your keywords' in w for w in r['warnings'])
    assert 'selected_without_keyword_match' not in plan(rows)['preference_coverage']


# ---- same show, several performances

def test_same_series_is_selected_once_and_others_kept_as_alternatives():
    rows = [ev('r1', '10:00', '11:30', 'performing-arts', 'Holiday Spectacular', series_id='G1', venue='Hall'),
            ev('r2', '13:00', '14:30', 'performing-arts', 'Holiday Spectacular', series_id='G1', venue='Hall'),
            ev('r3', '16:00', '17:30', 'performing-arts', 'Holiday Spectacular', series_id='G1', venue='Hall'),
            ev('o', '19:00', '20:00', 'performing-arts', 'Other show', venue='Club')]
    r = plan(rows, cats=('performing-arts',))
    ids = r['validated_itinerary']['event_ids']
    assert ids == ['r1', 'o']
    alts = r['validated_itinerary']['items'][0]['other_showtimes']
    assert [a['event_id'] for a in alts] == ['r2', 'r3']
    assert {x['reason'] for x in r['unselected_events'] if x['event_id'] in ('r2', 'r3')} == {'same_show_other_time'}


def test_title_and_place_fallback_ignores_clock_times():
    a = ev('a', title='Harlem Nutcracker 12:00pm Show', address='W 127th St, New York')
    b = ev('b', title='Harlem Nutcracker 3:00pm Show', address='W 127th St, New York')
    assert show_key(a) == show_key(b) is not None


def test_same_title_without_place_or_at_other_place_is_not_merged():
    no_place = [ev('a', '10:00', '11:00', title='Open Mic'), ev('b', '14:00', '15:00', title='Open Mic')]
    assert show_key(no_place[0]) is None
    assert plan(no_place, max_events=3)['validated_itinerary']['event_ids'] == ['a', 'b']
    elsewhere = [ev('a', '10:00', '11:00', title='Open Mic', venue='Bar One'),
                 ev('b', '14:00', '15:00', title='Open Mic', venue='Bar Two')]
    assert plan(elsewhere)['validated_itinerary']['event_ids'] == ['a', 'b']


# ---- venue, address, coordinates and links: passed through, never invented

def test_missing_venue_and_link_stay_unknown_and_address_is_passed_through():
    r = plan([ev('g', venue=None, address='24th Street, Queens', latitude=40.7, longitude=-73.9)])
    item = r['validated_itinerary']['items'][0]
    assert item['venue'] is None and item['source_url'] is None
    assert item['address'] == '24th Street, Queens' and item['latitude'] == 40.7


def test_normalize_reads_venue_and_event_group_entities():
    raw = {'id': 'E1', 'title': 'Show', 'state': 'active', 'category': 'performing-arts', 'country': 'US',
           'timezone': 'America/New_York', 'start': '2026-12-10T18:00:00Z', 'end': '2026-12-10T20:00:00Z',
           'geo': {'geometry': {'type': 'Point', 'coordinates': [-73.98, 40.76]},
                   'address': {'formatted_address': '1260 6th Ave, New York'}},
           'entities': [{'entity_id': 'V1', 'name': 'Radio City Music Hall', 'type': 'venue'},
                        {'entity_id': 'G1', 'name': 'Holiday run', 'type': 'event-group', 'labels': ['residency']}]}
    e = normalize_event(raw, datetime(2026, 12, 10).date(), ['performing-arts'])
    assert (e['venue'], e['venue_id'], e['series_id']) == ('Radio City Music Hall', 'V1', 'G1')
    assert e['source_url'] is None
    raw['entities'] = []
    e = normalize_event(raw, datetime(2026, 12, 10).date(), ['performing-arts'])
    assert e['venue'] is None and e['series_id'] is None and e['address'] == '1260 6th Ave, New York'


# ---- page cap: stated keywords get a direct lookup

def test_keyword_lookup_when_pages_are_truncated(monkeypatch):
    import app.planner as planner
    monkeypatch.setattr(planner, 'utc_now', lambda: NOW)

    class Fake:
        calls = []

        def search(self, day, categories, keyword, radius, limit, page, **kw):
            self.calls.append((keyword, page))
            rows = [ev('kw', '20:00', '21:00', title='Basketball night')] if keyword else [ev(f'p{page}', '10:00', '11:00')]
            return {'events': rows, 'returned_count': 1, 'cached': False, 'fetched_at': 'fixture',
                    'upstream_total': 999, 'skipped_count': 0, 'has_more': keyword is None}
    fake = Fake()
    app.dependency_overrides[get_event_service] = lambda: fake
    try:
        with TestClient(app) as c:
            d = c.post('/plan', json={'constraints': {'date': DAY}, 'max_pages': 2, 'max_events': 1,
                                      'preferences': {'preferred_categories': ['sports'], 'keywords': ['basketball']}}).json()
        assert fake.calls == [(None, 0), (None, 1), ('basketball', 0)]
        assert d['source']['keyword_pages'][0]['added'] == 1
        assert d['validated_itinerary']['event_ids'] == ['kw']
    finally:
        app.dependency_overrides.clear()


def test_keyword_match_status_per_selected_event():
    rows = [ev('a', '10:00', '11:00', title='Basketball game'), ev('b', '15:00', '16:00', title='Fencing open')]
    items = plan(rows, keywords=['basketball'])['validated_itinerary']['items']
    assert [(i['event_id'], i['keyword_match_status'], i['matched_keywords']) for i in items] == \
        [('a', 'matched', ['basketball']), ('b', 'unmatched', [])]
    assert {i['keyword_match_status'] for i in plan(rows)['validated_itinerary']['items']} == {'not_requested'}
    r = plan(rows, keywords=['basketball'])
    assert r['llm_context']['validated_itinerary']['items'][1]['keyword_match_status'] == 'unmatched'
