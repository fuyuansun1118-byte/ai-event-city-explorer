"""Save failing real-web cases (full requests and responses) before any fix is deployed.

Runs each case through the deployed API the same way the web page does:
user text -> POST /llm/preferences -> confirmed preferences (accepted as returned) -> POST /plan.
Optionally also saves one page of raw PredictHQ rows (local .env token) to check which source fields exist
(venue entities, event groups, url).

Everything is written to evaluation/private/failure_cases/<run>/ (git-ignored: it contains real event data).

    python scripts/capture_failure_cases.py --base-url https://ai-event-city-explorer.onrender.com --raw-predicthq
"""
import argparse
import collections
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
NY = ZoneInfo('America/New_York')
CASES = [
    {'id': 'C1_sports_afternoon', 'user_text': 'I want to watch a live sports game this afternoon',
     'window': ('12:00', '18:00'), 'problem': 'sports requested; check that only sports are returned'},
    {'id': 'C2_sport_then_show', 'user_text': 'Something sporty in the afternoon, then a show',
     'window': ('12:00', '23:00'), 'problem': 'two-stage request; check category mix and order'},
    {'id': 'C3_sport_then_show_default_window', 'user_text': 'Something sporty in the afternoon, then a show',
     'window': ('17:00', '23:00'), 'problem': 'same example button with the page default window'},
    {'id': 'C4_basketball_keyword', 'user_text': 'A basketball game tonight',
     'window': ('17:00', '23:00'), 'problem': 'keyword should influence selection'},
    {'id': 'C5_holiday_show_all_day', 'user_text': 'A holiday stage show with dancing, any time today',
     'window': ('10:00', '23:00'), 'problem': 'check for the same show selected twice (e.g. several performances)'},
]


def post(c, path, body):
    for attempt in range(3):
        r = c.post(path, json=body)
        if r.status_code == 429 and attempt < 2:
            wait = int(r.headers.get('retry-after', '15')) + 1
            print(f'  rate limited, waiting {wait} s'); time.sleep(wait); continue
        return r.status_code, (r.json() if 'json' in r.headers.get('content-type', '') else {'raw': r.text[:2000]})


def summary(plan, prefs_resp):
    out = {'parsed_categories': (prefs_resp.get('preferences') or {}).get('preferred_categories'),
           'parsed_keywords': (prefs_resp.get('preferences') or {}).get('keywords'),
           'parsed_period': (prefs_resp.get('preferences') or {}).get('preferred_time_period')}
    if not isinstance(plan, dict) or 'validated_itinerary' not in plan:
        return out | {'plan_error': plan}
    events = {e['id']: e for e in plan.get('eligible_events', [])}
    sent = plan['request']['preferences']
    out |= {'plan_request_categories': sent['preferred_categories'], 'plan_request_keywords': sent['keywords'],
            'status': plan['status'], 'search_truncated': plan['source'].get('search_truncated'),
            'retrieved': plan['source'].get('retrieved_count'),
            'eligible_by_category': dict(collections.Counter(e['category'] for e in plan.get('eligible_events', []))),
            'rejection_counts': plan.get('rejection_counts'),
            'selected': [{'start': i['planned_start'][11:16], 'category': events.get(i['event_id'], {}).get('category'),
                          'title': i['title'], 'venue': i.get('venue'),
                          'address': events.get(i['event_id'], {}).get('address'),
                          'has_coordinates': events.get(i['event_id'], {}).get('latitude') is not None,
                          'source_url': i.get('source_url'), 'matched_keywords': i.get('matched_keywords'),
                          'score': i.get('selection_score')} for i in plan['validated_itinerary']['items']]}
    titles = collections.Counter(s['title'].strip().casefold() for s in out['selected'])
    out['duplicate_titles_selected'] = [t for t, n in titles.items() if n > 1]
    out['category_outside_request'] = [s['title'] for s in out['selected'] if s['category'] not in sent['preferred_categories']]
    return out


