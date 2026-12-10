"""Turn one private experiment run into public, sanitized result files.

    python scripts/export_results.py evaluation/private/runs/<run_id> \
        --input-price 0.40 --output-price 1.60 --price-source "<url>" --price-checked 2026-12-09

Reads (private, never published): runs.jsonl, manifest.json, the replayed snapshot files, and the
token log lines that fall inside the run window. Writes (public):
  evaluation/results/<run_id>/cases.csv        one row per scenario x group (no event titles/IDs)
  evaluation/results/<run_id>/parse_scores.csv one row per scored parse field (group B)
  evaluation/results/<run_id>/llm_calls.csv    one row per LLM endpoint call (group B)
  evaluation/results/<run_id>/metrics.json     aggregates, each recomputable from the CSVs above
  evaluation/results/<run_id>/run_manifest.json code version, model, prompts, environment, snapshot identity
  evaluation/run_manifest.json                 same, only with --primary (the run behind the headline numbers)
  evaluation/figures/<run_id>/*.png            only if matplotlib is installed

Real PredictHQ event titles, descriptions, venues and IDs are not written; live itineraries are
compared through counts and equality flags only. Fixture (dry-run) runs are refused.
"""
import argparse
import csv
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.llm import fabrication_problems  # noqa: E402
from app.snapshot import load_snapshot  # noqa: E402

PRICE_WARN = ('ticket price is unknown', '票价未知')


class C:  # attribute view for fabrication_problems
    def __init__(self, d):
        self.available_start, self.available_end = d['available_start'], d['available_end']
        self.ticket_budget_usd = d.get('ticket_budget_usd')


def strip_ids(violations):
    return sorted({v.split(':')[0] for v in violations})


def pct(n, d):
    return round(100 * n / d, 1) if d else None


def load(run_dir):
    run_dir = Path(run_dir)
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('dry_run_fixture_llm') or manifest['llm'].get('provider') != 'openai':
        raise SystemExit('Refusing to export a fixture/dry run.')
    records = [json.loads(line) for line in (run_dir / 'runs.jsonl').read_text(encoding='utf-8').splitlines()]
    datasets = {}
    for snap in manifest['event_data']['snapshots']:
        path = Path(snap['path'])
        path = path if path.is_absolute() else ROOT / path
        if not path.exists():  # run on another machine: find the same file by name, then verify the hash
            name = path.name
            path = next((d / name for d in (ROOT / 'experiments' / 'fixtures', ROOT / 'evaluation' / 'private' / 'snapshots')
                         if (d / name).exists()), path)
        s = load_snapshot(path)
        if s['sha256'] != snap['sha256']:
            raise SystemExit(f'Snapshot hash mismatch for {path}')
        datasets[s['meta']['date']] = {e['id']: e for e in s['events']}
    return manifest, records, datasets


