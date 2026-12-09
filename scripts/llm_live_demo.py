"""Verify real LLM calls, optionally through the full PredictHQ -> /plan -> explanation chain.

    python scripts/llm_live_demo.py                    # LLM only: real /llm/preferences + /llm/explanations
    python scripts/llm_live_demo.py --with-plan        # full chain: /llm/preferences -> /plan (PredictHQ) -> /llm/explanations
    python scripts/llm_live_demo.py --with-plan --summary docs/llm_verification.json

LLM only: preferences on your text; explanations on the team's synthetic itinerary
(contracts/llm_explanation_request.example.json, fictional events), or on --context <llm_context.json>.

Every run records, per step: HTTP status, success, latency, model, prompt version, attempts and tokens.
  * Full private record (real event data, model text) -> evaluation/private/  (git-ignored)
  * --summary FILE: a SANITIZED summary (no keys, no model text, no real event titles/IDs; counts,
    statuses, model, prompt versions, tokens, latency only) that may be committed to GitHub.
Runs in-process through FastAPI's TestClient, so the real routes and validation are exercised.
Requires OPENAI_API_KEY/OPENAI_MODEL in .env (and PREDICTHQ_API_TOKEN for --with-plan); LLM_MODE must be unset.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient  # noqa: E402

from app.llm import usage_log_path  # noqa: E402
from app.main import app  # noqa: E402

NY = ZoneInfo('America/New_York')


def git_info():
    def run(*a):
        try:
            return subprocess.run(['git', *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    return {'commit': run('rev-parse', 'HEAD'), 'branch': run('rev-parse', '--abbrev-ref', 'HEAD'),
            'dirty': bool(run('status', '--porcelain', '--untracked-files=no'))}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--date', default=(datetime.now(NY).date() + timedelta(days=1)).isoformat())
    p.add_argument('--text', default='晚上想听爵士，安排轻松一点')
    p.add_argument('--start', default='17:00', help='available_start HH:MM')
    p.add_argument('--end', default='23:30', help='available_end HH:MM')
    p.add_argument('--budget', type=float, default=None)
    p.add_argument('--lang', choices=['en', 'zh'], default='zh')
    p.add_argument('--context', help='Path to an llm_context JSON (default: team synthetic example).')
    p.add_argument('--with-plan', action='store_true', help='Full chain via POST /plan (needs PREDICTHQ_API_TOKEN).')
    p.add_argument('--no-estimates', action='store_true',
                   help='Do not allow labelled estimated durations for events without an end time.')
    p.add_argument('--summary', help='Write/merge a sanitized summary JSON here (safe to commit).')
    a = p.parse_args()
    if os.getenv('LLM_MODE', '').strip().lower() == 'fixture':
        raise SystemExit('LLM_MODE=fixture is set. Unset it for a real model run.')

    client = TestClient(app)
    version = client.get('/llm/version').json()
    mode = 'full_chain' if a.with_plan else 'llm_only'
    steps, record = [], {'run_at': datetime.now(NY).isoformat(), 'mode': mode, 'git': git_info(),
                         'llm_version': version, 'input': {'user_text': a.text}}

    def call(name, path, body):
        t0 = time.perf_counter()
        r = client.post(path, json=body)
        ms = round((time.perf_counter() - t0) * 1000)
        data = r.json()
        step = {'step': name, 'endpoint': path, 'http': r.status_code, 'ok': r.status_code == 200, 'latency_ms': ms}
        if isinstance(data, dict) and 'llm' in data and r.status_code == 200:
            step.update(model=data['llm']['model'], source=data['llm']['source'], attempts=data['llm']['attempts'],
                        **data['llm']['usage'])
        if r.status_code != 200:
            step['error'] = data.get('error') or data.get('detail')
        steps.append(step)
        record[name] = data
        status = 'OK' if step['ok'] else f"FAILED ({step.get('error')})"
        print(f"\n== {name}: {path} -> HTTP {r.status_code} {status}, {ms} ms"
              + (f", {step.get('model')}, {step.get('total_tokens')} tokens" if step.get('model') else '') + ' ==')
        return data if r.status_code == 200 else None

    constraints = {'city': 'New York', 'date': a.date, 'timezone': 'America/New_York',
                   'available_start': a.start, 'available_end': a.end,
                   'ticket_budget_usd': a.budget, 'strict_budget': False}
    record['input']['constraints'] = constraints
    checks, plan_summary = {}, None

    prefs = call('preferences', '/llm/preferences', {'user_text': a.text, 'constraints': constraints})
    if prefs:
        print(json.dumps({k: prefs[k] for k in ('preferences', 'max_events', 'clarification_questions',
                                                 'requires_confirmation')}, ensure_ascii=False, indent=2))
        checks['constraints_unchanged'] = prefs['constraints'] == constraints
        checks['requires_confirmation_true'] = prefs['requires_confirmation'] is True
        checks['real_model'] = prefs['llm']['source'] == 'openai'

        if a.with_plan:
            plan = call('plan', '/plan', {
                'constraints': prefs['constraints'], 'preferences': prefs['preferences'],
                'allow_estimated_durations': not a.no_estimates, 'estimated_duration_minutes': 120,
                'max_events': prefs['max_events'] or 3, 'output_language': a.lang})
            ctx = None
            if plan:
                v = plan['validated_itinerary']
                plan_summary = {'status': plan['status'], 'retrieved_count': plan['source']['retrieved_count'],
                                'selected_count': len(v['event_ids']),
                                'time_constraints_passed': v['time_constraints_passed'],
                                'budget_verified': v['budget_verified'],
                                'estimated_end_times_used': v['has_estimated_end_times'],
                                'rejection_counts': plan['rejection_counts'], 'data_source': 'PredictHQ live'}
                print(json.dumps(plan_summary, ensure_ascii=False, indent=2))
                for it in v['items']:
                    end = it['planned_end'][11:16] + (' (estimated)' if it['end_time_estimated'] else '')
                    print(f"  {it['planned_start'][11:16]}-{end}  {it['title']}  [{it['event_id']}]")
                if plan['status'] == 'ok':
                    ctx = plan['llm_context']
                else:
                    print('Plan is empty: by design the LLM is not called. Try another date or wider hours.')
        else:
            path_ctx = Path(a.context) if a.context else ROOT / 'contracts' / 'llm_explanation_request.example.json'
            ctx = json.loads(path_ctx.read_text(encoding='utf-8')) | {'output_language': a.lang}
            record['explanation_context_file'] = str(path_ctx)

        if ctx:
            expl = call('explanations', '/llm/explanations', ctx | {'user_text': a.text})
            if expl:
                print(json.dumps({k: expl[k] for k in ('summary', 'event_explanations', 'tradeoffs', 'warnings')},
                                 ensure_ascii=False, indent=2))
                ids = set(ctx['validated_itinerary']['event_ids'])
                got = [x['event_id'] for x in expl['event_explanations']]
                checks['explanation_ids_in_itinerary'] = set(got) == ids and len(got) == len(ids)
                checks['explanation_real_model'] = expl['llm']['source'] == 'openai'
                checks['warnings_present'] = bool(expl['warnings'])

    ok = bool(steps) and all(s['ok'] for s in steps) and all(checks.values()) and \
        any(s['endpoint'] == '/llm/explanations' for s in steps)
    record['steps'], record['checks'], record['passed'] = steps, checks, ok

    out = ROOT / 'evaluation' / 'private' / f"llm_live_{mode}_{datetime.now(NY):%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')

    print('\n== Result ==')
    for s in steps:
        print(f"  {s['endpoint']:<20} HTTP {s['http']}  {s['latency_ms']:>6} ms  "
              + (f"{s.get('model')}  attempts={s.get('attempts')}  in={s.get('input_tokens')} "
                 f"out={s.get('output_tokens')}" if s.get('model') else ''))
    print('  checks:', checks)
    print(f"  PASSED: {ok}")
    print(f'\nPrivate record (do not commit): {out.relative_to(ROOT)}\nToken usage log: {usage_log_path()}')

    if a.summary:
        path = Path(a.summary)
        summary = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        summary['note'] = ('Sanitized verification summary: no API keys, model text, real event titles or IDs. '
                           'Full records are kept privately in evaluation/private/.')
        summary[mode] = {
            'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'git': record['git'],
            'model_returned': next((s['model'] for s in steps if s.get('model')), None),
            'llm_version': {k: version[k] for k in ('provider', 'configured_model', 'params', 'prompt_versions')},
            'explanation_input': 'PredictHQ live via /plan' if a.with_plan else 'team synthetic fixture itinerary',
            'steps': [{k: s.get(k) for k in ('endpoint', 'http', 'ok', 'latency_ms', 'model', 'attempts',
                                              'input_tokens', 'output_tokens', 'total_tokens')}
                      | ({'error_code': (s['error'] or {}).get('code') if isinstance(s.get('error'), dict)
                          else str(s.get('error'))} if not s['ok'] else {}) for s in steps],
            'plan': plan_summary, 'checks': checks, 'passed': ok,
            'credentials_logged': False,
        }
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'Sanitized summary (safe to commit): {path}')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
