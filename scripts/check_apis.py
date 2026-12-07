"""Offline by default. --live makes one request per configured provider."""
import argparse
import os
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import credential_status
from app.providers import probe_ticketmaster, probe_predicthq, probe_openai, ProviderError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Send real requests; the LLM request may incur API usage charges.')
    parser.add_argument('--provider', choices=['predicthq','ticketmaster'],
                        default=os.getenv('EVENT_PROVIDER','predicthq'))
    parser.add_argument('--events-only', action='store_true', help='Check only the event provider; do not call OpenAI.')
    args = parser.parse_args()
    result = {'mode': 'live' if args.live else 'offline', 'configuration': credential_status(),
              'live_requested': args.live}
    if args.live:
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            probes = [(args.provider, probe_predicthq if args.provider == 'predicthq' else probe_ticketmaster)]
            if not args.events_only: probes.append(('openai',probe_openai))
            for name, probe in probes:
                try: result[name] = {'ok': True, **probe(client)}
                except ProviderError as exc: result[name] = {'ok': False, 'message': str(exc)}
        result['events_verified'] = result[args.provider].get('event_found', False)
        result['selected_checks_passed'] = result['events_verified'] and (args.events_only or result['openai']['ok'])
        result['both_verified'] = result['events_verified'] and not args.events_only and result['openai']['ok']
    else:
        result['both_verified'] = False
        result['note'] = 'No external request was sent. Add credentials locally, then use --live.'
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not args.live or result.get('selected_checks_passed',False) else 1


if __name__ == '__main__':
    raise SystemExit(main())
