"""Deterministic, bounded greedy planning. Never calls an LLM or invents events."""
from collections import Counter
import re
from datetime import date as Date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.events import CATEGORIES, NY, EventService, aware_time, get_event_service

router=APIRouter(tags=['planning'])
CLOCK=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$'


def utc_now(): return datetime.now(timezone.utc)


def boundary(day, clock):
    naive=datetime.combine(day,time.fromisoformat(clock))
    candidates=[]
    for fold in (0,1):
        local=naive.replace(tzinfo=NY,fold=fold)
        back=local.astimezone(timezone.utc).astimezone(NY)
        if back.replace(tzinfo=None)==naive:candidates.append(local)
    if not candidates:raise ValueError('Available time falls in a nonexistent daylight-saving interval.')
    if len({c.utcoffset() for c in candidates})>1:
        raise ValueError('Available time is ambiguous during daylight-saving fallback; choose another time.')
    return candidates[0].astimezone(timezone.utc)


class Constraints(BaseModel):
    model_config=ConfigDict(extra='forbid')
    city: Literal['New York']='New York'
    date: Date
    timezone: Literal['America/New_York']='America/New_York'
    available_start: str=Field(default='09:00',pattern=CLOCK)
    available_end: str=Field(default='23:00',pattern=CLOCK)
    ticket_budget_usd: float | None=Field(default=None,ge=0,le=10000,allow_inf_nan=False)
    strict_budget: bool=False

    @model_validator(mode='after')
    def validate_window(self):
        if self.available_start>=self.available_end:raise ValueError('Choose a start before the end on the same day; overnight windows are not supported.')
        boundary(self.date,self.available_start);boundary(self.date,self.available_end)
        if self.strict_budget and self.ticket_budget_usd is None:raise ValueError('Strict budget requires ticket_budget_usd.')
        return self


class Preferences(BaseModel):
    model_config=ConfigDict(extra='forbid')
    preferred_categories: list[str]=Field(default_factory=lambda:['concerts','performing-arts','sports','festivals','community'],min_length=1,max_length=7)
    keywords: list[str]=Field(default_factory=list,max_length=10)
    preferred_time_period: Literal['morning','afternoon','evening'] | None=None
    pace: Literal['relaxed','balanced','busy']='balanced'

    @field_validator('preferred_categories')
    @classmethod
    def categories(cls,items):
        values=sorted(set(x.strip() for x in items))
        if not values or any(x not in CATEGORIES for x in values):raise ValueError('Unsupported event category.')
        return values

    @field_validator('keywords')
    @classmethod
    def keywords_clean(cls,items):
        if any(len(x)>80 for x in items):raise ValueError('Keywords must be at most 80 characters.')
        return list(dict.fromkeys(x.strip().casefold() for x in items if x.strip()))


class PlanRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    constraints: Constraints
    preferences: Preferences=Field(default_factory=Preferences)
    excluded_event_ids: list[str]=Field(default_factory=list,max_length=250)
    transfer_buffer_minutes: int=Field(default=30,ge=0,le=180)
    allow_estimated_durations: bool=False
    estimated_duration_minutes: int=Field(default=120,ge=30,le=480)
    max_events: int=Field(default=3,ge=1,le=6)
    max_pages: int=Field(default=3,ge=1,le=5)
    radius_km: int=Field(default=30,ge=1,le=50)
    output_language: Literal['en','zh']='en'

    @field_validator('excluded_event_ids')
    @classmethod
    def ids(cls,items):
        if any(not x.strip() or len(x)>200 for x in items):raise ValueError('Invalid excluded event ID.')
        return list(dict.fromkeys(x.strip() for x in items))


def money(value):
    try:
        result=Decimal(str(value))
        if not result.is_finite() or result<0:return None
        return result.quantize(Decimal('0.01'))
    except (InvalidOperation,ValueError):return None


def verified_price(event):
    # PredictHQ currently normalizes every price as unavailable. Future sources
    # must explicitly verify a price; predicted spend/indicative ranges do not count.
    return money(event.get('price')) if event.get('price_status')=='verified' and event.get('price') is not None else None


_SHOWTIME=re.compile(r'\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b(?:matinee|evening|night|late|early)\s+(?:show|performance)\b')


def _norm(text):
    return ' '.join(re.sub(r'[^\w]+',' ',str(text or '').casefold()).split())


