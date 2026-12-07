"""Stage 1-3 starter. Health/configuration only; search and planning come next."""
from fastapi import FastAPI
from app.config import credential_status

app = FastAPI(
    title='AI Event City Explorer', version='0.1.0',
    description='New York single-day event planning. Initial project scaffold.',
)


@app.get('/health')
def health():
    return {'status': 'ok', 'stage': 'scaffold', 'city': 'New York',
            'timezone': 'America/New_York', 'live_apis_verified': False}


@app.get('/config/status')
def config_status():
    return credential_status() | {'note': 'Configured does not mean verified; run scripts/check_apis.py --live.'}
