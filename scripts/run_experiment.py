"""Run the A/B comparison on fixed event data and export per-run logs and summary tables.

  A = rule baseline: structured preferences -> POST /plan (no LLM)
  B = full system:   POST /llm/preferences -> scripted confirmation -> POST /plan -> POST /llm/explanations

Usage (in-process, no server needed):
  python scripts/run_experiment.py --snapshot evaluation/private/snapshots/live_2026-12-12_....json
  python scripts/run_experiment.py --synthetic-only                  # edge cases only, no snapshot needed
  python scripts/run_experiment.py --synthetic-only --llm-mode fixture   # dry run of the framework, $0
Against the API running in Docker (start it with the same snapshot files, see docs/06_EXPERIMENT_ZH.md):
  python scripts/run_experiment.py --snapshot ... --base-url http://localhost:8000

Outputs go to evaluation/private/runs/<run_id>/ (git-ignored): manifest.json, runs.jsonl, summary.csv,
parse_scores.csv, comparison.csv, manual_review.csv. Fixture dry runs are marked dry_run=true and must
never be reported as results.
"""
import argparse
import csv
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
NY = ZoneInfo('America/New_York')
FIXTURE_DIR = ROOT / 'experiments' / 'fixtures'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git_info():
    def run(*args):
        try:
            return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    status = run('status', '--porcelain', '--untracked-files=no')
    return {'commit': run('rev-parse', 'HEAD'), 'branch': run('rev-parse', '--abbrev-ref', 'HEAD'),
            'dirty': bool(status) if status is not None else None}


class Api:
    """Same calls in-process (TestClient) or over HTTP (Docker); records latency per call."""

    def __init__(self, client):
        self.client = client

    def call(self, method, path, body=None):
        t0 = time.perf_counter()
        r = self.client.request(method, path, json=body) if body is not None else self.client.request(method, path)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            data = r.json()
        except ValueError:
            data = {'error': {'code': 'UNREADABLE_RESPONSE', 'message': r.text[:200], 'retryable': False}}
        return r.status_code, data, ms


def error_of(status, data):
    if status == 200:
        return None
    if isinstance(data, dict) and isinstance(data.get('error'), dict):
        return data['error'].get('code') or f'http_{status}'
    return f'http_{status}'


def materialize(s, live_date):
    s = json.loads(json.dumps(s).replace('{SNAPSHOT_DATE}', live_date or '{SNAPSHOT_DATE}'))
    s['constraints'] = {'city': 'New York', 'date': s['date'], 'timezone': 'America/New_York', **s['constraints']}
    return s


def plan_body(s, preferences, max_events, constraints=None, plan_options=None, excluded=()):
    o = {**s['plan_options'], **(plan_options or {})}
    return {'constraints': constraints or s['constraints'], 'preferences': preferences,
            'excluded_event_ids': list(excluded), 'transfer_buffer_minutes': o['transfer_buffer_minutes'],
            'allow_estimated_durations': o['allow_estimated_durations'],
            'estimated_duration_minutes': o['estimated_duration_minutes'], 'max_events': max_events,
            'max_pages': o['max_pages'], 'radius_km': o['radius_km'], 'output_language': s['output_language']}


