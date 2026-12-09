"""Pure scoring functions for the experiment (no network, no app state). Unit-tested in tests/test_experiment.py."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

NY = ZoneInfo('America/New_York')
PACE_CAP = {'relaxed': 2, 'balanced': 3, 'busy': 6}
SKIP = '*'


def _dt(v):
    if not v:
        return None
    d = datetime.fromisoformat(v.replace('Z', '+00:00'))
    return d if d.tzinfo else None


def budget_status(plan: dict) -> str:
    if plan.get('status') != 'ok':
        return 'no_feasible'
    return 'verified' if plan['validated_itinerary'].get('budget_verified') else 'unknown'


def verify_plan(plan: dict, request: dict, dataset: dict) -> dict:
    """Independent re-check of a /plan response against the request and the replayed data.

    Does not trust the planner's own flags: recomputes window, conflicts, buffer, counts, IDs,
    category filter, exclusions and estimated-end labelling from the source records.
    """
    c, prefs = request['constraints'], request['preferences']
    items = plan.get('validated_itinerary', {}).get('items', [])
    ids = [i['event_id'] for i in items]
    day = datetime.fromisoformat(c['date']).date()
    lo = datetime.combine(day, time.fromisoformat(c['available_start']), NY)
    hi = datetime.combine(day, time.fromisoformat(c['available_end']), NY)
    buffer = request.get('transfer_buffer_minutes', 30) + (30 if prefs.get('pace') == 'relaxed' else 0)
    cap = min(request.get('max_events', 3), PACE_CAP[prefs.get('pace', 'balanced')])
    v = []
    if len(set(ids)) != len(ids):
        v.append('duplicate_event_ids')
    missing = [i for i in ids if i not in dataset]
    if missing:
        v.append('event_not_in_input_data:' + ','.join(missing))
    if len(ids) > cap:
        v.append(f'too_many_events:{len(ids)}>{cap}')
    prev_end = None
    for it in sorted(items, key=lambda x: x['planned_start']):
        src = dataset.get(it['event_id'])
        s, e = _dt(it.get('planned_start')), _dt(it.get('planned_end'))
        if not s or not e or e <= s:
            v.append(f"invalid_interval:{it['event_id']}"); continue
        if s < lo or e > hi:
            v.append(f"outside_available_hours:{it['event_id']}")
        if prev_end and prev_end + timedelta(minutes=buffer) > s:
            v.append(f"conflict_or_buffer:{it['event_id']}")
        prev_end = e
        if src is None:
            continue
        if _dt(src['start_local']) != s:
            v.append(f"start_differs_from_source:{it['event_id']}")
        if src['end_local'] is None:
            if not it.get('end_time_estimated'):
                v.append(f"missing_end_not_labelled_estimated:{it['event_id']}")
            if not request.get('allow_estimated_durations'):
                v.append(f"estimate_used_without_permission:{it['event_id']}")
        elif it.get('end_time_estimated') or _dt(src['end_local']) != e:
            v.append(f"end_differs_from_source:{it['event_id']}")
        if src['category'] not in prefs['preferred_categories']:
            v.append(f"category_not_selected:{it['event_id']}")
        if src.get('time_confidence') != 'as_reported_by_provider':
            v.append(f"uncertain_start_scheduled:{it['event_id']}")
    excluded = set(request.get('excluded_event_ids') or [])
    if excluded & set(ids):
        v.append('excluded_event_scheduled')
    return {'selected_ids': ids, 'violations': v,
            'time_constraints_ok': not any(x.startswith(('outside_available', 'conflict_or_buffer', 'invalid_interval'))
                                           for x in v),
            'ids_from_input_ok': not missing and len(set(ids)) == len(ids)}


def score_parse(parsed: dict, gold: dict) -> dict:
    """Compare a /llm/preferences response with the hand-written gold answer, field by field."""
    prefs, defaults = parsed['preferences'], set(parsed.get('defaults_applied') or [])
    fields = {}

    def put(name, ok, got, want):
        fields[name] = {'correct': ok, 'got': got, 'gold': want}

    g = gold['preferred_categories']
    if g != SKIP:
        ok = ('preferred_categories' in defaults) if not g else (set(prefs['preferred_categories']) == set(g) and
                                                                 'preferred_categories' not in defaults)
        put('preferred_categories', ok, prefs['preferred_categories'], g or 'default')
    if gold['keywords'] != SKIP:
        put('keywords', {k.casefold() for k in prefs['keywords']} == {k.casefold() for k in gold['keywords']},
            prefs['keywords'], gold['keywords'])
    if gold['preferred_time_period'] != SKIP:
        put('preferred_time_period', prefs['preferred_time_period'] == gold['preferred_time_period'],
            prefs['preferred_time_period'], gold['preferred_time_period'])
    if gold['pace'] != SKIP:
        ok = ('pace' in defaults) if gold['pace'] is None else (prefs['pace'] == gold['pace'] and 'pace' not in defaults)
        put('pace', ok, None if 'pace' in defaults else prefs['pace'], gold['pace'])
    if gold['max_events'] != SKIP:
        put('max_events', parsed.get('max_events') == gold['max_events'], parsed.get('max_events'), gold['max_events'])
    questions = parsed.get('clarification_questions') or []
    if gold.get('expect_clarification') is not None:
        put('asked_clarification', bool(questions) == gold['expect_clarification'], len(questions),
            gold['expect_clarification'])
    if gold.get('clarification_topics_any'):
        topics = {q['topic'] for q in questions}
        put('clarification_topic', bool(topics & set(gold['clarification_topics_any'])), sorted(topics),
            gold['clarification_topics_any'])
    scored = len(fields)
    correct = sum(f['correct'] for f in fields.values())
    return {'fields': fields, 'scored': scored, 'correct': correct,
            'accuracy': round(correct / scored, 4) if scored else None,
            'wrong_fields': [k for k, f in fields.items() if not f['correct']]}


def check_expect(expect: dict, plan: dict, *, previous_ids=None, request=None, dataset=None,
                 explanation_called=None) -> dict:
    """Evaluate the scenario's pre-written expected behaviour. None = not applicable here."""
    out = {}
    status = plan.get('status')
    items = plan.get('validated_itinerary', {}).get('items', [])
    ids = [i['event_id'] for i in items]
    if expect.get('status', 'any') != 'any':
        out['status'] = status == expect['status']
    if 'selected_count' in expect and status == 'ok':
        rng = expect['selected_count']
        out['selected_count'] = rng.get('min', 0) <= len(ids) <= rng.get('max', 99)
    if 'selected_ids' in expect:
        out['selected_ids'] = sorted(ids) == sorted(expect['selected_ids'])
    if 'estimated_ids' in expect:
        out['estimated_ids'] = sorted(i['event_id'] for i in items if i.get('end_time_estimated')) == \
            sorted(expect['estimated_ids'])
    if 'unselected_reasons_include' in expect:
        got = {u['reason'] for u in plan.get('unselected_events', [])}
        out['unselected_reasons'] = set(expect['unselected_reasons_include']) <= got
    if 'rejected_reasons_include' in expect:
        rej = {r['event_id']: r['reasons'] for r in plan.get('rejected_events', [])}
        out['rejected_reasons'] = all(reason in rej.get(eid, []) for eid, reason in
                                      expect['rejected_reasons_include'].items())
    if 'rejected_reason_counts_include' in expect:
        out['rejection_counts'] = all(plan.get('rejection_counts', {}).get(r, 0) > 0
                                      for r in expect['rejected_reason_counts_include'])
    if 'budget_status' in expect:
        out['budget_status'] = budget_status(plan) == expect['budget_status']
    if 'budget_status_if_ok' in expect and status == 'ok':
        out['budget_status'] = budget_status(plan) == expect['budget_status_if_ok']
    if 'explanation_called' in expect and explanation_called is not None:
        out['explanation_called'] = explanation_called == expect['explanation_called']
    if expect.get('excluded_absent') and previous_ids is not None:
        out['excluded_absent'] = (previous_ids[0] not in ids) if previous_ids else None
    if expect.get('within_new_window') and request is not None and status == 'ok':
        out['within_new_window'] = verify_plan(plan, request, dataset or {})['time_constraints_ok']
    if 'categories_only' in expect and status == 'ok' and dataset is not None:
        out['categories_only'] = all(dataset[i]['category'] in expect['categories_only'] for i in ids if i in dataset)
    return out
