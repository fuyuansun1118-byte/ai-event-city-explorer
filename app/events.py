"""Bounded PredictHQ search for one New York local calendar day."""
from collections import OrderedDict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import os
import threading
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
import httpx
from pydantic import BaseModel
from app.config import configured

NY = ZoneInfo('America/New_York')
CATEGORIES = ('concerts','performing-arts','sports','festivals','community','expos','conferences')
router = APIRouter(tags=['events'])


class Event(BaseModel):
    id: str
    title: str
    category: str
    description: str
    start_local: str
    end_local: str | None
    timezone: str = 'America/New_York'
    venue: str | None
    address: str | None
    latitude: float | None
    longitude: float | None
    time_confidence: str
    price: float | None = None
    price_status: str = 'unavailable'
    source: str = 'PredictHQ'
    source_event_id: str
    source_url: str | None
    # PredictHQ entity IDs (None when the source has none). series_id groups performances of the same
    # recurring show ("event-group" entity); venue_id identifies the venue entity.
    series_id: str | None = None
    venue_id: str | None = None


class SearchResult(BaseModel):
    provider: str = 'PredictHQ'
    city: str = 'New York'
    date: str
    timezone: str = 'America/New_York'
    radius_km: int
    categories: list[str]
    keyword: str | None
    available_start: str | None = None
    available_end: str | None = None
    page: int
    limit: int
    upstream_total: int | None
    returned_count: int
    skipped_count: int
    has_more: bool
    cached: bool
    fetched_at: str
    events: list[Event]
    notes: list[str]


def aware_time(value):
    if not isinstance(value, str): return None
    try:
        dt = datetime.fromisoformat(value.replace('Z','+00:00'))
        return dt if dt.tzinfo is not None else None
    except ValueError:
        return None


def normalize_event(row, day, categories):
    if not isinstance(row, dict): return None
    if not isinstance(row.get('id'), str) or not row['id']: return None
    if not isinstance(row.get('title'), str) or not row['title'].strip(): return None
    if row.get('state') != 'active' or row.get('category') not in categories: return None
    if row.get('country') != 'US': return None
    start = aware_time(row.get('start'))
    if start is None: return None
    start = start.astimezone(NY)
    if start.date() != day: return None
    end = aware_time(row.get('end'))
    end = end.astimezone(NY) if end else None
    if end and end <= start: end = None
    geo = row.get('geo') if isinstance(row.get('geo'), dict) else {}
    geometry = geo.get('geometry') if isinstance(geo.get('geometry'), dict) else {}
    coords = geometry.get('coordinates') if geometry.get('type') == 'Point' else None
    if not isinstance(coords,list) or len(coords)!=2: coords=row.get('location')
    lon=lat=None
    if isinstance(coords,list) and len(coords)==2:
        try:
            lon,lat=map(float,coords)
            if not (-180<=lon<=180 and -90<=lat<=90):lon=lat=None
        except (ValueError,TypeError):lon=lat=None
    entities=row.get('entities') if isinstance(row.get('entities'),list) else []
    venue=next((e for e in entities if isinstance(e,dict) and e.get('type')=='venue'),{})
    group=next((e for e in entities if isinstance(e,dict) and e.get('type')=='event-group'),{})
    address=geo.get('address') if isinstance(geo.get('address'),dict) else {}
    source_url=row.get('url')
    try:
        parsed=urlsplit(source_url) if isinstance(source_url,str) else None
        if not parsed or parsed.scheme not in ('https','http') or not parsed.netloc or parsed.username or parsed.password:source_url=None
    except ValueError:source_url=None
    if not row.get('timezone'):confidence='timezone_unconfirmed'
    elif start.hour==0 and start.minute==0 and start.second==0:confidence='time_may_be_unknown'
    else:confidence='as_reported_by_provider'
    return Event(id=row['id'],title=row['title'],category=row['category'],
        description=row.get('description') if isinstance(row.get('description'),str) else '',
        start_local=start.isoformat(),end_local=end.isoformat() if end else None,
        venue=venue.get('name'),address=address.get('formatted_address') or venue.get('formatted_address'),
        latitude=lat,longitude=lon,time_confidence=confidence,
        source_event_id=row['id'],source_url=source_url,
        series_id=group.get('entity_id') if isinstance(group.get('entity_id'),str) else None,
        venue_id=venue.get('entity_id') if isinstance(venue.get('entity_id'),str) else None).model_dump()


