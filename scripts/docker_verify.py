"""Verify the API running in Docker and write a sanitized record (safe to commit).

Step 1 - normal mode (what a grader runs):
    docker compose up --build -d
    python scripts/docker_verify.py --mode live
  Checks /health, /config/status, /llm/version, /events (PredictHQ), /plan, /llm/preferences,
  /llm/explanations and the Streamlit UI on :8501. Costs two small LLM calls.

Step 2 - experiment mode, reproduce the formal group-A results inside Docker (no LLM, free):
    EVENT_SNAPSHOT_FILE=<snapshot file name> docker compose -f compose.yaml -f compose.experiment.yaml up --build -d
    python scripts/run_experiment.py --snapshot evaluation/private/snapshots/<file> --base-url http://localhost:8000 --groups A --label docker_A
    python scripts/docker_verify.py --mode compare --docker-run latest --formal-run evaluation/private/runs/<formal run>

Public deployment (e.g. Render), no Docker on this machine needed:
    python scripts/docker_verify.py --mode live --base-url https://<your-service>.onrender.com --remote \
        --origin https://<your-app>.lovable.app
  Also checks /deploy/status (deployed commit, live data, rate limits) and the CORS answer for --origin.
  If the server requires a token, put it in the environment as VERIFY_API_KEY (never on the command line).
  Written to evaluation/deployment_verification.json.

Results are merged into evaluation/docker_verification.json: status codes, timings, counts, docker/image
versions. No keys, model text, event titles or IDs are written.
"""
import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import os

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'evaluation' / 'docker_verification.json'
NY = ZoneInfo('America/New_York')


def sh(*cmd):
    try:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def docker_info():
    images = sh('docker', 'compose', 'images', '--format', 'json')
    try:
        imgs = [{k: i.get(k) for k in ('ContainerName', 'Repository', 'Tag', 'ID')} for i in json.loads(images or '[]')]
    except json.JSONDecodeError:
        imgs = images
    ps = sh('docker', 'compose', 'ps', '--format', 'json')
    try:
        parsed = json.loads(ps) if ps and ps.startswith('[') else [json.loads(x) for x in (ps or '').splitlines()]
        services = [{k: c.get(k) for k in ('Service', 'State', 'Status', 'Publishers')} for c in parsed]
    except json.JSONDecodeError:
        services = ps
    return {'docker_version': sh('docker', 'version', '--format', '{{.Server.Version}}'),
            'compose_version': sh('docker', 'compose', 'version', '--short'),
            'host': f'{platform.system()} {platform.machine()}', 'images': imgs, 'services': services,
            'git_commit': sh('git', 'rev-parse', 'HEAD'),
            'git_dirty': bool(sh('git', 'status', '--porcelain', '--untracked-files=no'))}


def save(section, data, out=None):
    out = out or OUT
    doc = json.loads(out.read_text(encoding='utf-8')) if out.exists() else {}
    doc['note'] = ('Sanitized Docker verification: HTTP status, timings, counts and versions only. '
                   'No keys, model text, event titles or IDs.')
    doc[section] = data
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'\nSaved section "{section}" to {out.relative_to(ROOT)}')


