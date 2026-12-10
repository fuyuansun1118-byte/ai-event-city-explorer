"""Post-hoc estimate: apply the two backend guards in app/llm.py to recorded blind-test responses.

No API calls. Reads evaluation/private/blind/<run>/responses.jsonl (private, not in git), applies the same
deterministic rules that understand_preferences now applies after the model call, and re-scores with
scripts/blind_eval.py's scoring. The guards were tuned after the 70-case blind set had been seen, so the output
is an estimate on seen data, not a blind result.

    python scripts/replay_guards.py evaluation/private/blind/20261210_135919_v1 evaluation/private/blind/20261210_140227_v2
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from app.llm import all_categories_selected, states_event_count  # noqa: E402
from app.planner import Preferences  # noqa: E402
import blind_eval as be  # noqa: E402

INTENT = {'F14': True}  # human verdict recorded in the committed intent_review.json


def apply_guards(text, body):
    changed = []
    if body.get('max_events') is not None and not states_event_count(text):
        body['max_events'] = None
        changed.append('max_events')
    p, defaults = body['preferences'], body.setdefault('defaults_applied', [])
    if 'preferred_categories' not in defaults and all_categories_selected(p['preferred_categories']):
        p['preferred_categories'] = list(Preferences().preferred_categories)
        defaults.append('preferred_categories')
        changed.append('preferred_categories')
    return changed


def main(run_dirs):
    cases = json.loads((be.BLIND / 'cases.json').read_text(encoding='utf-8'))['cases']
    for d in map(Path, run_dirs):
        label = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))['label']
        recs = {r['id']: r for r in map(json.loads, (d / 'responses.jsonl').read_text(encoding='utf-8').splitlines())}
        before, after, changes = [], [], []
        for c in cases:
            rec = recs[c['id']]
            before.append(be.score_case(c, rec, INTENT))
            rec2 = copy.deepcopy(rec)
            if rec2['http'] == 200 and isinstance(rec2['response'], dict):
                for field in apply_guards(c['request']['user_text'], rec2['response']):
                    changes.append(f"{c['id']}:{field}")
            after.append(be.score_case(c, rec2, INTENT))

        def n(rows, key, group=None):
            return sum(bool(r[key]) for r in rows if group is None or r['group'] == group)
        print(f'{label} ({d.name})')
        for key, name in (('passed', 'whole case'), ('max_events_ok', 'max_events'),
                          ('preferred_categories_ok', 'categories')):
            print(f'  {name:12s} {n(before, key)}/70 -> {n(after, key)}/70')
        for g in sorted({c['group'] for c in cases}):
            print(f'  passed [{g}]  {n(before, "passed", g)} -> {n(after, "passed", g)}')
        gained = [b['id'] for b, a in zip(before, after) if a['passed'] and not b['passed']]
        lost = [b['id'] for b, a in zip(before, after) if b['passed'] and not a['passed']]
        print(f'  fields changed: {changes}\n  newly passing: {gained}\n  newly failing: {lost}')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1:])
