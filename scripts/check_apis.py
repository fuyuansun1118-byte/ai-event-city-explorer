"""Offline by default. --live makes one request per configured provider."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import credential_status
from app.providers import probe_ticketmaster, probe_openai, ProviderError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Send real requests; the LLM request may incur API usage charges.')
    args = parser.parse_args()
    result = {'mode': 'live' if args.live else 'offline', 'configuration': credential_status(),
              'live_requested': args.live}
    if args.live:
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            for name, probe in [('ticketmaster', probe_ticketmaster), ('openai', probe_openai)]:
                try: result[name] = {'ok': True, **probe(client)}
                except ProviderError as exc: result[name] = {'ok': False, 'message': str(exc)}
        result['both_verified'] = (result['ticketmaster'].get('event_found', False)
                                   and result['openai']['ok'])
    else:
        result['both_verified'] = False
        result['note'] = 'No external request was sent. Add credentials locally, then use --live.'
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not args.live or result['both_verified'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
