"""PredictHQ search, deterministic single-day planning, and grounded LLM preferences/explanations."""
from fastapi import FastAPI
from app.config import credential_status
from app.events import get_event_service, router as events_router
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


# Reproducible experiments: replay saved event files instead of calling PredictHQ.
from app.snapshot import SnapshotEventService, snapshot_paths_from_env  # noqa: E402

_snapshot_paths = snapshot_paths_from_env()
if _snapshot_paths:
    _snapshot_service = SnapshotEventService(_snapshot_paths)
    app.dependency_overrides[get_event_service] = lambda: _snapshot_service


@app.get('/experiment/status')
def experiment_status():
    """Which event data /events and /plan are using right now (live provider or saved snapshots)."""
    if not _snapshot_paths:
        return {'event_source': 'live_predicthq', 'snapshots': []}
    return {'event_source': 'snapshot_replay', 'snapshots': _snapshot_service.describe()}


# Public deployment: CORS, rate limits, daily model-call cap, optional access token (all off unless configured).
from app.deploy import install_deployment  # noqa: E402

install_deployment(app, event_source=lambda: 'snapshot_replay' if _snapshot_paths else 'live_predicthq')
