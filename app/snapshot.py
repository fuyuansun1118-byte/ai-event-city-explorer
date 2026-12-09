"""Replay saved event data instead of calling PredictHQ (for reproducible experiments).

Set EVENT_SNAPSHOT_PATHS to one or more snapshot JSON files (comma-separated). /events and /plan
then read only from those files, so every comparison group sees exactly the same events. Each file
covers one local date and declares its data_mode:

  live_snapshot      real PredictHQ records captured by scripts/capture_snapshot.py
  synthetic_fixture  fictional events for edge cases (experiments/fixtures/)

Two files may not cover the same date, so real and synthetic data can never mix in one query.
"""
import hashlib
import json
import os
from copy import deepcopy
from datetime import date as Date, datetime, time
from pathlib import Path

from fastapi import HTTPException

from app.events import NY, Event, aware_time

DATA_MODES = ('live_snapshot', 'synthetic_fixture')


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_snapshot(path) -> dict:
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    meta = data.get('meta') or {}
    if meta.get('data_mode') not in DATA_MODES:
        raise ValueError(f'{path}: meta.data_mode must be one of {DATA_MODES}')
    day = Date.fromisoformat(meta['date'])
    events = []
    for raw in data.get('events') or []:
        e = Event(**raw).model_dump()
        start = aware_time(e['start_local'])
        if start is None or start.astimezone(NY).date() != day:
            raise ValueError(f'{path}: event {e["id"]} does not start on {day}')
        events.append(e)
    if len({e['id'] for e in events}) != len(events):
        raise ValueError(f'{path}: duplicate event IDs')
    return {'meta': meta, 'events': events, 'path': str(path), 'sha256': file_sha256(path)}


class SnapshotEventService:
    """Drop-in replacement for app.events.EventService.search, reading from snapshot files."""

    def __init__(self, paths):
        self.snapshots = {}
        for p in paths:
            snap = load_snapshot(p)
            day = Date.fromisoformat(snap['meta']['date'])
            if day in self.snapshots:
                raise ValueError(f'Two snapshot files cover {day}; use one file per date.')
            self.snapshots[day] = snap

    def describe(self):
        return [{'date': d.isoformat(), 'data_mode': s['meta']['data_mode'], 'path': s['path'],
                 'sha256': s['sha256'], 'event_count': len(s['events']),
                 'fetched_at': s['meta'].get('fetched_at'), 'radius_km': s['meta'].get('radius_km')}
                for d, s in sorted(self.snapshots.items())]

    def search(self, day, categories, keyword, radius, limit, page, available_start=None, available_end=None):
        snap = self.snapshots.get(day)
        if snap is None:
            raise HTTPException(422, f'No saved event snapshot for {day}. Capture one or choose a snapshot date.')
        meta = snap['meta']
        if meta.get('radius_km') is not None and radius > meta['radius_km']:
            raise HTTPException(422, f"Snapshot was captured within {meta['radius_km']} km; cannot replay {radius} km.")
        lo = datetime.combine(day, time.fromisoformat(available_start), NY) if available_start else None
        hi = datetime.combine(day, time.fromisoformat(available_end), NY) if available_end else None
        rows = []
        for e in snap['events']:
            if e['category'] not in categories:
                continue
            start = aware_time(e['start_local'])
            if (lo and start < lo) or (hi and start >= hi):
                continue
            if keyword and keyword.casefold() not in (e['title'] + ' ' + e['description']).casefold():
                continue
            rows.append(e)
        rows.sort(key=lambda e: (e['start_local'], e['id']))
        chunk = rows[page * limit:(page + 1) * limit]
        return {'provider': f"snapshot:{meta['data_mode']}", 'city': 'New York', 'date': day.isoformat(),
                'timezone': 'America/New_York', 'radius_km': radius, 'categories': categories, 'keyword': keyword,
                'available_start': available_start, 'available_end': available_end, 'page': page, 'limit': limit,
                'upstream_total': len(rows), 'returned_count': len(chunk), 'skipped_count': 0,
                'has_more': (page + 1) * limit < len(rows), 'cached': False,
                'fetched_at': meta.get('fetched_at') or 'synthetic', 'events': deepcopy(chunk),
                'notes': [f"Replayed from saved {meta['data_mode']} file {Path(snap['path']).name} "
                          f"(sha256 {snap['sha256'][:12]}); no provider request was made."]}


def snapshot_paths_from_env():
    """Comma-separated files and/or folders (a folder means every *.json directly inside it)."""
    raw = os.getenv('EVENT_SNAPSHOT_PATHS', '').strip()
    out = []
    for p in (x.strip() for x in raw.split(',') if x.strip()):
        path = Path(p)
        out.extend(sorted(str(f) for f in path.glob('*.json')) if path.is_dir() else [p])
    return out