class EventService:
    def __init__(self, client_factory=None, ttl=300):
        self.client_factory=client_factory or (lambda: httpx.Client(timeout=25,trust_env=False,follow_redirects=False))
        self.ttl=ttl
        self.cache=OrderedDict()
        self.lock=threading.Lock()

    def search(self, day, categories, keyword, radius, limit, page, available_start=None, available_end=None):
        if not configured('PREDICTHQ_API_TOKEN'):
            raise HTTPException(503,'PredictHQ token is not configured on the backend.')
        token=os.environ['PREDICTHQ_API_TOKEN'].strip()
        fingerprint=hashlib.sha256(token.encode()).hexdigest()
        key=(fingerprint,day,tuple(categories),keyword,radius,limit,page,available_start,available_end)
        with self.lock:
            saved=self.cache.get(key)
            if saved and time.monotonic()-saved[0]<self.ttl:
                self.cache.move_to_end(key)
                return deepcopy(saved[1]) | {'cached': True}
            if saved: del self.cache[key]
        try:end=day+timedelta(days=1)
        except OverflowError:raise HTTPException(422,'Date is outside the supported range.') from None
        params={'within':f'{radius}km@40.7128,-74.0060','country':'US',
            'start.gte':day.isoformat(),'start.lt':end.isoformat(),'start.tz':'America/New_York',
            'category':','.join(categories),'state':'active','sort':'start','limit':limit,'offset':page*limit}
        if available_start: params['start.gte']=day.isoformat()+'T'+available_start+':00'
        if available_end: params['start.lt']=day.isoformat()+'T'+available_end+':00'
        if keyword:params['q']=keyword
        try:
            with self.client_factory() as client:
                response=client.get('https://api.predicthq.com/v1/events/',
                    headers={'Authorization':'Bearer '+token,'Accept':'application/json'},params=params)
        except httpx.TimeoutException:
            raise HTTPException(504,'PredictHQ request timed out. Try again later.') from None
        except httpx.RequestError:
            raise HTTPException(502,'Unable to connect to PredictHQ.') from None
        if response.status_code==429:
            raise HTTPException(429,'PredictHQ rate limit reached. Try again later.')
        if response.status_code in (401,403):
            raise HTTPException(503,'PredictHQ access was denied. Check the backend token and subscription.')
        if response.status_code!=200:
            raise HTTPException(502,'PredictHQ returned an unsuccessful response.')
        try:data=response.json()
        except ValueError:raise HTTPException(502,'PredictHQ returned unreadable data.') from None
        if not isinstance(data,dict) or not isinstance(data.get('results'),list):
            raise HTTPException(502,'PredictHQ returned unexpected data.')
        events=[];seen=set();skipped=0
        for row in data['results'][:limit]:
            try:event=normalize_event(row,day,categories)
            except (ValueError,TypeError):event=None
            if event is None or event['id'] in seen:
                skipped+=1;continue
            seen.add(event['id']);events.append(event)
        events.sort(key=lambda e:(e['start_local'],e['id']))
        notes=['Search matches event START dates, not every day of a multi-day event.',
            'Radius is measured from New York City center; nearby New Jersey events may be included.',
            'Prices and booking availability are unverified. Missing prices are not zero.',
            'Original listing links may be absent; retain the provider event ID for traceability.',
            'Times are provider-reported, not independently verified. Midnight starts may mean unknown times.']
        if not events:
            notes.append('No eligible events returned on this page. This may reflect no matches, filtered records or subscription coverage; it does not prove there are no activities in the city.')
        count=data.get('count')
        result=SearchResult(date=day.isoformat(),radius_km=radius,categories=categories,keyword=keyword,
            available_start=available_start,available_end=available_end,
            page=page,limit=limit,upstream_total=count if isinstance(count,int) else None,
            returned_count=len(events),skipped_count=skipped,has_more=bool(data.get('next')),
            cached=False,fetched_at=datetime.now(timezone.utc).isoformat(),events=events,notes=notes).model_dump()
        with self.lock:
            self.cache[key]=(time.monotonic(),deepcopy(result))
            self.cache.move_to_end(key)
            while len(self.cache)>128:self.cache.popitem(last=False)
        return result


service=EventService()

def get_event_service(): return service


@router.get('/events',response_model=SearchResult)
def search_events(
    date: date=Query(...,description='Event start date in America/New_York, YYYY-MM-DD'),
    category: str=Query('concerts,performing-arts,sports,festivals,community',max_length=200),
    keyword: str | None=Query(None,max_length=100),
    radius_km: int=Query(30,ge=1,le=50),
    limit: int=Query(20,ge=1,le=50),
    page: int=Query(0,ge=0,le=19),
    events: EventService=Depends(get_event_service),
):
    categories=sorted(set(c.strip() for c in category.split(',') if c.strip()))
    if not categories or any(c not in CATEGORIES for c in categories):
        raise HTTPException(422,'Use supported categories: '+', '.join(CATEGORIES))
    return events.search(date,categories,keyword.strip() or None if keyword else None,radius_km,limit,page)