def show_key(event):
    """Identity of a show across its performances on one day, or None when it cannot be established safely.

    Uses the provider's event-group (series) ID when present. Otherwise falls back to the title without
    clock times plus a known place (venue ID, venue name or street address). Events without any place
    information are never merged, so unrelated events that merely share a title stay separate."""
    if event.get('series_id'):return ('series',event['series_id'])
    title=_norm(_SHOWTIME.sub(' ',str(event.get('title') or '').casefold()))
    place=event.get('venue_id') or _norm(event.get('venue')) or _norm(event.get('address'))
    return ('title_place',title,place) if title and place else None


def keyword_status(keywords,hits):
    """Per-event keyword result of the planner's own substring match (title + description), never the model's."""
    return 'not_requested' if not keywords else 'matched' if hits else 'unmatched'


def preference_coverage(p,events,eligible,chosen,rejected,source):
    """For each selected category and keyword: was it retrieved, did it fit the constraints, was it chosen.

    Lets the response say *why* a stated interest is missing instead of silently substituting other events."""
    reasons={x['event_id']:x['reasons'] for x in rejected}
    chosen_ids={x['event']['id'] for x in chosen};eligible_ids={e['id'] for e in eligible}
    truncated=bool(source.get('search_truncated'))

    def status(pool):
        ids=[e['id'] for e in pool]
        top=Counter(r for i in ids if i in reasons for r in reasons[i] if r!='category_not_selected')
        entry={'retrieved':len(ids),'fit_constraints':sum(i in eligible_ids for i in ids),
               'selected':sum(i in chosen_ids for i in ids)}
        if entry['selected']:entry['status']='selected'
        elif not ids:entry['status']='not_retrieved_search_truncated' if truncated else 'not_retrieved'
        elif not entry['fit_constraints']:entry['status']='none_fit_constraints';entry['main_reasons']=dict(top.most_common(3))
        else:entry['status']='not_selected'
        return entry

    def text(e):return (str(e.get('title',''))+' '+str(e.get('description',''))).casefold()
    return {'categories':{c:status([e for e in events if e.get('category')==c]) for c in p.preferred_categories},
            'keywords':{k:status([e for e in events if k in text(e)]) for k in p.keywords},
            'search_truncated':truncated,'retrieved_count':len(events)}


def coverage_warnings(cov,multi_category):
    out=[];n=cov['retrieved_count']
    scope=(f'among the {n} events retrieved (the search stopped at the page limit, so later events may exist)'
           if cov['search_truncated'] else f'among the {n} events the provider returned for this date, window and radius')
    for kind,items in (('category',cov['categories']),('keyword',cov['keywords'])):
        for name,e in items.items():
            label=f'"{name}" {kind}'
            if e['status'] in ('not_retrieved','not_retrieved_search_truncated'):
                out.append(f'No match for the {label} {scope}; it is not represented in this plan.')
            elif e['status']=='none_fit_constraints':
                main=', '.join(e.get('main_reasons',{})) or 'constraints'
                out.append(f'{e["retrieved"]} event(s) matched the {label}, but none fit your constraints (mainly: {main}).')
            elif e['status']=='not_selected' and (kind=='keyword' or multi_category):
                out.append(f'Events matching the {label} were available but other events were chosen.')
    if multi_category and any(e['status']!='selected' for e in cov['categories'].values()):
        out.append('Selected categories are alternatives: the planner does not guarantee one event per category or any order between them.')
    return out