class Runner:
    def __init__(self, api, datasets, evaluate, fabrication_problems):
        self.api, self.datasets, self.ev, self.fab = api, datasets, evaluate, fabrication_problems

    # ---- steps
    def plan(self, rec, label, body):
        st, data, ms = self.api.call('POST', '/plan', body)
        step = {'step': label, 'endpoint': '/plan', 'http': st, 'latency_ms': ms, 'error': error_of(st, data),
                'request': body}
        if st == 200:
            dataset = self.datasets.get(body['constraints']['date'], {})
            step['status'] = data['status']
            step['selected_ids'] = data['validated_itinerary']['event_ids']
            step['budget_status'] = self.ev.budget_status(data)
            step['verify'] = self.ev.verify_plan(data, body, dataset)
            step['rejection_counts'] = data.get('rejection_counts')
            step['unselected_events'] = data.get('unselected_events')
            step['retrieved_count'] = data['source'].get('retrieved_count')
            step['items'] = data['validated_itinerary']['items']
        else:
            step['detail'] = data
        rec['steps'].append(step)
        return data if st == 200 else None

    def parse(self, rec, label, text, constraints, gold):
        body = {'user_text': text, 'constraints': constraints}
        st, data, ms = self.api.call('POST', '/llm/preferences', body)
        step = {'step': label, 'endpoint': '/llm/preferences', 'http': st, 'latency_ms': ms, 'llm': True,
                'error': error_of(st, data), 'request': body}
        if st == 200:
            step['response'] = data
            step['usage'] = data['llm']['usage']; step['model'] = data['llm']['model']
            step['attempts'] = data['llm']['attempts']
            step['constraints_unchanged'] = data['constraints'] == constraints
            step['requires_confirmation'] = data['requires_confirmation']
            step['score'] = self.ev.score_parse(data, gold) if gold else None
        else:
            step['detail'] = data
        rec['steps'].append(step)
        return data if st == 200 else None

    def explain(self, rec, label, plan, user_text, dataset):
        ctx = plan['llm_context'] | {'user_text': user_text}
        st, data, ms = self.api.call('POST', '/llm/explanations', ctx)
        step = {'step': label, 'endpoint': '/llm/explanations', 'http': st, 'latency_ms': ms, 'llm': True,
                'error': error_of(st, data)}
        if st == 200:
            ids = set(plan['validated_itinerary']['event_ids'])
            step['response'] = data
            step['usage'] = data['llm']['usage']; step['model'] = data['llm']['model']
            step['attempts'] = data['llm']['attempts']
            got = [x['event_id'] for x in data['event_explanations']]
            step['explanation_ids_ok'] = set(got) == ids and len(got) == len(ids)
            records = [dataset[i] for i in ids if i in dataset]
            texts = [('summary', None, data['summary'])] + \
                    [('reason', x['event_id'], x['reason']) for x in data['event_explanations']] + \
                    [('tradeoff', None, t) for t in data['tradeoffs']]
            constraints = _Constraints(plan['llm_context']['constraints'])
            step['statements'] = [{'kind': k, 'event_id': i, 'text': t,
                                   'auto_flags': self.fab(t, records, constraints)} for k, i, t in texts]
        else:
            step['detail'] = data
        rec['steps'].append(step)
        return data if st == 200 else None

    # ---- groups
    def confirm(self, s, parsed, overrides):
        """Scripted user: confirms the parsed preferences; answers only questions the model actually asked."""
        prefs = dict(parsed['preferences'])
        asked = {q['topic'] for q in parsed['clarification_questions']}
        applied = {}
        for topic, change in (overrides or {}).items():
            if topic in asked:
                prefs.update(change); applied[topic] = change
        return prefs, {'asked_topics': sorted(asked), 'applied_overrides': applied,
                       'requires_confirmation': parsed['requires_confirmation']}

    def run(self, s, group, repeat):
        rec = {'scenario_id': s['id'], 'type': s['type'], 'data_source': s['data_source'], 'group': group,
               'repeat': repeat, 'started_at': datetime.now(NY).isoformat(), 'steps': []}
        dataset = self.datasets.get(s['date'], {})
        t0 = time.perf_counter()
        explanation_called = False
        if group == 'A':
            body = plan_body(s, s['group_a']['preferences'], s['group_a']['max_events'])
            plan = self.plan(rec, 'plan', body)
        else:
            parsed = self.parse(rec, 'parse', s['group_b']['user_text'], s['constraints'], s['gold_parse'])
            plan, body = None, None
            if parsed:
                prefs, conf = self.confirm(s, parsed, s['group_b'].get('confirm_overrides'))
                rec['confirmation'] = conf
                body = plan_body(s, prefs, parsed['max_events'] or s['plan_options']['max_events'])
                plan = self.plan(rec, 'plan', body)
                if plan and plan['status'] == 'ok':
                    explanation_called = True
                    self.explain(rec, 'explain', plan, s['group_b']['user_text'], dataset)
        rec['expect'] = self.ev.check_expect(s['expect'], plan, explanation_called=explanation_called if group == 'B'
                                             else None) if plan else {'plan_available': False}
        if s.get('revise') and plan:
            self.revise(rec, s, group, plan, body, dataset)
        rec['total_latency_ms'] = round((time.perf_counter() - t0) * 1000, 1)
        return rec

    def revise(self, rec, s, group, plan, body, dataset):
        r = s['revise']
        prev = plan['validated_itinerary']['event_ids']
        if r['kind'] == 'exclude_first_selected':
            if not prev:
                rec['revise'] = {'kind': r['kind'], 'skipped': 'initial plan empty'}; return
            new_body = {**body, 'excluded_event_ids': [prev[0]]}
        elif r['kind'] == 'change_constraints':
            new_body = {**body, 'constraints': {**body['constraints'], **r['constraints']}}
        elif r['kind'] == 'change_plan_options':
            new_body = {**body, **r['plan_options']}
        elif r['kind'] == 'change_interest':
            if group == 'A':
                new_body = {**body, 'preferences': r['group_a_preferences']}
            else:
                parsed = self.parse(rec, 'revise_parse', r['group_b_text'], body['constraints'], r.get('gold_parse'))
                if not parsed:
                    rec['revise'] = {'kind': r['kind'], 'skipped': 'parse failed'}; return
                prefs, _ = self.confirm(s, parsed, {})
                new_body = {**body, 'preferences': prefs}
        else:
            raise ValueError(r['kind'])
        new_plan = self.plan(rec, 'revise_plan', new_body)
        if new_plan and group == 'B' and new_plan['status'] == 'ok':
            self.explain(rec, 'revise_explain', new_plan, r.get('group_b_text') or s['group_b']['user_text'], dataset)
        rec['revise'] = {'kind': r['kind'], 'expect': self.ev.check_expect(
            r['expect'], new_plan, previous_ids=prev, request=new_body, dataset=dataset) if new_plan else None}


