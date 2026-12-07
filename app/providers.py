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