def case_rows(records, datasets):
    rows, calls, parse_rows = [], [], []
    a_ids = {(r['scenario_id'], r['repeat']): [s for s in r['steps'] if s['endpoint'] == '/plan'][0].get('selected_ids')
             for r in records if r['group'] == 'A' and any(s['endpoint'] == '/plan' for s in r['steps'])}
    for r in records:
        steps = r['steps']
        plans = [s for s in steps if s['endpoint'] == '/plan']
        first = plans[0] if plans else {}
        date = first.get('request', {}).get('constraints', {}).get('date')
        dataset = datasets.get(date, {})
        parse = next((s for s in steps if s['step'] == 'parse'), None)
        expl = [s for s in steps if s['endpoint'] == '/llm/explanations']
        llm = [s for s in steps if s.get('llm')]
        checks = [v for v in (r.get('expect') or {}).values() if v is not None]
        rev = ((r.get('revise') or {}).get('expect') or {})
        rev_checks = [v for v in rev.values() if v is not None]

        price_ok = claims = statements = flagged = None
        if expl:
            price_ok, claims, statements, flagged = True, 0, 0, 0
            for s, p in zip([s for s in steps if s['endpoint'] == '/llm/explanations'],
                            [p for p in plans if p.get('status') == 'ok'][:len(expl)]):
                if s['http'] != 200:
                    continue
                sel = [dataset[i] for i in p['selected_ids'] if i in dataset]
                unknown = [e for e in sel if e.get('price') is None or e.get('price_status') != 'verified']
                warns = s['response']['warnings']
                n_warn = sum(any(w_ in w for w_ in PRICE_WARN) for w in warns)
                price_ok = price_ok and n_warn >= len(unknown)
                c = C(p['request']['constraints'])
                for st in s['statements']:
                    statements += 1
                    probs = fabrication_problems(st['text'], sel, c)
                    flagged += bool(probs)
                    claims += sum('price' in x for x in probs)

        row = {
            'scenario_id': r['scenario_id'], 'type': r['type'], 'data_source': r['data_source'], 'group': r['group'],
            'repeat': r['repeat'], 'plan_http': first.get('http'), 'plan_status': first.get('status'),
            'selected_count': len(first.get('selected_ids') or []),
            'same_itinerary_as_A': (first.get('selected_ids') == a_ids.get((r['scenario_id'], r['repeat'])))
            if r['group'] == 'B' and first else '',
            'time_constraints_ok': all(p.get('verify', {}).get('time_constraints_ok', False) for p in plans if p.get('http') == 200),
            'ids_from_input_ok': all(p.get('verify', {}).get('ids_from_input_ok', False) for p in plans if p.get('http') == 200),
            'violation_types': ' '.join(strip_ids(v for p in plans for v in p.get('verify', {}).get('violations', []))),
            'budget_status': first.get('budget_status'),
            'expected_checks_passed': sum(checks), 'expected_checks_total': len(checks),
            'revise_kind': (r.get('revise') or {}).get('kind', ''),
            'revise_checks_passed': sum(rev_checks) if r.get('revise') else '',
            'revise_checks_total': len(rev_checks) if r.get('revise') else '',
            'parse_fields_correct': parse['score']['correct'] if parse and parse.get('score') else '',
            'parse_fields_scored': parse['score']['scored'] if parse and parse.get('score') else '',
            'parse_wrong_fields': ' '.join(parse['score']['wrong_fields']) if parse and parse.get('score') else '',
            'constraints_unchanged': parse.get('constraints_unchanged', '') if parse else '',
            'requires_confirmation': parse.get('requires_confirmation', '') if parse else '',
            'clarification_topics': ' '.join((r.get('confirmation') or {}).get('asked_topics', [])),
            'explanation_called': bool(expl),
            'explanation_ids_ok': all(s.get('explanation_ids_ok') for s in expl if s['http'] == 200) if expl else '',
            'explanation_statements': statements if expl else '',
            'statements_flagged': flagged if expl else '',
            'unsupported_price_or_free_claims': claims if expl else '',
            'price_unknown_warnings_ok': price_ok if expl else '',
            'llm_calls': len(llm), 'llm_calls_ok': sum(s['http'] == 200 for s in llm),
            'llm_attempts': sum(s.get('attempts') or 0 for s in llm),
            'input_tokens': sum((s.get('usage') or {}).get('input_tokens', 0) for s in llm),
            'output_tokens': sum((s.get('usage') or {}).get('output_tokens', 0) for s in llm),
            'llm_latency_ms': round(sum(s['latency_ms'] for s in llm), 1),
            'plan_latency_ms': round(sum(s['latency_ms'] for s in plans), 1),
            'total_latency_ms': r['total_latency_ms'],
            'errors': ' '.join(s['error'] for s in steps if s.get('error')),
        }
        rows.append(row)
        for s in llm:
            u = s.get('usage') or {}
            calls.append({'scenario_id': r['scenario_id'], 'data_source': r['data_source'], 'repeat': r['repeat'],
                          'step': s['step'], 'endpoint': s['endpoint'], 'http': s['http'], 'ok': s['http'] == 200,
                          'error': s.get('error') or '', 'model': s.get('model') or '', 'attempts': s.get('attempts') or 0,
                          'latency_ms': s['latency_ms'], 'input_tokens': u.get('input_tokens', 0),
                          'output_tokens': u.get('output_tokens', 0), 'total_tokens': u.get('total_tokens', 0)})
        for s in steps:
            if s.get('score'):
                for k, v in s['score']['fields'].items():
                    parse_rows.append({'scenario_id': r['scenario_id'], 'data_source': r['data_source'],
                                       'repeat': r['repeat'], 'step': s['step'], 'field': k, 'correct': v['correct'],
                                       'got': json.dumps(v['got'], ensure_ascii=False),
                                       'gold': json.dumps(v['gold'], ensure_ascii=False)})
    return rows, calls, parse_rows