def live(base, ui, date, remote=False, origin=None):
    headers = {'X-API-Key': os.environ['VERIFY_API_KEY']} if os.getenv('VERIFY_API_KEY') else {}
    c = httpx.Client(base_url=base, timeout=180, trust_env=remote, headers=headers)
    steps, ok = [], True

    # Containers (and a sleeping free Render instance) need a moment before they accept requests.
    deadline = time.monotonic() + (120 if remote else 60)
    while True:
        try:
            if c.get('/health').status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            print('API did not become ready in time; checking anyway.')
            break
        print('Waiting for the API to start ...')
        time.sleep(3)
    if not remote:
        ui_deadline = time.monotonic() + 60
        while time.monotonic() < ui_deadline:
            try:
                if httpx.get(ui, timeout=5, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(3)

    def call(name, method, path, body=None, check=None):
        nonlocal ok
        t0 = time.perf_counter()
        try:
            r = c.request(method, path, json=body) if body is not None else c.request(method, path)
            data = r.json() if 'json' in r.headers.get('content-type', '') else {}
            status = r.status_code
        except httpx.HTTPError as exc:
            data, status = {}, f'connection error: {type(exc).__name__}'
        ms = round((time.perf_counter() - t0) * 1000)
        passed = status == 200 and (check(data) if check else True)
        ok = ok and passed
        steps.append({'step': name, 'endpoint': path, 'http': status, 'passed': passed, 'latency_ms': ms})
        print(f"{'PASS' if passed else 'FAIL'}  {method} {path:<22} HTTP {status}  {ms} ms")
        return data if status == 200 else None

    call('health', 'GET', '/health', check=lambda d: d.get('status') == 'ok')
    dep = None
    if remote:
        dep = call('deploy_status', 'GET', '/deploy/status',
                   check=lambda d: d.get('llm_mode') == 'openai' and d.get('event_source') == 'live_predicthq'
                   and d.get('rate_limit_enabled') is True)
        if origin:
            t0 = time.perf_counter()
            try:
                r = c.options('/llm/preferences', headers={'Origin': origin, 'Access-Control-Request-Method': 'POST',
                                                           'Access-Control-Request-Headers': 'content-type'})
                cors_ok = r.status_code == 200 and r.headers.get('access-control-allow-origin') == origin
                status = r.status_code
            except httpx.HTTPError as exc:
                cors_ok, status = False, f'connection error: {type(exc).__name__}'
            ok = ok and cors_ok
            steps.append({'step': 'cors_preflight', 'endpoint': '/llm/preferences', 'origin': origin, 'http': status,
                          'passed': cors_ok, 'latency_ms': round((time.perf_counter() - t0) * 1000)})
            print(f"{'PASS' if cors_ok else 'FAIL'}  OPTIONS /llm/preferences (CORS for {origin})  HTTP {status}")
    cfg = call('config', 'GET', '/config/status',
               check=lambda d: d.get('predicthq_configured') and d.get('openai_configured') and d.get('llm_mode') == 'openai')
    ver = call('llm_version', 'GET', '/llm/version', check=lambda d: d.get('provider') == 'openai')
    ev = call('events', 'GET', f'/events?date={date}&category=concerts&limit=10',
              check=lambda d: d.get('returned_count', 0) > 0)
    constraints = {'city': 'New York', 'date': date, 'timezone': 'America/New_York', 'available_start': '17:00',
                   'available_end': '23:30', 'ticket_budget_usd': None, 'strict_budget': False}
    pref = call('llm_preferences', 'POST', '/llm/preferences',
                {'user_text': '晚上想听音乐会，安排轻松一点', 'constraints': constraints},
                check=lambda d: d['llm']['source'] == 'openai' and d['constraints'] == constraints)
    plan = None
    if pref:
        plan = call('plan', 'POST', '/plan', {'constraints': constraints, 'preferences': pref['preferences'],
                                              'allow_estimated_durations': True, 'max_events': 3},
                    check=lambda d: d['validated_itinerary']['time_constraints_passed'])
    if plan and plan['status'] == 'ok':
        ids = set(plan['validated_itinerary']['event_ids'])
        call('llm_explanations', 'POST', '/llm/explanations', plan['llm_context'],
             check=lambda d: d['llm']['source'] == 'openai' and {x['event_id'] for x in d['event_explanations']} == ids)
    elif plan:
        steps.append({'step': 'llm_explanations', 'skipped': 'plan empty for this date; try another --date'})
        ok = False
    if remote:
        ui = None
    try:
        if ui is None:
            raise LookupError
        t0 = time.perf_counter()
        r = httpx.get(ui, timeout=30, trust_env=False)
        ui_ok = r.status_code == 200
        steps.append({'step': 'streamlit_ui', 'endpoint': ui, 'http': r.status_code, 'passed': ui_ok,
                      'latency_ms': round((time.perf_counter() - t0) * 1000)})
        print(f"{'PASS' if ui_ok else 'FAIL'}  GET {ui:<26} HTTP {r.status_code}")
    except LookupError:
        ui_ok = True  # remote API check: the Streamlit UI is not part of the deployment
    except httpx.HTTPError as exc:
        ui_ok = False
        steps.append({'step': 'streamlit_ui', 'endpoint': ui, 'http': f'connection error: {type(exc).__name__}',
                      'passed': False})
        print(f'FAIL  GET {ui}  connection error')
    ok = ok and ui_ok
    record = {
        'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'base_url': base, 'event_date': date,
        'steps': steps,
        'counts': {'events_returned': (ev or {}).get('returned_count'),
                   'plan_status': (plan or {}).get('status'),
                   'plan_selected': len((plan or {}).get('validated_itinerary', {}).get('event_ids', []))},
        'model_returned': (pref or {}).get('llm', {}).get('model'),
        'prompt_versions': (ver or {}).get('prompt_versions'),
        'postprocess_version': (ver or {}).get('postprocess_version'),
        'passed': ok}
    if remote:
        keep = ('commit', 'event_source', 'llm_mode', 'cors_allow_origins', 'cors_allow_origin_regex',
                'rate_limit_enabled', 'rate_limits_per_minute', 'llm_daily_request_limit', 'access_token_required')
        record['deployment'] = {k: (dep or {}).get(k) for k in keep}
        save('public_deployment', record, ROOT / 'evaluation' / 'deployment_verification.json')
    else:
        record['docker'] = docker_info()
        save('live_mode', record)
    print(f'\nALL PASSED: {ok}')
    return 0 if ok else 1


def compare(docker_run, formal_run):
    def load(d):
        d = Path(d)
        m = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
        recs = {(r['scenario_id'], r['group']): r for r in
                (json.loads(x) for x in (d / 'runs.jsonl').read_text(encoding='utf-8').splitlines())}
        return m, recs

    dm, dr = load(docker_run)
    fm, fr = load(formal_run)
    if not dm['mode'].startswith('http'):
        raise SystemExit('The --docker-run was not executed against an HTTP API (use --base-url).')
    same_data = {s['sha256'] for s in dm['event_data']['snapshots']} == {s['sha256'] for s in fm['event_data']['snapshots']}
    rows, ok = [], same_data
    for key, d in sorted(dr.items()):
        f = fr.get(key)
        dp = [s for s in d['steps'] if s['endpoint'] == '/plan']
        fp = [s for s in f['steps'] if s['endpoint'] == '/plan'] if f else []
        same = bool(f) and [(s.get('status'), s.get('selected_ids'), s.get('budget_status')) for s in dp] == \
            [(s.get('status'), s.get('selected_ids'), s.get('budget_status')) for s in fp]
        verified = all(s.get('verify', {}).get('time_constraints_ok') and s.get('verify', {}).get('ids_from_input_ok')
                       for s in dp if s.get('http') == 200)
        all_http_ok = all(s.get('http') == 200 for s in dp)
        ok = ok and same and verified and all_http_ok
        rows.append({'scenario_id': key[0], 'group': key[1], 'plan_calls': len(dp), 'all_http_200': all_http_ok,
                     'identical_to_formal_run': same, 'constraints_and_ids_ok': verified})
    n_same = sum(r['identical_to_formal_run'] for r in rows)
    print(f'Same snapshot hashes: {same_data}; identical plans: {n_same}/{len(rows)}; '
          f'all checks passed: {ok}')
    save('experiment_mode_reproduction', {
        'checked_at_utc': datetime.now(timezone.utc).isoformat(),
        'docker_run_id': dm['run_id'], 'docker_run_mode': dm['mode'], 'docker_run_git': dm['git'],
        'formal_run_id': fm['run_id'], 'formal_run_git': fm['git'], 'same_snapshot_hashes': same_data,
        'groups_compared': sorted({r['group'] for r in rows}), 'method_runs_compared': len(rows),
        'identical_plans': n_same, 'docker': docker_info(), 'per_case': rows, 'passed': ok,
        'note': 'Group A only (deterministic, no LLM), so no paid calls were repeated.'})
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['live', 'compare'], required=True)
    p.add_argument('--base-url', default='http://localhost:8000')
    p.add_argument('--ui-url', default='http://localhost:8501')
    p.add_argument('--remote', action='store_true', help='check a public deployment instead of local Docker')
    p.add_argument('--origin', help='frontend origin whose CORS answer should be checked (with --remote)')
    p.add_argument('--date', default=(datetime.now(NY).date() + timedelta(days=2)).isoformat())
    p.add_argument('--docker-run')
    p.add_argument('--formal-run')
    a = p.parse_args()
    if a.mode == 'live':
        return live(a.base_url.rstrip('/'), a.ui_url, a.date, remote=a.remote, origin=a.origin)
    if not (a.docker_run and a.formal_run):
        raise SystemExit('--docker-run and --formal-run are required for --mode compare')
    if a.docker_run == 'latest':
        runs = sorted((ROOT / 'evaluation' / 'private' / 'runs').glob('*_docker_A'))
        if not runs:
            raise SystemExit('No evaluation/private/runs/*_docker_A directory found; run step 2 first.')
        a.docker_run = str(runs[-1])
        print('Using Docker run:', runs[-1].name)
    return compare(a.docker_run, a.formal_run)


if __name__ == '__main__':
    sys.exit(main())