def build_plan(request,events,source,now=None):
    now=now or utc_now()
    c=request.constraints;p=request.preferences
    begin=boundary(c.date,c.available_start);finish=boundary(c.date,c.available_end)
    buffer=request.transfer_buffer_minutes+(30 if p.pace=='relaxed' else 0)
    cap=min(request.max_events,{'relaxed':2,'balanced':3,'busy':6}[p.pace])
    excluded=set(request.excluded_event_ids)
    eligible=[];candidates=[];rejected=[];seen=set()
    for event in events:
        eid=event.get('id');reasons=[]
        if eid in seen:continue
        seen.add(eid)
        if eid in excluded:reasons.append('excluded_by_user')
        if event.get('category') not in p.preferred_categories:reasons.append('category_not_selected')
        start=aware_time(event.get('start_local'));end=aware_time(event.get('end_local'))
        if start:start=start.astimezone(timezone.utc)
        if end:end=end.astimezone(timezone.utc)
        if not start or event.get('time_confidence')!='as_reported_by_provider':reasons.append('uncertain_start_time')
        if start and start.astimezone(NY).date()!=c.date:reasons.append('wrong_local_date')
        if start and start<now:reasons.append('already_started')
        estimated=False
        if not end:
            if start and request.allow_estimated_durations:
                end=start+timedelta(minutes=request.estimated_duration_minutes);estimated=True
            else:reasons.append('missing_end_time')
        if start and end and end<=start:reasons.append('invalid_event_interval')
        if start and end and (start<begin or end>finish):reasons.append('outside_available_hours')
        price=verified_price(event)
        budget=money(c.ticket_budget_usd) if c.ticket_budget_usd is not None else None
        if c.strict_budget and price is None:reasons.append('price_not_verified')
        if price is not None and budget is not None and price>budget:reasons.append('over_ticket_budget')
        if reasons:
            rejected.append({'event_id':eid,'reasons':reasons});continue
        text=(str(event.get('title',''))+' '+str(event.get('description',''))).casefold()
        hits=[word for word in p.keywords if word in text]
        hour=start.astimezone(NY).hour
        period='morning' if 5<=hour<12 else 'afternoon' if 12<=hour<18 else 'evening' if hour>=18 else None
        score=len(hits)*10+(2 if p.preferred_time_period and period==p.preferred_time_period else 0)
        eligible.append(event)
        candidates.append({'event':event,'start':start,'end':end,'estimated':estimated,
                           'price':price,'score':score,'keyword_hits':hits})
    # A transparent heuristic, not an optimal schedule or live route calculation.
    candidates.sort(key=lambda x:(-x['score'],x['end'],x['start'],x['event']['id']))
    chosen=[];unselected=[];known_subtotal=Decimal('0');shows={}
    budget=money(c.ticket_budget_usd) if c.ticket_budget_usd is not None else None
    for item in candidates:
        reason=None;key=show_key(item['event'])
        if key is not None and key in shows:
            unselected.append({'event_id':item['event']['id'],'reason':'same_show_other_time',
                               'same_show_as':shows[key]['event']['id']});continue
        if len(chosen)>=cap:reason='pace_or_event_limit'
        elif item['price'] is not None and budget is not None and known_subtotal+item['price']>budget:reason='combined_ticket_budget'
        elif any(not (item['end']+timedelta(minutes=buffer)<=old['start'] or
                      old['end']+timedelta(minutes=buffer)<=item['start']) for old in chosen):reason='time_or_buffer_conflict'
        if reason:
            unselected.append({'event_id':item['event']['id'],'reason':reason});continue
        chosen.append(item)
        if key is not None:shows[key]=item
        if item['price'] is not None:known_subtotal+=item['price']
    chosen.sort(key=lambda x:(x['start'],x['event']['id']))
    by_id={x['event']['id']:x for x in candidates}
    items=[]
    for index,item in enumerate(chosen):
        items.append({'event_id':item['event']['id'],'title':item['event']['title'],
            'planned_start':item['start'].astimezone(NY).isoformat(),
            'planned_end':item['end'].astimezone(NY).isoformat(),
            'end_time_estimated':item['estimated'],'venue':item['event'].get('venue'),
            'source_url':item['event'].get('source_url'),'matched_keywords':item['keyword_hits'],
            'keyword_match_status':keyword_status(p.keywords,item['keyword_hits']),
            'address':item['event'].get('address'),'latitude':item['event'].get('latitude'),
            'longitude':item['event'].get('longitude'),
            'other_showtimes':[{'event_id':x['event_id'],'start_local':by_id[x['event_id']]['event'].get('start_local')}
                               for x in unselected if x.get('same_show_as')==item['event']['id']],
            'selection_score':item['score'],
            'gap_from_previous_minutes':round((item['start']-chosen[index-1]['end']).total_seconds()/60,2) if index else None})
    all_prices_verified=bool(chosen) and all(x['price'] is not None for x in chosen)
    total=float(known_subtotal) if all_prices_verified else None
    unique=len({i['event_id'] for i in items})==len(items)
    time_ok=all(begin<=x['start']<x['end']<=finish and x['start']>=now for x in chosen)
    buffer_ok=all(a['end']+timedelta(minutes=buffer)<=b['start'] for a,b in zip(chosen,chosen[1:]))
    in_categories=all(x['event'].get('category') in p.preferred_categories for x in chosen)
    assert unique and time_ok and buffer_ok and in_categories
    if c.strict_budget:assert not chosen or (all_prices_verified and budget is not None and known_subtotal<=budget)
    ids=[i['event_id'] for i in items]
    itinerary={'event_ids':ids,'items':items,
        'time_constraints_passed':bool(chosen) and time_ok and buffer_ok,
        'budget_verified':all_prices_verified and budget is not None and known_subtotal<=budget,
        'known_ticket_subtotal_usd':float(known_subtotal),'total_ticket_cost_usd':total,
        'has_unknown_ticket_prices':any(x['price'] is None for x in chosen),
        'has_estimated_end_times':any(x['estimated'] for x in chosen),
        'effective_transfer_buffer_minutes':buffer,'effective_max_events':cap,
        'validation_scope':'Provider-reported intervals plus explicitly allowed end-time estimates and fixed transfer buffers; not live travel, ticket availability or independent source verification.'}
    warnings=['No OpenAI request was made. This is rule-based selection, not AI recommendation.',
        'PredictHQ trial or subscription coverage can limit returned records even when a request succeeds.',
        'Fixed transfer buffers do not guarantee real travel times. Confirm event details before attending.',
        'Keyword and time-period preferences are soft ranking signals; they do not override available hours.',
        'This greedy heuristic is not guaranteed to find the best itinerary.']
    if source.get('search_truncated'):warnings.append('The candidate page limit was reached; later provider results may be missing.')
    if not c.strict_budget:warnings.append('Unknown ticket prices are permitted. This plan does not guarantee budget compliance.')
    if any(x['estimated'] for x in chosen):warnings.append('Some end times are estimates, not source-confirmed durations.')
    coverage=preference_coverage(p,list({e.get('id'):e for e in events}.values()),eligible,chosen,rejected,source)
    warnings.extend(coverage_warnings(coverage,len(p.preferred_categories)>1))
    no_hit=[x for x in chosen if p.keywords and not x['keyword_hits']]
    if no_hit:
        coverage['selected_without_keyword_match']=[x['event']['id'] for x in no_hit]
        warnings.append(f'{len(no_hit)} of the {len(chosen)} selected events match none of your keywords '
                        f'({", ".join(p.keywords)}); they only fill remaining time within your selected categories.')
    if not chosen:warnings.append('No itinerary could be formed from the retrieved eligible records. Review rejection counts or relax constraints; no events were invented.')
    if source.get('cached_pages',0):warnings.append('Some provider results came from the five-minute cache.')
    if c.strict_budget and not chosen and any('price_not_verified' in x['reasons'] for x in rejected):
        warnings.append('Strict budget excludes events without verified prices; PredictHQ currently supplies no verified prices in this integration.')
    llm={'data_mode':'live_provider','preferences':p.model_dump(),
         'constraints':c.model_dump(mode='json'),
         'eligible_events':[x['event'] for x in chosen],
         'validated_itinerary':itinerary,'output_language':request.output_language}
    return {'status':'ok' if chosen else 'empty','request':request.model_dump(mode='json'),
        'source':source,'eligible_events':eligible,'validated_itinerary':itinerary,
        'rejected_events':rejected,'rejection_counts':dict(Counter(reason for x in rejected for reason in x['reasons'])),
        'unselected_events':unselected,'preference_coverage':coverage,'warnings':warnings,'llm_context':llm,
        'generated_at':utc_now().isoformat()}


