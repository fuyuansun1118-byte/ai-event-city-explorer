"""PredictHQ-backed event search; itinerary planning comes next."""
from fastapi import FastAPI
from app.config import credential_status
from app.events import router as events_router

app = FastAPI(
    title='AI Event City Explorer', version='0.2.0',
    description='Search real PredictHQ events by New York local start date.',
)


@app.get('/health')
def health():
    return {'status': 'ok', 'stage': 'event_search', 'city': 'New York',
            'timezone': 'America/New_York', 'live_apis_verified': False}


@app.get('/config/status')
def config_status():
    return credential_status() | {'note': 'Configured does not mean verified; run scripts/check_apis.py --live.'}


app.include_router(events_router)
