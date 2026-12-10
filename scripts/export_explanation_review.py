"""Export a sanitized, public copy of the private explanation review sheet.

Input : a private review sheet (contains explanation text and event data), default
        evaluation/private/review/v2_explanation_review_final.csv
Output: evaluation/results/<run_id>/explanation_review.csv and explanation_review_summary.json

The public files keep only codes and verdicts - no explanation text, claims, event titles, venues, descriptions or
event IDs. Two sheet layouts are accepted:
  * final sheet: `verdict` is the final verdict, `ai_first_pass_verdict` the AI's (empty for claims added by the
    second reviewer), `in_random_sample` marks the claims drawn for the second review;
  * first-pass sheet: `verdict` is the AI's, optional `second_review_verdict` overrides it.
The review status written into the output says exactly who checked what.

    python scripts/export_explanation_review.py [--sheet PATH] [--no-second-review]
"""
import argparse
import collections
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERDICTS = ('Supported', 'Subjective', 'Unsupported', 'Contradicted')
PROBLEM = ('Unsupported', 'Contradicted')
ISSUES = ('content_not_in_source', 'default_presented_as_user_preference', 'overstates_user_request_or_plan_fit',
          'buffer_presented_as_verified_travel', 'contradicts_itinerary_or_title')
ISSUE_ALIASES = {'unsupported genre, quality or fame': 'content_not_in_source',
                 'default presented as user preference': 'default_presented_as_user_preference',
                 'overstated user need': 'overstates_user_request_or_plan_fit',
                 'fixed buffer presented as travel time': 'buffer_presented_as_verified_travel',
                 'contradicts itinerary or title': 'contradicts_itinerary_or_title'}
PUBLIC_FIELDS = ('run_id', 'case_id', 'data_source', 'step', 'sentence_id', 'sentence_kind', 'claim_id',
                 'original_language', 'verdict', 'issue_type', 'ai_first_pass_verdict', 'in_random_sample',
                 'second_reviewed', 'changed_by_second_review', 'added_by_second_review')


def issue_code(text):
    t = (text or '').strip()
    return ISSUE_ALIASES.get(t, t)


