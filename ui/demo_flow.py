"""UI-only contracts and invalidation. No model/provider calls on import or rerun."""
import hashlib
import json
import httpx

CATEGORY_LABELS={'Concerts':'concerts','Performing arts':'performing-arts','Sports':'sports',
    'Festivals':'festivals','Community':'community','Expos':'expos','Conferences':'conferences'}


class DemoError(Exception): pass


def signature(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def clear_plan(state):
    for key in ('plan_results','explanation_results','explanation_for_plan'):
        state.pop(key,None)


def synchronize(state,parse_signature,plan_signature):
    if state.get('demo_parse_signature')!=parse_signature:
        state.pop('pending_preferences',None)
        state.pop('confirmed_preferences',None)
        clear_plan(state)
    if state.get('demo_plan_signature')!=plan_signature:
        clear_plan(state)
    state['demo_parse_signature']=parse_signature
    state['demo_plan_signature']=plan_signature


def backend_call(base,path,payload,timeout=150):
    try:
        with httpx.Client(timeout=timeout,trust_env=False,follow_redirects=False) as client:
            response=client.post(base.rstrip('/')+path,json=payload)
    except httpx.RequestError:
        raise DemoError('Backend unavailable or timed out. Your inputs and any existing rule-based plan are preserved.') from None
    try:data=response.json()
    except ValueError:raise DemoError('Backend returned unreadable data. Try again later.') from None
    if response.status_code!=200:
        if response.status_code==404 and path.startswith('/llm/'):
            raise DemoError('LLM routes are not installed on this backend. Start a backend containing feature/llm; rule-based planning remains available.')
        err=data.get('error') if isinstance(data,dict) else None
        if isinstance(err,dict):message=f"{err.get('code','LLM_ERROR')}: {err.get('message','Request failed.')}"
        else:
            detail=data.get('detail','Request failed.') if isinstance(data,dict) else 'Request failed.'
            if isinstance(detail,list):detail='; '.join(x.get('msg','Invalid input') for x in detail if isinstance(x,dict))
            message=str(detail)
        raise DemoError(message[:500])
    if not isinstance(data,dict):raise DemoError('Backend returned an unexpected response.')
    return data


def checked_preferences(data,constraints):
    if data.get('constraints')!=constraints:
        raise DemoError('The parser changed form constraints. Nothing was applied; check the LLM backend.')
    prefs=data.get('preferences');questions=data.get('clarification_questions')
    if not isinstance(prefs,dict) or not isinstance(questions,list):raise DemoError('Malformed preference response.')
    cats=prefs.get('preferred_categories');keywords=prefs.get('keywords')
    if not isinstance(cats,list) or not cats or any(c not in CATEGORY_LABELS.values() for c in cats):raise DemoError('Unsupported parsed categories.')
    if not isinstance(keywords,list) or len(keywords)>10 or any(not isinstance(k,str) or len(k)>80 for k in keywords):raise DemoError('Malformed parsed keywords.')
    if prefs.get('pace') not in ('relaxed','balanced','busy') or prefs.get('preferred_time_period') not in (None,'morning','afternoon','evening'):
        raise DemoError('Malformed parsed pace or time period.')
    if data.get('requires_confirmation') is not True:raise DemoError('Parser must require confirmation before applying preferences.')
    if any(not isinstance(q,dict) or not isinstance(q.get('question'),str) or not q['question'].strip() for q in questions):raise DemoError('Malformed clarification questions.')
    count=data.get('max_events')
    if count is not None and (type(count) is not int or not 1<=count<=6):raise DemoError('Malformed parsed event limit.')
    if not isinstance(data.get('llm'),dict) or data['llm'].get('source') not in ('fixture','openai'):raise DemoError('Parser did not identify its model source.')
    return data


def preference_updates(data):
    p=data['preferences'];reverse={v:k for k,v in CATEGORY_LABELS.items()}
    updates={'plan_categories':[reverse[c] for c in p['preferred_categories']],
             'plan_keywords':', '.join(p['keywords']),'plan_pace':p['pace'],
             'plan_period':p['preferred_time_period'] or 'Any'}
    if data.get('max_events') is not None:updates['plan_max_events']=data['max_events']
    # Deliberately no date, hours, budget, strictness, buffer or duration fields.
    return updates


def checked_explanation(data,context):
    expected=context['validated_itinerary']['event_ids']
    rows=data.get('event_explanations')
    if not isinstance(rows,list) or any(not isinstance(r,dict) or not isinstance(r.get('event_id'),str) or not isinstance(r.get('reason'),str) or not r['reason'].strip() for r in rows):
        raise DemoError('Malformed event explanations.')
    ids=[r['event_id'] for r in rows]
    if sorted(ids)!=sorted(expected) or len(set(ids))!=len(ids):raise DemoError('Explanation IDs do not match the current itinerary. Nothing was displayed.')
    if data.get('data_mode')!=context['data_mode']:raise DemoError('Explanation source mode does not match its input.')
    if not isinstance(data.get('summary'),str) or not data['summary'].strip():raise DemoError('Missing explanation summary.')
    for key in ('warnings','tradeoffs'):
        if not isinstance(data.get(key),list) or any(not isinstance(x,str) for x in data[key]):raise DemoError('Malformed explanation notes.')
    if not isinstance(data.get('llm'),dict) or data['llm'].get('source') not in ('fixture','openai'):raise DemoError('Explanation did not identify its model source.')
    return data
