"""Real LLM check. By default needs ONLY the LLM key (no PredictHQ token).

    python scripts/llm_live_demo.py                       # LLM only
    python scripts/llm_live_demo.py --text "下午想看喜剧"   # your own wish text
    python scripts/llm_live_demo.py --with-plan --date 2026-12-12   # full pipeline (needs PredictHQ too)

LLM only (default):
  1. POST /llm/preferences   real model call on your text
  2. POST /llm/explanations  real model call on the team's synthetic itinerary
     (contracts/llm_explanation_request.example.json, fictional events, data_mode=synthetic_fixture)
     or on a real `llm_context` JSON passed with --context.
--with-plan: preferences -> POST /plan (PredictHQ + rule planner) -> explanations.

Runs through FastAPI's TestClient, so the real routes and validation are exercised without starting a
server. Requires OPENAI_API_KEY and OPENAI_MODEL in .env, and LLM_MODE unset. The run record is saved
to evaluation/private/ (git-ignored) and token usage to logs/llm_usage.jsonl.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient  # noqa: E402

from app.llm import usage_log_path  # noqa: E402
from app.main import app  # noqa: E402

NY = ZoneInfo('America/New_York')


def show(title, data):
    print(f'\n== {title} ==')
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--date', default=(datetime.now(NY).date() + timedelta(days=1)).isoformat())
    p.add_argument('--text', default='晚上想听爵士，安排轻松一点')
    p.add_argument('--start', default='17:00', help='available_start HH:MM')
    p.add_argument('--end', default='23:30', help='available_end HH:MM')
    p.add_argument('--budget', type=float, default=None)
    p.add_argument('--lang', choices=['en', 'zh'], default='zh')
    p.add_argument('--context', help='Path to an llm_context JSON (default: team synthetic example).')
    p.add_argument('--with-plan', action='store_true', help='Also call POST /plan (needs PREDICTHQ_API_TOKEN).')
    p.add_argument('--no-estimates', action='store_true',
                   help='Do not allow labelled estimated durations for events without an end time.')
    a = p.parse_args()
    if os.getenv('LLM_MODE', '').strip().lower() == 'fixture':
        raise SystemExit('LLM_MODE=fixture is set. Unset it for a real model run.')

    client = TestClient(app)
    constraints = {'city': 'New York', 'date': a.date, 'timezone': 'America/New_York',
                   'available_start': a.start, 'available_end': a.end,
                   'ticket_budget_usd': a.budget, 'strict_budget': False}
    record = {'run_at': datetime.now(NY).isoformat(), 'input': {'user_text': a.text, 'constraints': constraints}}
    out_dir = ROOT / 'evaluation' / 'private'
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f'llm_live_{datetime.now(NY):%Y%m%d_%H%M%S}.json'

    def finish(code):
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\nSaved run record: {path}\nToken usage log:  {usage_log_path()}')
        return code

    r = client.post('/llm/preferences', json={'user_text': a.text, 'constraints': constraints})
    record['preferences_response'] = r.json()
    if r.status_code != 200:
        print(f'/llm/preferences failed: HTTP {r.status_code}: {r.json().get("error")}'); return finish(1)
    prefs = r.json()
    show('1. /llm/preferences', prefs)
    if prefs['requires_confirmation']:
        print('\nNOTE: the UI would ask the user these questions before planning. '
              'This demo continues with the form values unchanged.')

    if not a.with_plan:
        path_ctx = Path(a.context) if a.context else ROOT / 'contracts' / 'llm_explanation_request.example.json'
        ctx = json.loads(path_ctx.read_text(encoding='utf-8'))
        ctx = ctx | {'output_language': a.lang, 'user_text': a.text}
        record['explanation_context_file'] = str(path_ctx)
        print(f"\n== 2. Itinerary to explain: {path_ctx.name} (data_mode={ctx.get('data_mode')}) ==")
        r = client.post('/llm/explanations', json=ctx)
        record['explanations_response'] = r.json()
        if r.status_code != 200:
            print(f'/llm/explanations failed: HTTP {r.status_code}: {r.json().get("error")}'); return finish(1)
        show('3. /llm/explanations', r.json())
        return finish(0)

    plan_body = {'constraints': prefs['constraints'], 'preferences': prefs['preferences'],
                 'allow_estimated_durations': not a.no_estimates, 'estimated_duration_minutes': 120,
                 'max_events': prefs['max_events'] or 3, 'output_language': a.lang}
    r = client.post('/plan', json=plan_body)
    if r.status_code != 200:
        record['plan_error'] = r.json()
        print(f'/plan failed: HTTP {r.status_code}: {r.json().get("detail")}'); return finish(1)
    plan = r.json()
    record['plan'] = {k: plan[k] for k in ('status', 'request', 'source', 'validated_itinerary',
                                           'rejection_counts', 'unselected_events', 'warnings')}
    print(f"\n== 2. /plan: status={plan['status']}, retrieved {plan['source']['retrieved_count']} PredictHQ events ==")
    for item in plan['validated_itinerary']['items']:
        end = item['planned_end'][11:16] + (' (estimated)' if item['end_time_estimated'] else '')
        print(f"  {item['planned_start'][11:16]}-{end}  {item['title']}  [{item['event_id']}]")
    print('  rejection counts:', plan['rejection_counts'])
    if plan['status'] != 'ok':
        print('Empty plan: nothing to explain (by design the LLM is not called). '
              'Try another date, wider hours, or allow estimated durations.')
        return finish(1)

    ctx = plan['llm_context'] | {'user_text': a.text}
    r = client.post('/llm/explanations', json=ctx)
    record['explanations_response'] = r.json()
    if r.status_code != 200:
        print(f'/llm/explanations failed: HTTP {r.status_code}: {r.json().get("error")}'); return finish(1)
    show('3. /llm/explanations', r.json())
    return finish(0)


if __name__ == '__main__':
    raise SystemExit(main())