@router.post('/plan')
def create_plan(request:PlanRequest,events:EventService=Depends(get_event_service)):
    now=utc_now()
    if request.constraints.date<now.astimezone(NY).date():
        raise HTTPException(422,'Choose today or a future date for live planning.')
    candidates=[];seen=set();pages=[];more=False
    for page in range(request.max_pages):
        data=events.search(request.constraints.date,request.preferences.preferred_categories,None,
            request.radius_km,50,page,available_start=request.constraints.available_start,
            available_end=request.constraints.available_end)
        pages.append({'page':page,'returned_count':data['returned_count'],'cached':data['cached'],
                      'fetched_at':data['fetched_at'],'upstream_total':data['upstream_total'],
                      'skipped_count':data['skipped_count']})
        for event in data['events']:
            if event['id'] not in seen:candidates.append(event);seen.add(event['id'])
        more=data['has_more']
        if not more:break
    keyword_pages=[]
    if more:
        # The page cap can cut off later events; look up each stated keyword directly (one page each).
        for word in request.preferences.keywords[:3]:
            data=events.search(request.constraints.date,request.preferences.preferred_categories,word,
                request.radius_km,50,0,available_start=request.constraints.available_start,
                available_end=request.constraints.available_end)
            added=0
            for event in data['events']:
                if event['id'] not in seen:candidates.append(event);seen.add(event['id']);added+=1
            keyword_pages.append({'keyword':word,'returned_count':data['returned_count'],'added':added,
                                  'cached':data['cached'],'fetched_at':data['fetched_at']})
    source={'provider':'PredictHQ','pages':pages,'keyword_pages':keyword_pages,'retrieved_count':len(candidates),
        'cached_pages':sum(p['cached'] for p in pages),'search_truncated':more,
        'candidate_scope':'Active events starting in the selected local time window, within radius; capped pages, not all city events.'}
    # Evaluate against the current clock after retrieval, too.
    return build_plan(request,candidates,source,now=utc_now())