class _Constraints:
    """Attribute view over a constraints dict, for app.llm.fabrication_problems."""
    def __init__(self, d):
        d = d or {}
        self.available_start = d.get('available_start', '00:00')
        self.available_end = d.get('available_end', '23:59')
        self.ticket_budget_usd = d.get('ticket_budget_usd')


# ------------------------------------------------------------------ exports

def summarize(rec):
    steps = rec['steps']
    llm = [x for x in steps if x.get('llm')]
    plans = [x for x in steps if x['endpoint'] == '/plan']
    first = plans[0] if plans else {}
    parse = next((x for x in steps if x['step'] == 'parse'), {})
    expl = [x for x in steps if x['endpoint'] == '/llm/explanations' and x['http'] == 200]
    flags = sum(len(st['auto_flags']) for x in expl for st in x['statements'])
    checks = [v for v in rec['expect'].values() if v is not None]
    rev = (rec.get('revise') or {}).get('expect') or {}
    rev_checks = [v for v in rev.values() if v is not None]
    return {
        'scenario_id': rec['scenario_id'], 'type': rec['type'], 'data_source': rec['data_source'],
        'group': rec['group'], 'repeat': rec['repeat'],
        'plan_status': first.get('status'), 'selected_ids': ' '.join(first.get('selected_ids') or []),
        'selected_count': len(first.get('selected_ids') or []), 'retrieved_count': first.get('retrieved_count'),
        'time_constraints_ok': all(p.get('verify', {}).get('time_constraints_ok', True) for p in plans),
        'ids_from_input_ok': all(p.get('verify', {}).get('ids_from_input_ok', True) for p in plans),
        'violations': ' '.join(v for p in plans for v in p.get('verify', {}).get('violations', [])),
        'budget_status': first.get('budget_status'),
        'expected_checks_passed': f'{sum(checks)}/{len(checks)}',
        'revise_checks_passed': f'{sum(rev_checks)}/{len(rev_checks)}' if rec.get('revise') else '',
        'parse_accuracy': (parse.get('score') or {}).get('accuracy') if parse else '',
        'parse_wrong_fields': ' '.join((parse.get('score') or {}).get('wrong_fields', [])) if parse else '',
        'constraints_unchanged': parse.get('constraints_unchanged', '') if parse else '',
        'explanation_ids_ok': all(x['explanation_ids_ok'] for x in expl) if expl else '',
        'auto_flagged_statements': flags if expl else '',
        'total_latency_ms': rec['total_latency_ms'],
        'llm_latency_ms': round(sum(x['latency_ms'] for x in llm), 1) if llm else 0,
        'llm_calls': len(llm), 'llm_attempts': sum(x.get('attempts') or 0 for x in llm),
        'model': next((x['model'] for x in llm if x.get('model')), ''),
        'input_tokens': sum((x.get('usage') or {}).get('input_tokens', 0) for x in llm),
        'output_tokens': sum((x.get('usage') or {}).get('output_tokens', 0) for x in llm),
        'errors': ' '.join(x['error'] for x in steps if x.get('error')),
    }


