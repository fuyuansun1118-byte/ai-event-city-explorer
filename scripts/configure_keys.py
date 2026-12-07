"""Collect credentials locally with hidden terminal input; never echo secrets."""
import argparse
import getpass
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
target = root / '.env'
values = dict(dotenv_values(target)) if target.exists() else {}
parser = argparse.ArgumentParser()
parser.add_argument('--provider', choices=['predicthq','ticketmaster'], default=values.get('EVENT_PROVIDER') or 'predicthq')
args = parser.parse_args()
values['EVENT_PROVIDER'] = args.provider
event_key = 'PREDICTHQ_API_TOKEN' if args.provider == 'predicthq' else 'TICKETMASTER_API_KEY'
for name in [event_key, 'OPENAI_API_KEY']:
    value = getpass.getpass(f'{name} (hidden; Enter keeps existing value): ').strip()
    if value:
        if any(c in value for c in '\n\r\x00') or not all(c.isalnum() or c in '-_.' for c in value):
            raise SystemExit('Unexpected credential characters; nothing was saved.')
        values[name] = value
values['OPENAI_MODEL'] = values.get('OPENAI_MODEL') or 'gpt-4.1-mini'
values['API_BASE_URL'] = values.get('API_BASE_URL') or 'http://127.0.0.1:8000'
keys = ['EVENT_PROVIDER','PREDICTHQ_API_TOKEN','TICKETMASTER_API_KEY','OPENAI_API_KEY','OPENAI_MODEL','API_BASE_URL']
with target.open('w') as f:
    os.chmod(target, 0o600)
    for key in keys:
        value = values.get(key) or ''
        if '\n' in value or '\r' in value: raise SystemExit('Invalid configuration value.')
        f.write(f'{key}={value}\n')
print('Saved local .env. No secrets were printed. Run python scripts/check_apis.py --live --events-only next.')