def metrics(rows, calls, parse_rows, usage_lines, price_in, price_out):
    """Every number here is recomputed from the three CSVs (see verify_traceability)."""
    out = {'definitions': {
        'parse_field_accuracy': 'correct scored fields / scored fields (group B parse steps); fields: categories '
                                '(set equality; unstated => planner default applied), keywords (case-insensitive set), '
                                'time period, pace (unstated => default applied), max_events, asked_clarification, '
                                'clarification_topic. Fields marked "*" in gold are not scored.',
        'case_parse_exact': 'a parse step counts as exact when every scored field is correct',
        'time_constraints_ok': 'independent re-check: every planned interval inside available hours, no overlap, '
                               'transfer buffer respected (incl. +30 min for relaxed pace)',
        'budget_status': 'verified / unknown / no_feasible; unknown is never counted as satisfied',
    }}
    by = defaultdict(list)
    for r in rows:
        by[(r['data_source'], r['group'])].append(r)
    groups = {}
    for (src, g), rs in sorted(by.items()):
        ok_plans = [r for r in rs if r['plan_http'] == 200]
        e = {
            'method_runs': len(rs), 'plan_requests_ok': len(ok_plans),
            'plan_status': dict(Counter(r['plan_status'] for r in rs)),
            'time_constraints_ok': sum(r['time_constraints_ok'] for r in ok_plans),
            'ids_from_input_ok': sum(r['ids_from_input_ok'] for r in ok_plans),
            'budget_status': dict(Counter(r['budget_status'] for r in rs)),
            'expected_checks': [sum(r['expected_checks_passed'] for r in rs), sum(r['expected_checks_total'] for r in rs)],
            'runs_all_expected_checks_passed': sum(r['expected_checks_passed'] == r['expected_checks_total'] for r in rs),
            'revise_checks': [sum(r['revise_checks_passed'] or 0 for r in rs), sum(r['revise_checks_total'] or 0 for r in rs)],
            'violation_types': dict(Counter(v for r in rs for v in r['violation_types'].split())),
        }
        if g == 'B':
            ex = [r for r in rs if r['explanation_called']]
            e.update({
                'constraints_unchanged': sum(r['constraints_unchanged'] is True for r in rs),
                'requires_confirmation_true': sum(r['requires_confirmation'] is True for r in rs),
                'same_itinerary_as_A': sum(r['same_itinerary_as_A'] is True for r in rs),
                'explanations_called': len(ex),
                'explanation_ids_ok': sum(r['explanation_ids_ok'] is True for r in ex),
                'explanation_statements': sum(r['explanation_statements'] or 0 for r in ex),
                'statements_flagged_by_auto_check': sum(r['statements_flagged'] or 0 for r in ex),
                'unsupported_price_or_free_claims': sum(r['unsupported_price_or_free_claims'] or 0 for r in ex),
                'price_unknown_warnings_ok': sum(r['price_unknown_warnings_ok'] is True for r in ex),
            })
        groups[f'{src}/{g}'] = e
    out['by_data_source_and_group'] = groups

    pr = [p for p in parse_rows]
    fields = defaultdict(lambda: [0, 0])
    for p in pr:
        fields[p['field']][0] += p['correct'] is True
        fields[p['field']][1] += 1
    steps = defaultdict(list)
    for p in pr:
        steps[(p['scenario_id'], p['repeat'], p['step'])].append(p['correct'] is True)
    out['parse'] = {
        'fields_correct': sum(v[0] for v in fields.values()), 'fields_scored': sum(v[1] for v in fields.values()),
        'field_accuracy_pct': pct(sum(v[0] for v in fields.values()), sum(v[1] for v in fields.values())),
        'parse_steps': len(steps), 'parse_steps_exact': sum(all(v) for v in steps.values()),
        'by_field': {k: {'correct': v[0], 'scored': v[1], 'pct': pct(*v)} for k, v in sorted(fields.items())},
        'wrong': sorted(f"{p['scenario_id']}:{p['field']}" for p in pr if p['correct'] is not True),
    }

    lat = defaultdict(list)
    for c in calls:
        if c['ok']:
            lat[c['endpoint']].append(c['latency_ms'])
    tin, tout = sum(c['input_tokens'] for c in calls), sum(c['output_tokens'] for c in calls)
    out['llm_calls'] = {
        'endpoint_calls': len(calls), 'ok': sum(c['ok'] for c in calls),
        'failed': dict(Counter(c['error'] for c in calls if not c['ok'])),
        'model_attempts': sum(c['attempts'] for c in calls),
        'retries': sum(max(c['attempts'] - 1, 0) for c in calls if c['ok']),
        'models': sorted({c['model'] for c in calls if c['model']}),
        'latency_ms': {k: {'n': len(v), 'median': statistics.median(v), 'mean': round(statistics.mean(v), 1),
                           'min': min(v), 'max': max(v)} for k, v in sorted(lat.items())},
        'input_tokens': tin, 'output_tokens': tout, 'total_tokens': sum(c['total_tokens'] for c in calls),
    }
    if usage_lines is not None:
        out['llm_calls']['provider_attempt_log'] = {
            'attempts_logged': len(usage_lines), 'ok': sum(bool(u.get('ok')) for u in usage_lines),
            'rejected_invalid_output': sum(u.get('error') == 'invalid_output' for u in usage_lines),
            'http_errors': dict(Counter(u['error'] for u in usage_lines if u.get('error') not in (None, 'invalid_output'))),
            'note': 'One line per model attempt (retries included) from logs/llm_usage.jsonl within the run window.'}
    if price_in is not None:
        out['estimated_cost_usd'] = {
            'value': round((tin * price_in + tout * price_out) / 1e6, 5),
            'method': 'input_tokens x input price + output_tokens x output price (per 1M tokens), standard tier, '
                      'no caching discount; tokens as reported by the API in each response (all attempts).',
            'input_price_per_1m': price_in, 'output_price_per_1m': price_out,
            'note': 'Estimate only; not the billed amount.'}
    total = defaultdict(list)
    for r in rows:
        total[(r['data_source'], r['group'])].append(r['total_latency_ms'])
    out['total_latency_ms_per_method_run'] = {f'{k[0]}/{k[1]}': {'median': statistics.median(v),
                                                                  'mean': round(statistics.mean(v), 1)}
                                              for k, v in sorted(total.items())}
    return out