def raw_predicthq(day, out_dir):
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    token = os.getenv('PREDICTHQ_API_TOKEN', '').strip()
    if not token:
        print('No PREDICTHQ_API_TOKEN in .env; skipping raw rows.'); return
    params = {'within': '30km@40.7128,-74.0060', 'country': 'US', 'start.gte': day, 'start.lt':
              (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat(), 'start.tz': 'America/New_York',
              'category': 'performing-arts,sports', 'state': 'active', 'sort': 'start', 'limit': 50}
    r = httpx.get('https://api.predicthq.com/v1/events/', params=params,
                  headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}, timeout=30)
    data = r.json()
    rows = data.get('results', [])
    (out_dir / 'raw_predicthq_page0.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    types = collections.Counter(e.get('type') for row in rows for e in (row.get('entities') or []))
    print(f'raw PredictHQ: HTTP {r.status_code}, {len(rows)} rows; entity types {dict(types)}; '
          f'rows with venue entity {sum(any(e.get("type") == "venue" for e in row.get("entities") or []) for row in rows)}; '
          f'rows with url {sum(bool(row.get("url")) for row in rows)}; '
          f'rows with geo.address {sum(bool((row.get("geo") or {}).get("address")) for row in rows)}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-url', default='https://ai-event-city-explorer.onrender.com')
    ap.add_argument('--date', default=(datetime.now(NY).date() + timedelta(days=1)).isoformat())
    ap.add_argument('--cases', help='comma-separated case IDs (default: all)')
    ap.add_argument('--raw-predicthq', action='store_true')
    a = ap.parse_args()
    run = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    out_dir = ROOT / 'evaluation' / 'private' / 'failure_cases' / run
    out_dir.mkdir(parents=True, exist_ok=True)
    c = httpx.Client(base_url=a.base_url.rstrip('/'), timeout=180)
    status = c.get('/deploy/status').json()
    (out_dir / 'deploy_status.json').write_text(json.dumps(status, indent=1), encoding='utf-8')
    print(f'Deployed commit {status.get("commit")}, event source {status.get("event_source")}, date {a.date}')
    wanted = set(a.cases.split(',')) if a.cases else None
    for n, case in enumerate(x for x in CASES if not wanted or x['id'] in wanted):
        if n:
            time.sleep(12)  # stay under the public LLM rate limit (6 per minute)
        cons = {'city': 'New York', 'date': a.date, 'timezone': 'America/New_York', 'available_start': case['window'][0],
                'available_end': case['window'][1], 'ticket_budget_usd': None, 'strict_budget': False}
        pref_req = {'user_text': case['user_text'], 'constraints': cons}
        code1, pref = post(c, '/llm/preferences', pref_req)
        record = {'case': case, 'base_url': a.base_url, 'deployed_commit': status.get('commit'),
                  'captured_at_utc': datetime.now(timezone.utc).isoformat(),
                  'steps': [{'endpoint': '/llm/preferences', 'request': pref_req, 'http': code1, 'response': pref}]}
        plan = None
        if code1 == 200:
            plan_req = {'constraints': cons, 'preferences': pref['preferences'], 'allow_estimated_durations': True,
                        'max_events': pref.get('max_events') or 3, 'output_language': 'en'}
            code2, plan = post(c, '/plan', plan_req)
            record['steps'].append({'endpoint': '/plan', 'request': plan_req, 'http': code2, 'response': plan})
        record['summary'] = summary(plan, pref if code1 == 200 else {})
        (out_dir / f"{case['id']}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding='utf-8')
        s = record['summary']
        print(f"\n{case['id']}: parsed {s.get('parsed_categories')} kw {s.get('parsed_keywords')} period {s.get('parsed_period')}")
        for x in s.get('selected', []):
            print(f"   {x['start']} [{x['category']}] {x['title'][:60]} | venue={x['venue']} | url={'yes' if x['source_url'] else 'no'} | kw={x['matched_keywords']}")
        print(f"   truncated={s.get('search_truncated')} eligible_by_category={s.get('eligible_by_category')} "
              f"duplicates={s.get('duplicate_titles_selected')} outside_request={s.get('category_outside_request')}")
    if a.raw_predicthq:
        raw_predicthq(a.date, out_dir)
    print(f'\nSaved to {out_dir.relative_to(ROOT)} (private, not committed).')


if __name__ == '__main__':
    sys.exit(main())
