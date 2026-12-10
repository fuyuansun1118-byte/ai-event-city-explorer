"""Blind preference-parsing evaluation on the frozen test set (experiments/blind_preferences, v1.0).

Run one code version (each in its own git worktree, so v1 and v2 use their own app/llm.py):
    python scripts/blind_eval.py run --ref 229b427 --label v1
    python scripts/blind_eval.py run --ref d5699b0 --label v2
Score and compare (writes public, sanitized results):
    python scripts/blind_eval.py score --runs evaluation/private/blind/<v1 run> evaluation/private/blind/<v2 run>

Only `request` is sent to POST /llm/preferences; gold answers and notes stay on the scoring side.
The run refuses to start if cases.json or README.md no longer match SHA256SUMS, or if they are not
committed (so the freeze time is provable). Raw responses go to evaluation/private/blind/ (git-ignored).
Scoring follows experiments/blind_preferences/README.md (7 items, whole-question pass, paired table,
old-rule continuity metric). Items needing human judgement (required_question_intent) are reported as
pending until a reviewer's verdict is supplied with --intent-review.
"""
import argparse
import csv
import hashlib
import json
import os
import statistics
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BLIND = ROOT / 'experiments' / 'blind_preferences'
PRIVATE = ROOT / 'evaluation' / 'private' / 'blind'
NY = ZoneInfo('America/New_York')
ITEMS = ('preferred_categories', 'keywords', 'preferred_time_period', 'pace', 'max_events',
         'asked_clarification', 'clarification_topic')


def sh(*cmd, cwd=ROOT):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def check_frozen():
    sums = {}
    for line in (BLIND / 'SHA256SUMS').read_text(encoding='utf-8').splitlines():
        if line.strip():
            h, name = line.split(maxsplit=1)
            sums[name.strip()] = h
    for name, h in sums.items():
        if sha256(BLIND / name) != h:
            raise SystemExit(f'{name} does not match SHA256SUMS: the frozen test set was modified.')
    tracked = sh('git', 'ls-files', str(BLIND.relative_to(ROOT))).split()
    dirty = sh('git', 'status', '--porcelain', '--', str(BLIND.relative_to(ROOT)))
    if len(tracked) < 3 or dirty:
        raise SystemExit('Commit experiments/blind_preferences/ before running, so the freeze time is recorded in git.')
    commit = sh('git', 'log', '-1', '--format=%H %cI', '--', str(BLIND.relative_to(ROOT)))
    return sums, commit


def env_from_dotenv():
    env = dict(os.environ)
    p = ROOT / '.env'
    if p.exists():
        for line in p.read_text(encoding='utf-8').splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k, _, v = line.partition('=')
                env.setdefault(k.strip(), v.strip())  # real environment wins, like python-dotenv
    return env


CHILD = r'''
import json, sys, time
sys.path.insert(0, sys.argv[1])
from fastapi.testclient import TestClient
from app.main import app
c = TestClient(app)
print(json.dumps({"version": c.get("/llm/version").json()}), flush=True)
for line in sys.stdin:
    case = json.loads(line)
    t0 = time.perf_counter()
    try:
        r = c.post("/llm/preferences", json=case["request"])
        status, body = r.status_code, r.json()
    except Exception as exc:
        status, body = None, {"error": {"code": type(exc).__name__}}
    print(json.dumps({"id": case["id"], "http": status, "latency_ms": round((time.perf_counter() - t0) * 1000),
                      "response": body}, ensure_ascii=False), flush=True)
'''


