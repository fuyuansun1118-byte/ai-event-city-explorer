"""Minimal real-provider probes. No fabricated events or model replies."""
import os
from datetime import datetime, timedelta, timezone
import httpx
from app.config import configured


class ProviderError(Exception):
    pass


def _send(client, method, url, **kwargs):
    try:
        response = client.request(method, url, **kwargs)
    except httpx.RequestError:
        # Never print an exception containing Ticketmaster's credential-bearing URL.
        raise ProviderError('Network request failed; check your connection.') from None
    if not response.is_success:
        raise ProviderError(f'Provider returned HTTP {response.status_code}; check credentials, account access and quota.')
    try:
        return response.json()
    except ValueError:
        raise ProviderError('Provider returned an unreadable response.') from None


def probe_ticketmaster(client):
    if not configured('TICKETMASTER_API_KEY'):
        raise ProviderError('TICKETMASTER_API_KEY is not configured.')
    now = datetime.now(timezone.utc)
    data = _send(client, 'GET', 'https://app.ticketmaster.com/discovery/v2/events.json',
        params={'apikey': os.environ['TICKETMASTER_API_KEY'], 'city': 'New York',
                'countryCode': 'US', 'size': 1, 'sort': 'date,asc',
                'startDateTime': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                'endDateTime': (now + timedelta(days=90)).strftime('%Y-%m-%dT%H:%M:%SZ')})
    events = data.get('_embedded', {}).get('events', [])
    if not events:
        return {'authenticated': True, 'event_found': False,
                'note': 'Request succeeded but returned no events. Search acceptance remains pending.'}
    e = events[0]
    return {'authenticated': True, 'event_found': True,
            'event': {'id': e.get('id'), 'name': e.get('name'), 'url': e.get('url'),
                      'local_date': e.get('dates', {}).get('start', {}).get('localDate')}}


def probe_openai(client):
    for key in ['OPENAI_API_KEY', 'OPENAI_MODEL']:
        if not configured(key):
            raise ProviderError(f'{key} is not configured.')
    data = _send(client, 'POST', 'https://api.openai.com/v1/responses',
        headers={'Authorization': 'Bearer ' + os.environ['OPENAI_API_KEY']},
        json={'model': os.environ['OPENAI_MODEL'], 'input': 'Reply with only: Connection successful',
              'max_output_tokens': 128, 'store': False})
    text = ''.join(part.get('text', '') for item in data.get('output', [])
                   if item.get('type') == 'message' for part in item.get('content', [])
                   if part.get('type') == 'output_text')
    if data.get('status') != 'completed' or not text.strip():
        raise ProviderError('No completed text reply was returned; model connectivity remains unverified.')
    return {'authenticated': True, 'model': data.get('model'), 'reply': text}


def probe_predicthq(client):
    """Check one upcoming NYC query, not the account's entire subscription."""
    from zoneinfo import ZoneInfo
    if not configured('PREDICTHQ_API_TOKEN'):
        raise ProviderError('PREDICTHQ_API_TOKEN is not configured.')
    local_today = datetime.now(ZoneInfo('America/New_York')).date()
    end_date = local_today + timedelta(days=30)
    data = _send(client, 'GET', 'https://api.predicthq.com/v1/events/',
        headers={'Authorization': 'Bearer ' + os.environ['PREDICTHQ_API_TOKEN'],
                 'Accept': 'application/json'},
        params={'within': '30km@40.7128,-74.0060', 'country': 'US',
                'start.gte': local_today.isoformat(), 'start.lt': end_date.isoformat(),
                'start.tz': 'America/New_York', 'state': 'active',
                'category': 'concerts,festivals,performing-arts,sports,community,expos,conferences',
                'sort': 'start', 'limit': 3})
    if not isinstance(data, dict) or not isinstance(data.get('results'), list):
        raise ProviderError('Unexpected PredictHQ response; event access remains unverified.')
    events = []
    for row in data['results']:
        if not isinstance(row, dict) or not all(row.get(k) for k in ('id', 'title', 'start')):
            continue
        try:
            start = datetime.fromisoformat(row['start'].replace('Z', '+00:00'))
            if start.tzinfo is None: continue
            day = start.astimezone(ZoneInfo('America/New_York')).date()
        except (ValueError, TypeError):
            continue
        if not local_today <= day < end_date: continue
        events.append({k: row.get(k) for k in ('id','title','category','start','end','timezone')})
    result = {'authenticated': True, 'event_found': bool(events),
              'query': {'region': '30 km around New York City', 'from': local_today.isoformat(),
                        'until_exclusive': end_date.isoformat(), 'timezone': 'America/New_York'},
              'sample_events': events, 'ticket_prices': 'not verified or supplied by this probe'}
    if not events:
        result['note'] = ('Request succeeded but no usable upcoming NYC events were returned. '
                          'This may reflect no matches or subscription/trial coverage; '
                          'it does not prove New York event access. Check your PredictHQ plan settings.')
    return result
