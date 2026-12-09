"""Save one day of real PredictHQ events as a fixed experiment snapshot (needs PREDICTHQ_API_TOKEN).

    python scripts/capture_snapshot.py --date 2026-12-12

Captures every supported category for the whole local day (all pages up to --max-pages x 50).
Writes:
  evaluation/private/snapshots/live_<date>_<time>.json   full events (git-ignored: real provider data)
  experiments/snapshot_manifests/live_<date>_<time>.json query, time, counts and sha256 only (commit this)

Both comparison groups must replay the SAME file via EVENT_SNAPSHOT_PATHS. Pick a date at least
two days ahead: /plan refuses past dates and drops events that have already started.
No token, header or raw provider response is written to either file.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi import HTTPException  # noqa: E402

from app.events import CATEGORIES, EventService  # noqa: E402

NY = ZoneInfo('America/New_York')


def git_commit():
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--date', required=True, type=date.fromisoformat)
    p.add_argument('--radius-km', type=int, default=30)
    p.add_argument('--max-pages', type=int, default=10, help='50 events per page; at most 20')
    a = p.parse_args()
    if a.date <= datetime.now(NY).date():
        raise SystemExit('Choose a future date (ideally 2+ days ahead) so /plan can still use the events.')

    svc = EventService(ttl=0)
    events, pages, more = {}, [], False
    try:
        for page in range(min(a.max_pages, 20)):
            r = svc.search(a.date, list(CATEGORIES), None, a.radius_km, 50, page)
            pages.append({'page': page, 'returned_count': r['returned_count'], 'skipped_count': r['skipped_count'],
                          'upstream_total': r['upstream_total']})
            for e in r['events']:
                events.setdefault(e['id'], e)
            more = r['has_more']
            if not more:
                break
    except HTTPException as exc:
        raise SystemExit(f'PredictHQ request failed: HTTP {exc.status_code}: {exc.detail}')

    fetched = datetime.now(timezone.utc)
    rows = sorted(events.values(), key=lambda e: (e['start_local'], e['id']))
    meta = {'data_mode': 'live_snapshot', 'provider': 'PredictHQ', 'date': a.date.isoformat(),
            'timezone': 'America/New_York', 'radius_km': a.radius_km, 'categories': list(CATEGORIES),
            'query': 'active events starting on this local date, within radius of NYC center (40.7128,-74.0060)',
            'fetched_at': fetched.isoformat(), 'pages': pages, 'search_truncated': more,
            'event_count': len(rows), 'git_commit': git_commit(),
            'note': 'Prices and booking availability are not verified by the provider integration.'}
    name = f"live_{a.date.isoformat()}_{fetched.astimezone(NY):%Y%m%d_%H%M%S}.json"
    out = ROOT / 'evaluation' / 'private' / 'snapshots' / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({'meta': meta, 'events': rows}, ensure_ascii=False, indent=1), encoding='utf-8')
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest = ROOT / 'experiments' / 'snapshot_manifests' / name
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(meta | {'sha256': digest, 'private_path': str(out.relative_to(ROOT))},
                                   ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Saved {len(rows)} events ({len(pages)} page(s){", TRUNCATED" if more else ""}).')
    print(f'Snapshot (do not commit): {out.relative_to(ROOT)}')
    print(f'Manifest (commit):        {manifest.relative_to(ROOT)}')
    print(f'sha256: {digest}')
    by_cat = {}
    for e in rows:
        by_cat[e['category']] = by_cat.get(e['category'], 0) + 1
    print('By category:', by_cat)
    print('Missing end time:', sum(e['end_local'] is None for e in rows),
          '| uncertain start:', sum(e['time_confidence'] != 'as_reported_by_provider' for e in rows))


if __name__ == '__main__':
    main()