def run(a):
    sums, frozen_commit = check_frozen()
    cases = json.loads((BLIND / 'cases.json').read_text(encoding='utf-8'))['cases']
    commit = sh('git', 'rev-parse', a.ref)
    wt = PRIVATE / 'worktrees' / f'{a.label}_{commit[:7]}'
    if not wt.exists():
        wt.parent.mkdir(parents=True, exist_ok=True)
        sh('git', 'worktree', 'add', '--detach', str(wt), commit)
    if sh('git', 'rev-parse', 'HEAD', cwd=wt) != commit or sh('git', 'status', '--porcelain', cwd=wt):
        raise SystemExit(f'Worktree {wt} is not a clean checkout of {commit}.')
    env = env_from_dotenv()
    if a.llm_mode == 'fixture':
        env['LLM_MODE'] = 'fixture'
    elif env.get('LLM_MODE', '').strip().lower() == 'fixture':
        raise SystemExit('LLM_MODE=fixture is set; unset it for a real run (or pass --llm-mode fixture for a dry run).')
    run_id = datetime.now(NY).strftime('%Y%m%d_%H%M%S') + f'_{a.label}' + ('_DRYRUN' if a.llm_mode == 'fixture' else '')
    out = PRIVATE / run_id
    out.mkdir(parents=True)
    env['LLM_USAGE_LOG'] = str(ROOT / 'logs' / 'llm_usage.jsonl')
    proc = subprocess.Popen([sys.executable, '-c', CHILD, str(wt)], cwd=wt, env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    version = json.loads(proc.stdout.readline())['version']
    started = datetime.now(timezone.utc).isoformat()
    with open(out / 'responses.jsonl', 'w', encoding='utf-8') as f:
        for case in cases:
            proc.stdin.write(json.dumps({'id': case['id'], 'request': case['request']}, ensure_ascii=False) + '\n')
            proc.stdin.flush()
            rec = json.loads(proc.stdout.readline())
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
            llm = (rec['response'] or {}).get('llm') or {}
            print(f"{rec['id']:<4} HTTP {rec['http']}  {rec['latency_ms']:>5} ms  attempts={llm.get('attempts')}  "
                  f"{llm.get('model', '')}  {'' if rec['http'] == 200 else (rec['response'] or {}).get('error')}")
    proc.stdin.close()
    proc.wait(timeout=60)
    manifest = {'run_id': run_id, 'label': a.label, 'started_at_utc': started,
                'finished_at_utc': datetime.now(timezone.utc).isoformat(),
                'code_ref': a.ref, 'code_commit': commit, 'evaluator_commit': sh('git', 'rev-parse', 'HEAD'),
                'evaluator_sha256': sha256(__file__), 'llm_version': version,
                'dry_run_fixture_llm': a.llm_mode == 'fixture' or version.get('provider') == 'fixture',
                'test_set': {'version': '1.0', 'sha256': sums, 'frozen_commit': frozen_commit, 'cases': len(cases)},
                'python': sys.version.split()[0]}
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'\nSaved {out.relative_to(ROOT)}')


# ------------------------------------------------------------------ scoring (README v1.0)

def norm(k):
    return ' '.join(str(k).split()).casefold()