def write_csv(path, rows):
    if not rows:
        return
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--snapshot', help='Live snapshot JSON from scripts/capture_snapshot.py')
    p.add_argument('--synthetic-only', action='store_true', help='Run only synthetic_fixture scenarios.')
    p.add_argument('--scenarios', help='Comma-separated scenario IDs (default: all applicable)')
    p.add_argument('--groups', default='A,B')
    p.add_argument('--repeat', type=int, default=1)
    p.add_argument('--base-url', help='Call a running API (e.g. Docker) instead of running in-process.')
    p.add_argument('--llm-mode', choices=['real', 'fixture'], default='real',
                   help='fixture = framework dry run with labelled fake LLM output (never report it).')
    p.add_argument('--label', default='')
    p.add_argument('--out', default=str(ROOT / 'evaluation' / 'private' / 'runs'))
    a = p.parse_args()

    spec = json.loads((ROOT / 'experiments' / 'scenarios.json').read_text(encoding='utf-8'))
    fixture_files = sorted(FIXTURE_DIR.glob('*.json'))
    files = ([] if a.synthetic_only or not a.snapshot else [Path(a.snapshot)]) + fixture_files
    if not a.synthetic_only and not a.snapshot:
        raise SystemExit('Pass --snapshot <file> for live scenarios, or --synthetic-only.')

    from app.snapshot import load_snapshot
    snaps = [load_snapshot(f) for f in files]
    live = [x for x in snaps if x['meta']['data_mode'] == 'live_snapshot']
    if len(live) > 1:
        raise SystemExit('Use exactly one live snapshot per experiment run.')
    live_date = live[0]['meta']['date'] if live else None
    if live_date and live_date <= datetime.now(NY).date().isoformat():
        raise SystemExit(f'Live snapshot date {live_date} is not in the future; /plan would reject it. '
                         'Capture a new snapshot for a later date.')
    datasets = {x['meta']['date']: {e['id']: e for e in x['events']} for x in snaps}

    wanted = set(a.scenarios.split(',')) if a.scenarios else None
    scenarios = [materialize(s, live_date) for s in spec['scenarios']
                 if (wanted is None or s['id'] in wanted)
                 and (s['data_source'] == 'synthetic_fixture' or live_date)]
    groups = [g.strip().upper() for g in a.groups.split(',')]

    if a.base_url:
        import httpx
        client = httpx.Client(base_url=a.base_url, timeout=180, trust_env=False)
        api = Api(client)
        st, status, _ = api.call('GET', '/experiment/status')
        served = {x['sha256'] for x in status.get('snapshots', [])} if st == 200 else set()
        need = {x['sha256'] for x in snaps}
        if not need <= served:
            raise SystemExit('The API is not replaying the same snapshot files (sha256 mismatch or live mode). '
                             'Restart it with EVENT_SNAPSHOT_PATHS pointing at these files.')
    else:
        os.environ['EVENT_SNAPSHOT_PATHS'] = ','.join(str(f) for f in files)
        if a.llm_mode == 'fixture':
            os.environ['LLM_MODE'] = 'fixture'
        elif os.getenv('LLM_MODE', '').strip().lower() == 'fixture':
            raise SystemExit('LLM_MODE=fixture is set in the environment/.env; unset it or pass --llm-mode fixture.')
        from fastapi.testclient import TestClient
        from app.main import app
        api = Api(TestClient(app))

    from app.llm import fabrication_problems
    from experiments import evaluate
    _, llm_version, _ = api.call('GET', '/llm/version')
    _, exp_status, _ = api.call('GET', '/experiment/status')
    dry_run = a.llm_mode == 'fixture' or llm_version.get('provider') == 'fixture'

    run_id = datetime.now(NY).strftime('%Y%m%d_%H%M%S') + (f'_{a.label}' if a.label else '') + ('_DRYRUN' if dry_run else '')
    out = Path(a.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        'run_id': run_id, 'started_at': datetime.now(NY).isoformat(), 'dry_run_fixture_llm': dry_run,
        'mode': f'http:{a.base_url}' if a.base_url else 'in_process', 'git': git_info(),
        'llm': llm_version, 'event_data': exp_status,
        'scenarios_file': {'version': spec['version'], 'sha256': sha256(ROOT / 'experiments' / 'scenarios.json')},
        'code_sha256': {f: sha256(ROOT / f) for f in ('app/planner.py', 'app/llm.py', 'app/snapshot.py',
                                                      'experiments/evaluate.py', 'scripts/run_experiment.py')},
        'groups': groups, 'repeat': a.repeat, 'scenario_ids': [s['id'] for s in scenarios],
        'python': platform.python_version(),
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    if dry_run:
        print('DRY RUN: LLM output is labelled fixture data. Do not report these numbers.\n')

    runner = Runner(api, datasets, evaluate, fabrication_problems)
    records = []
    with open(out / 'runs.jsonl', 'w', encoding='utf-8') as f:
        for rep in range(1, a.repeat + 1):
            for s in scenarios:
                for g in groups:
                    rec = runner.run(s, g, rep)
                    f.write(json.dumps(rec, ensure_ascii=False) + '\n'); f.flush()
                    records.append(rec)
                    row = summarize(rec)
                    print(f"[{rep}] {s['id']:<3} {g} {s['data_source'][:5]:<5} status={row['plan_status']!s:<6} "
                          f"n={row['selected_count']} time_ok={row['time_constraints_ok']} "
                          f"expect={row['expected_checks_passed']} parse={row['parse_accuracy']!s:<6} "
                          f"errors={row['errors'] or '-'}")

    rows = [summarize(r) for r in records]
    write_csv(out / 'summary.csv', rows)
    write_csv(out / 'parse_scores.csv', [
        {'scenario_id': r['scenario_id'], 'repeat': r['repeat'], 'step': x['step'], 'field': k,
         'correct': v['correct'], 'got': json.dumps(v['got'], ensure_ascii=False),
         'gold': json.dumps(v['gold'], ensure_ascii=False)}
        for r in records for x in r['steps'] if x.get('score') for k, v in x['score']['fields'].items()])
    write_csv(out / 'manual_review.csv', [
        {'scenario_id': r['scenario_id'], 'data_source': r['data_source'], 'repeat': r['repeat'], 'step': x['step'],
         'kind': st['kind'], 'event_id': st['event_id'] or '', 'statement': st['text'],
         'auto_flags': '; '.join(st['auto_flags']), 'reviewer': '', 'verdict (supported/unsupported/unclear)': '',
         'note': ''}
        for r in records for x in r['steps'] if x['endpoint'] == '/llm/explanations' and x['http'] == 200
        for st in x['statements']])
    by = {(r['scenario_id'], r['repeat'], r['group']): r for r in rows}
    write_csv(out / 'comparison.csv', [
        {'scenario_id': sid, 'repeat': rep, 'data_source': ra['data_source'],
         'A_status': ra['plan_status'], 'B_status': by[(sid, rep, 'B')]['plan_status'],
         'same_itinerary': ra['selected_ids'] == by[(sid, rep, 'B')]['selected_ids'],
         'A_ids': ra['selected_ids'], 'B_ids': by[(sid, rep, 'B')]['selected_ids'],
         'B_parse_accuracy': by[(sid, rep, 'B')]['parse_accuracy'],
         'B_parse_wrong_fields': by[(sid, rep, 'B')]['parse_wrong_fields']}
        for (sid, rep, g), ra in by.items() if g == 'A' and (sid, rep, 'B') in by])

    print(f'\nSaved to {out}')
    for src in ('live_snapshot', 'synthetic_fixture'):
        sub = [r for r in rows if r['data_source'] == src]
        if not sub:
            continue
        b = [r for r in sub if r['group'] == 'B']
        acc = [r['parse_accuracy'] for r in b if isinstance(r['parse_accuracy'], float)]
        print(f"\n[{src}] runs={len(sub)} time_ok={sum(r['time_constraints_ok'] for r in sub)}/{len(sub)} "
              f"ids_ok={sum(r['ids_from_input_ok'] for r in sub)}/{len(sub)}"
              + (f" | B parse accuracy mean={sum(acc) / len(acc):.2f}" if acc else '')
              + (f" | B auto-flagged statements={sum(r['auto_flagged_statements'] or 0 for r in b)}" if b else ''))


if __name__ == '__main__':
    main()
