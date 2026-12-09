"""PredictHQ search, deterministic single-day planning, and grounded LLM preferences/explanations."""
from fastapi import FastAPI
from app.config import credential_status
from app.events import router as events_router
from app.planner import router as planner_router
from app.llm import install_error_handlers, router as llm_router

app = FastAPI(
    title='AI Event City Explorer', version='0.3.0',
    description='Search real PredictHQ events and generate a rule-based single-day itinerary.',
)


@app.get('/health')
def health():
    return {'status': 'ok', 'stage': 'rule_planning', 'city': 'New York',
            'timezone': 'America/New_York', 'live_apis_verified': False}


@app.get('/config/status')
def config_status():
    return credential_status() | {'note': 'Configured does not mean verified; run scripts/check_apis.py --live.'}


app.include_router(events_router)

app.include_router(planner_router)
app.include_router(llm_router)
install_error_handlers(app)