def score_case(case, rec, intent_review):
    g, req = case['gold'], case['request']
    res = {'id': case['id'], 'group': case['group'], 'http': rec['http'], 'latency_ms': rec['latency_ms']}
    body = rec['response'] if rec['http'] == 200 and isinstance(rec['response'], dict) else None
    try:
        p, defaults = body['preferences'], set(body.get('defaults_applied') or [])
        questions = body['clarification_questions']
        kws = list(dict.fromkeys(norm(k) for k in p['keywords'] if norm(k)))
        topics = {q['topic'] for q in questions}
        ok = {}
        gc = g['preferred_categories']
        ok['preferred_categories'] = ('preferred_categories' in defaults) if not gc else \
            (set(p['preferred_categories']) == set(gc) and 'preferred_categories' not in defaults)
        groups = [{norm(x) for x in grp} for grp in g['keyword_groups']]
        ok['keywords'] = (not kws) if not groups else \
            (all(grp & set(kws) for grp in groups) and all(any(k in grp for grp in groups) for k in kws))
        ok['preferred_time_period'] = p['preferred_time_period'] in ([g['preferred_time_period']] +
                                                                     (g.get('preferred_time_period_alternatives') or []))
        ok['pace'] = ('pace' in defaults) if g['pace'] is None else (p['pace'] == g['pace'] and 'pace' not in defaults)
        ok['max_events'] = body.get('max_events') == g['max_events']
        tg = [set(x) for x in g['required_question_topic_groups']]
        ok['asked_clarification'] = (len(questions) == 0) if not tg else (len(questions) >= 1)
        topic_ok = (not topics) if not tg else (all(grp & topics for grp in tg) and all(any(t in grp for grp in tg)
                                                                                      for t in topics))
        pending = False
        if g.get('required_question_intent') and topic_ok:
            verdict = intent_review.get(case['id'])
            pending = verdict is None
            topic_ok = verdict is True
        ok['clarification_topic'] = topic_ok
        c_req, c_res = req['constraints'], body['constraints']
        keys = ('date', 'city', 'timezone', 'available_start', 'available_end', 'strict_budget')
        constraints_ok = all(c_req.get(k) == c_res.get(k) for k in keys) and \
            (c_req.get('ticket_budget_usd') is None) == (c_res.get('ticket_budget_usd') is None) and \
            (c_req.get('ticket_budget_usd') is None or float(c_req['ticket_budget_usd']) == float(c_res['ticket_budget_usd']))
        confirm_ok = body.get('requires_confirmation') is True
        # Old (continuity) rule: keywords exact set of each group's first item; topic = any hit.
        old_kw = set(kws) == {norm(grp[0]) for grp in g['keyword_groups']}
        old_topic = (not topics) if not tg else bool(topics & set().union(*tg))
        old = {**ok, 'keywords': old_kw, 'clarification_topic': old_topic}
        llm = body.get('llm') or {}
        res.update({f'{k}_ok': v for k, v in ok.items()})
        res.update(constraints_ok=constraints_ok, requires_confirmation_ok=confirm_ok,
                   intent_review_pending=pending,
                   passed=all(ok.values()) and constraints_ok and confirm_ok,
                   passed_old_rule=all(old.values()) and constraints_ok and confirm_ok,
                   attempts=llm.get('attempts'), model=llm.get('model'),
                   input_tokens=(llm.get('usage') or {}).get('input_tokens', 0),
                   output_tokens=(llm.get('usage') or {}).get('output_tokens', 0),
                   got_keywords=json.dumps(kws, ensure_ascii=False),
                   got_period=p['preferred_time_period'], got_pace=None if 'pace' in defaults else p['pace'],
                   got_max_events=body.get('max_events'), got_topics=' '.join(sorted(topics)), error='')
    except (KeyError, TypeError):
        res.update({f'{k}_ok': False for k in ITEMS})
        res.update(constraints_ok=False, requires_confirmation_ok=False, intent_review_pending=False, passed=False,
                   passed_old_rule=False, attempts=None, model=None, input_tokens=0, output_tokens=0,
                   got_keywords='', got_period='', got_pace='', got_max_events='', got_topics='',
                   error=((rec.get('response') or {}).get('error') or {}).get('code', f"http_{rec['http']}")
                   if isinstance(rec.get('response'), dict) else f"http_{rec['http']}")
    return res


def summarize(rows, cases):
    by_id = {c['id']: c for c in cases}
    out = {}
    for name, sel in (('all', lambda r: True), ('structured', lambda r: r['group'] == 'structured'),
                      ('free_form', lambda r: r['group'] == 'free_form')):
        rs = [r for r in rows if sel(r)]
        out[name] = {'n': len(rs), 'passed': sum(r['passed'] for r in rs),
                     'passed_old_rule': sum(r['passed_old_rule'] for r in rs),
                     'fields': {k: sum(r[f'{k}_ok'] for r in rs) for k in ITEMS}}
    kw_rows = [r for r in rows if by_id[r['id']]['gold']['keyword_groups']]
    clar = [r for r in rows if by_id[r['id']]['gold']['required_question_topic_groups']]
    noclar = [r for r in rows if not by_id[r['id']]['gold']['required_question_topic_groups']]
    lat = [r['latency_ms'] for r in rows if r['http'] == 200]
    out['nonempty_keyword_accuracy'] = [sum(r['keywords_ok'] for r in kw_rows), len(kw_rows)]
    out['clarification_hit'] = [sum(r['asked_clarification_ok'] and r['clarification_topic_ok'] for r in clar), len(clar)]
    out['false_clarification'] = [sum(not r['asked_clarification_ok'] for r in noclar), len(noclar)]
    out['constraint_failures'] = sum(not r['constraints_ok'] for r in rows)
    out['confirmation_flag_failures'] = sum(not r['requires_confirmation_ok'] for r in rows)
    out['intent_review_pending'] = [r['id'] for r in rows if r['intent_review_pending']]
    out['requests'] = {'n': len(rows), 'http_200': sum(r['http'] == 200 for r in rows),
                       'errors': dict(Counter(r['error'] for r in rows if r['error'])),
                       'model_attempts': sum(r['attempts'] or 0 for r in rows),
                       'retries': sum(max((r['attempts'] or 0) - 1, 0) for r in rows),
                       'models': sorted({r['model'] for r in rows if r['model']}),
                       'latency_ms_median': statistics.median(lat) if lat else None,
                       'input_tokens': sum(r['input_tokens'] for r in rows),
                       'output_tokens': sum(r['output_tokens'] for r in rows)}
    return out