def write_csv(path, rows):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    def conv(v):
        if v in ('True', 'False'):
            return v == 'True'
        if re.fullmatch(r'-?\d+', v):
            return int(v)
        if re.fullmatch(r'-?\d+\.\d+', v):
            return float(v)
        return v
    with open(path, encoding='utf-8') as f:
        return [{k: conv(v) for k, v in r.items()} for r in csv.DictReader(f)]


def verify_traceability(out_dir, price_in, price_out):
    """Recompute metrics.json from the published CSVs only; they must match exactly."""
    published = json.loads((out_dir / 'metrics.json').read_text(encoding='utf-8'))
    again = metrics(read_csv(out_dir / 'cases.csv'), read_csv(out_dir / 'llm_calls.csv'),
                    read_csv(out_dir / 'parse_scores.csv'), None, price_in, price_out)
    published.get('llm_calls', {}).pop('provider_attempt_log', None)
    return json.dumps(published, sort_keys=True) == json.dumps(again, sort_keys=True)


def figures(out_dir, fig_dir, m, rows, calls):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        return []
    fig_dir.mkdir(parents=True, exist_ok=True)
    made = []
    f = m['parse']['by_field']
    fig, ax = plt.subplots(figsize=(7, 3.6))
    names = list(f)
    ax.barh(names, [f[n]['pct'] for n in names], color='#4C72B0')
    for i, n in enumerate(names):
        ax.text(min(f[n]['pct'] + 1, 101), i, f"{f[n]['correct']}/{f[n]['scored']}", va='center', fontsize=8)
    ax.set_xlim(0, 110); ax.set_xlabel('% correct vs. hand-written gold'); ax.invert_yaxis()
    ax.set_title('Group B preference parsing accuracy by field')
    fig.tight_layout(); p = fig_dir / 'parse_accuracy_by_field.png'; fig.savefig(p, dpi=150); plt.close(fig); made.append(p)

    fig, ax = plt.subplots(figsize=(7, 3.6))
    eps = sorted({c['endpoint'] for c in calls if c['ok']})
    data = [[c['latency_ms'] / 1000 for c in calls if c['ok'] and c['endpoint'] == e] for e in eps]
    plan = [r['plan_latency_ms'] / 1000 for r in rows if r['group'] == 'A' and r['plan_http'] == 200]
    ax.boxplot(data + [plan], tick_labels=[e.replace('/llm/', 'LLM ') for e in eps] + ['/plan (group A)'], vert=False)
    ax.set_xlabel('seconds per call'); ax.set_title('Latency per step')
    fig.tight_layout(); p = fig_dir / 'latency_by_step.png'; fig.savefig(p, dpi=150); plt.close(fig); made.append(p)

    fig, ax = plt.subplots(figsize=(8, 3.6))
    b = [r for r in rows if r['group'] == 'B']
    ids = [r['scenario_id'] for r in b]
    ax.bar(ids, [r['input_tokens'] for r in b], label='input', color='#4C72B0')
    ax.bar(ids, [r['output_tokens'] for r in b], bottom=[r['input_tokens'] for r in b], label='output', color='#DD8452')
    ax.set_ylabel('tokens (all LLM calls in the run)'); ax.set_title('Group B token usage per scenario'); ax.legend()
    plt.setp(ax.get_xticklabels(), rotation=45)
    fig.tight_layout(); p = fig_dir / 'tokens_per_scenario.png'; fig.savefig(p, dpi=150); plt.close(fig); made.append(p)
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('run_dir')
    ap.add_argument('--usage-log', default=str(ROOT / 'logs' / 'llm_usage.jsonl'))
    ap.add_argument('--input-price', type=float)
    ap.add_argument('--output-price', type=float)
    ap.add_argument('--price-source', default='')
    ap.add_argument('--price-checked', default='')
    ap.add_argument('--run-os', default='', help='OS of the machine that ran the experiment')
    ap.add_argument('--run-packages', default='', help='JSON of package versions on the run machine')
    ap.add_argument('--primary', action='store_true',
                    help='Also write evaluation/run_manifest.json (only for the run reported as the main result)')
    a = ap.parse_args()

    manifest, records, datasets = load(a.run_dir)
    rows, calls, parse_rows = case_rows(records, datasets)

    usage = None
    log = Path(a.usage_log)
    if log.exists():
        start = datetime.fromisoformat(manifest['started_at'])
        end = max(datetime.fromisoformat(r['started_at']) for r in records)
        usage = []
        for line in log.read_text(encoding='utf-8').splitlines():
            u = json.loads(line)
            ts = datetime.fromisoformat(u['ts'])
            if start <= ts and (ts - end).total_seconds() <= 300:
                usage.append(u)

    m = metrics(rows, calls, parse_rows, usage, a.input_price, a.output_price)
    if a.input_price is not None:
        m['estimated_cost_usd'].update(price_source=a.price_source, price_checked=a.price_checked)
    out = ROOT / 'evaluation' / 'results' / manifest['run_id']
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / 'cases.csv', rows)
    write_csv(out / 'llm_calls.csv', calls)
    write_csv(out / 'parse_scores.csv', parse_rows)
    (out / 'metrics.json').write_text(json.dumps(m, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    ok = verify_traceability(out, a.input_price, a.output_price) if a.input_price is None else \
        _verify_with_cost(out, a)

    snaps = manifest['event_data']['snapshots']
    run_manifest = {
        'run_id': manifest['run_id'], 'started_at': manifest['started_at'],
        'execution': 'in-process FastAPI TestClient on the developer laptop (not Docker)'
                     if manifest['mode'] == 'in_process' else manifest['mode'],
        'dry_run_fixture_llm': manifest['dry_run_fixture_llm'],
        'git': manifest['git'], 'code_sha256': manifest['code_sha256'],
        'scenarios_file': manifest['scenarios_file'], 'groups': manifest['groups'], 'repeat': manifest['repeat'],
        'scenario_ids': manifest['scenario_ids'],
        'llm': manifest['llm'],
        'models_returned': m['llm_calls']['models'],
        'environment': {'python': manifest['python'], 'os': a.run_os or None,
                        'packages': (json.loads(a.run_packages) if a.run_packages else
                                     {p: _ver(p) for p in ('fastapi', 'pydantic', 'httpx', 'starlette', 'uvicorn')}),
                        'packages_source': 'recorded from the run machine' if a.run_packages else
                                           'exporting machine (may differ from the run machine)'},
        'event_data': [{k: s[k] for k in ('date', 'data_mode', 'sha256', 'event_count', 'fetched_at', 'radius_km')}
                       | {'file': Path(s['path']).name} for s in snaps],
        'public_snapshot_manifests': 'experiments/snapshot_manifests/ (query, time, counts, sha256; no event content)',
        'private_artifacts_not_published': ['runs.jsonl (model text, real event titles/IDs)', 'live snapshot file',
                                            'manual_review.csv', 'logs/llm_usage.jsonl', '.env'],
    }
    text = json.dumps(run_manifest, ensure_ascii=False, indent=1) + '\n'
    (out / 'run_manifest.json').write_text(text, encoding='utf-8')
    if a.primary:  # the run the report's headline numbers come from
        (ROOT / 'evaluation' / 'run_manifest.json').write_text(text, encoding='utf-8')
    made = figures(out, ROOT / 'evaluation' / 'figures' / manifest['run_id'], m, rows, calls)
    print(f'Wrote {out.relative_to(ROOT)} ({len(rows)} method runs, {len(calls)} LLM endpoint calls, '
          f'{len(parse_rows)} parse field scores); traceability check: {"PASS" if ok else "FAIL"}')
    for p in made:
        print('figure:', p.relative_to(ROOT))
    return 0 if ok else 1


def _verify_with_cost(out, a):
    published = json.loads((out / 'metrics.json').read_text(encoding='utf-8'))
    again = metrics(read_csv(out / 'cases.csv'), read_csv(out / 'llm_calls.csv'), read_csv(out / 'parse_scores.csv'),
                    None, a.input_price, a.output_price)
    again['estimated_cost_usd'].update(price_source=a.price_source, price_checked=a.price_checked)
    published.get('llm_calls', {}).pop('provider_attempt_log', None)
    return json.dumps(published, sort_keys=True) == json.dumps(again, sort_keys=True)


def _ver(pkg):
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return None


if __name__ == '__main__':
    raise SystemExit(main())