def normalise(r):
    final_layout = 'ai_first_pass_verdict' in r
    if final_layout:
        verdict, first = r['verdict'].strip(), (r['ai_first_pass_verdict'] or '').strip()
        issue, sampled = issue_code(r.get('issue_type')), (r.get('in_random_sample') or '').strip() == 'yes'
    else:
        first = r['verdict'].strip()
        verdict = (r.get('second_review_verdict') or '').strip() or first
        issue = issue_code((r.get('second_review_issue_type') or '').strip() or r.get('issue_type'))
        sampled = False
    if verdict not in PROBLEM:
        issue = ''
    reviewed = bool((r.get('second_reviewer') or '').strip())
    return {'run_id': r['run_id'], 'case_id': r['case_id'], 'data_source': r['data_source'], 'step': r['step'],
            'sentence_id': r['sentence_id'], 'sentence_kind': r['sentence_kind'], 'claim_id': r['claim_id'],
            'original_language': r['original_language'], 'verdict': verdict, 'issue_type': issue,
            'ai_first_pass_verdict': first, 'in_random_sample': sampled, 'second_reviewed': reviewed,
            'changed_by_second_review': bool(first) and verdict != first, 'added_by_second_review': not first}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sheet', default='evaluation/private/review/v2_explanation_review_final.csv')
    ap.add_argument('--no-second-review', action='store_true',
                    help='first-pass sheet only: the team decided not to second-review')
    a = ap.parse_args()
    out = [normalise(r) for r in csv.DictReader(open(ROOT / a.sheet, encoding='utf-8-sig')) if r.get('run_id')]
    run_ids = {o['run_id'] for o in out}
    assert len(run_ids) == 1, run_ids
    run_id = run_ids.pop()

    problems = [f"{o['case_id']}/{o['step']}/{o['claim_id']}: verdict {o['verdict']!r}" for o in out
                if o['verdict'] not in VERDICTS]
    problems += [f"{o['case_id']}/{o['step']}/{o['claim_id']}: issue_type {o['issue_type']!r}" for o in out
                 if o['verdict'] in PROBLEM and o['issue_type'] not in ISSUES]
    problems += [f"{o['case_id']}/{o['step']}/{o['claim_id']}: in sample but not reviewed" for o in out
                 if o['in_random_sample'] and not o['second_reviewed']]
    if problems:
        raise SystemExit('Fix the sheet first:\n' + '\n'.join(problems[:20]))

    n, sample = len(out), [o for o in out if o['in_random_sample']]
    reviewed = sum(o['second_reviewed'] for o in out)
    changed = [o for o in out if o['changed_by_second_review']]
    added = [o for o in out if o['added_by_second_review']]
    sample_unchanged = sum(not o['changed_by_second_review'] for o in sample)
    if reviewed == n:
        status = 'AI review of all claims, all claims second-reviewed by a team member'
    elif sample:
        status = (f'AI review of all claims; a team member second-reviewed a random sample of {len(sample)} claims '
                  f'({sample_unchanged}/{len(sample)} confirmed unchanged) and changed or added '
                  f'{len(changed) + len(added) - (len(sample) - sample_unchanged)} claims outside the sample. '
                  'Report as an AI review with a sampled manual check, not as a full manual review.')
    elif a.no_second_review and reviewed == 0:
        status = 'AI review only (Claude); not reviewed by a team member - not a human review'
    else:
        status = f'AI first pass only; team review pending ({reviewed}/{n} claims second-reviewed)'

    sentences = {(o['case_id'], o['step'], o['sentence_id']) for o in out}
    bad = {(o['case_id'], o['step'], o['sentence_id']) for o in out if o['verdict'] in PROBLEM}
    summary = {
        'run_id': run_id, 'review_status': status,
        'method': ('Each model-written statement (summary, per-event reason, trade-off) was split into factual claims '
                   'and compared with the itinerary and the event records saved at experiment time (snapshot / '
                   'fixtures; first 300 characters of each description, as given to the model). Verdicts: Supported, '
                   'Contradicted, Unsupported (not in the source), Subjective. An AI reviewer (Claude) checked every '
                   'claim; a team member re-checked a random sample and could change or add claims. Chinese '
                   'statements were reviewed via English translations; originals are kept unchanged in the private '
                   'run log.'),
        'statements': len(sentences), 'explanation_steps': len({(o['case_id'], o['step']) for o in out}),
        'claims': n, 'verdicts': {v: sum(o['verdict'] == v for o in out) for v in VERDICTS},
        'statements_with_at_least_one_problem': len(bad),
        'issue_types': {i: sum(o['issue_type'] == i for o in out) for i in ISSUES},
        'by_data_source': {s: {v: sum(o['verdict'] == v for o in out if o['data_source'] == s) for v in VERDICTS}
                           for s in sorted({o['data_source'] for o in out})},
        'second_review': {
            'random_sample_size': len(sample),
            'random_sample_by_ai_verdict': dict(collections.Counter(o['ai_first_pass_verdict'] for o in sample)),
            'random_sample_confirmed_unchanged': sample_unchanged,
            'claims_reviewed_in_total': reviewed,
            'verdicts_changed': [{'case_id': o['case_id'], 'step': o['step'], 'claim_id': o['claim_id'],
                                  'from': o['ai_first_pass_verdict'], 'to': o['verdict'],
                                  'in_random_sample': o['in_random_sample']} for o in changed],
            'claims_added': [{'case_id': o['case_id'], 'step': o['step'], 'claim_id': o['claim_id'],
                              'verdict': o['verdict']} for o in added]},
        'source_sheet': 'private (contains explanation text and event data); not published',
    }
    d = ROOT / 'evaluation' / 'results' / run_id
    with open(d / 'explanation_review.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=PUBLIC_FIELDS, lineterminator='\n'); w.writeheader(); w.writerows(out)
    (d / 'explanation_review_summary.json').write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    main()
