"""Export a sanitized, public copy of the private explanation review sheet.

Input : evaluation/private/review/v2_explanation_review.csv (private: contains explanation text and event data)
Output: evaluation/results/<run_id>/explanation_review.csv and explanation_review_summary.json

The public files keep only codes and verdicts - no explanation text, claims, event titles, venues, descriptions or
event IDs. A second reviewer's verdict/issue type, when filled in, replaces the first-pass value; the review status
says whether every claim has been second-reviewed.

    python scripts/export_explanation_review.py [--no-second-review]
"""
import argparse
import collections
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERDICTS = ('Supported', 'Subjective', 'Unsupported', 'Contradicted')
ISSUES = ('default_presented_as_user_preference', 'content_not_in_source', 'buffer_presented_as_verified_travel',
          'overstates_user_request_or_plan_fit', 'contradicts_itinerary_or_title')
PUBLIC_FIELDS = ('run_id', 'case_id', 'data_source', 'step', 'sentence_id', 'sentence_kind', 'claim_id',
                 'original_language', 'verdict', 'issue_type', 'first_pass_verdict', 'first_pass_reviewer',
                 'second_reviewed', 'changed_by_second_review')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sheet', default='evaluation/private/review/v2_explanation_review.csv')
    ap.add_argument('--no-second-review', action='store_true',
                    help='final export: the team decided not to second-review; status says AI review only')
    a = ap.parse_args()
    rows = list(csv.DictReader(open(ROOT / a.sheet, encoding='utf-8-sig')))
    run_ids = {r['run_id'] for r in rows}
    assert len(run_ids) == 1, run_ids
    run_id = run_ids.pop()

    out, problems = [], []
    for r in rows:
        v2 = (r.get('second_review_verdict') or '').strip()
        verdict = v2 or r['verdict']
        issue = (r.get('second_review_issue_type') or '').strip() or r['issue_type']
        if verdict in ('Supported', 'Subjective'):
            issue = ''
        reviewed = bool((r.get('second_reviewer') or '').strip())
        if verdict not in VERDICTS:
            problems.append(f"{r['case_id']}/{r['step']}/{r['claim_id']}: unknown verdict {verdict!r}")
        if verdict in ('Unsupported', 'Contradicted') and issue not in ISSUES:
            problems.append(f"{r['case_id']}/{r['step']}/{r['claim_id']}: issue_type {issue!r} not in {ISSUES}")
        out.append({'run_id': run_id, 'case_id': r['case_id'], 'data_source': r['data_source'], 'step': r['step'],
                    'sentence_id': r['sentence_id'], 'sentence_kind': r['sentence_kind'], 'claim_id': r['claim_id'],
                    'original_language': r['original_language'], 'verdict': verdict, 'issue_type': issue,
                    'first_pass_verdict': r['verdict'], 'first_pass_reviewer': 'AI (Claude)',
                    'second_reviewed': reviewed, 'changed_by_second_review': verdict != r['verdict']})
    if problems:
        raise SystemExit('Fix the sheet first:\n' + '\n'.join(problems[:20]))

    n_reviewed = sum(o['second_reviewed'] for o in out)
    if n_reviewed == len(out):
        status = 'AI first pass, second-reviewed by a team member'
    elif a.no_second_review and n_reviewed == 0:
        status = 'AI review only (Claude); not reviewed by a team member - not a human review'
    else:
        status = f'AI first pass only; team review pending ({n_reviewed}/{len(out)} claims second-reviewed)'
    sentences = {(o['case_id'], o['step'], o['sentence_id']) for o in out}
    bad_sent = {(o['case_id'], o['step'], o['sentence_id']) for o in out if o['verdict'] in ('Unsupported', 'Contradicted')}
    by_src = {}
    for src in sorted({o['data_source'] for o in out}):
        by_src[src] = dict(collections.Counter(o['verdict'] for o in out if o['data_source'] == src))
    summary = {
        'run_id': run_id, 'review_status': status,
        'method': ('Each model-written statement (summary, per-event reason, trade-off) was split into factual claims '
                   'and compared with the itinerary and the event records saved at experiment time (snapshot / '
                   'fixtures; first 300 characters of each description, as given to the model). Verdicts: Supported, '
                   'Contradicted, Unsupported (not in the source), Subjective. Chinese statements were reviewed via '
                   'English translations; originals are kept unchanged in the private run log.'),
        'statements': len(sentences), 'explanation_steps': len({(o['case_id'], o['step']) for o in out}),
        'claims': len(out), 'verdicts': {v: sum(o['verdict'] == v for o in out) for v in VERDICTS},
        'statements_with_at_least_one_problem': len(bad_sent),
        'issue_types': {i: sum(o['issue_type'] == i for o in out) for i in ISSUES},
        'by_data_source': by_src,
        'claims_changed_by_second_review': sum(o['changed_by_second_review'] for o in out),
        'source_sheet': 'private (contains explanation text and event data); not published',
    }
    d = ROOT / 'evaluation' / 'results' / run_id
    with open(d / 'explanation_review.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=PUBLIC_FIELDS, lineterminator='\n'); w.writeheader(); w.writerows(out)
    (d / 'explanation_review_summary.json').write_text(json.dumps(summary, indent=1) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=1))


if __name__ == '__main__':
    main()