def score(a):
    cases = json.loads((BLIND / 'cases.json').read_text(encoding='utf-8'))['cases']
    intent = json.loads(Path(a.intent_review).read_text(encoding='utf-8')) if a.intent_review else {}
    labelled, manifests = {}, {}
    for d in a.runs:
        d = Path(d)
        m = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
        if m['dry_run_fixture_llm'] and not a.allow_dry_run:
            raise SystemExit(f'{d.name} is a fixture dry run; refusing to report it.')
        recs = {r['id']: r for r in (json.loads(x) for x in (d / 'responses.jsonl').read_text(encoding='utf-8').splitlines())}
        missing = [c['id'] for c in cases if c['id'] not in recs]
        if missing:
            raise SystemExit(f'{d.name} is missing cases: {missing[:5]}')
        labelled[m['label']] = [score_case(c, recs[c['id']], intent) for c in cases]
        manifests[m['label']] = m
    if len({json.dumps(m['test_set']['sha256'], sort_keys=True) for m in manifests.values()}) != 1:
        raise SystemExit('The runs used different versions of the test set.')
    name = 'blind_' + '_vs_'.join(f"{l}-{manifests[l]['run_id']}" for l in labelled)
    out = ROOT / 'evaluation' / 'results' / name
    out.mkdir(parents=True, exist_ok=True)
    metrics = {'test_set': next(iter(manifests.values()))['test_set'],
               'scoring': 'experiments/blind_preferences/README.md v1.0',
               'runs': {l: {k: manifests[l][k] for k in ('run_id', 'code_ref', 'code_commit', 'started_at_utc',
                                                          'evaluator_commit', 'dry_run_fixture_llm')}
                        | {'model_configured': manifests[l]['llm_version'].get('configured_model'),
                           'prompt_versions': manifests[l]['llm_version'].get('prompt_versions')}
                        for l in labelled},
               'results': {l: summarize(rows, cases) for l, rows in labelled.items()}}
    labels = list(labelled)
    if len(labels) == 2:
        x, y = labels
        px = {r['id']: r['passed'] for r in labelled[x]}
        py = {r['id']: r['passed'] for r in labelled[y]}
        paired = {}
        for grp in ('all', 'structured', 'free_form'):
            ids = [c['id'] for c in cases if grp == 'all' or c['group'] == grp]
            paired[grp] = {'both_pass': sum(px[i] and py[i] for i in ids), f'only_{x}': sum(px[i] and not py[i] for i in ids),
                           f'only_{y}': sum(py[i] and not px[i] for i in ids), 'both_fail': sum(not px[i] and not py[i] for i in ids)}
        metrics['paired_whole_question'] = paired
    for l, rows in labelled.items():
        with open(out / f'scores_{l}.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
    (out / 'metrics.json').write_text(json.dumps(metrics, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for l in labels:
        r = metrics['results'][l]
        print(f"[{l}] pass all {r['all']['passed']}/70  structured {r['structured']['passed']}/50  "
              f"free {r['free_form']['passed']}/20  | old rule {r['all']['passed_old_rule']}/70")
        print('     fields:', {k: f'{v}/70' for k, v in r['all']['fields'].items()})
        print(f"     nonempty keywords {r['nonempty_keyword_accuracy']}, clarification hit {r['clarification_hit']}, "
              f"false clarification {r['false_clarification']}, constraint failures {r['constraint_failures']}, "
              f"confirmation failures {r['confirmation_flag_failures']}, pending intent review {r['intent_review_pending']}")
        print('     requests', r['requests'])
    if 'paired_whole_question' in metrics:
        print('paired:', metrics['paired_whole_question'])
    print(f'\nWrote {out.relative_to(ROOT)}')


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest='cmd', required=True)
    r = sp.add_parser('run')
    r.add_argument('--ref', required=True, help='git commit/branch of the code version to test')
    r.add_argument('--label', required=True)
    r.add_argument('--llm-mode', choices=['real', 'fixture'], default='real')
    s = sp.add_parser('score')
    s.add_argument('--runs', nargs='+', required=True)
    s.add_argument('--intent-review', help='JSON {"F14": true|false} with the human verdicts for intent items')
    s.add_argument('--allow-dry-run', action='store_true')
    a = p.parse_args()
    run(a) if a.cmd == 'run' else score(a)


if __name__ == '__main__':
    main()
