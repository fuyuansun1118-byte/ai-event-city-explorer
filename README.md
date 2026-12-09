# AI Event City Explorer

Working milestone: **real PredictHQ event search for one New York local start date**. Itinerary generation, budget filtering and LLM recommendations are not implemented yet.

Repository: https://github.com/fuyuansun1118-byte/ai-event-city-explorer

## Available now

- FastAPI `GET /events`: date, category, keyword, radius and bounded pagination.
- Normalized event IDs, titles, categories, local times, available venues/addresses and coordinates.
- Five-minute per-process cache (up to 128 query pages), isolated when the token changes.
- Streamlit search page displaying real backend results and a JSON download.
- `/health`, safe `/config/status`, hidden credential entry and optional provider probes.
- Docker/Compose definitions. Container execution is not yet verified for this milestone.

Missing prices remain null. Missing original listing URLs remain null. Predicted event spending is never converted to a ticket price. Provider-reported times are not independently verified; midnight starts are flagged as potentially unknown. Nearby events may be outside NYC city limits because this is a radius query. Searches match the local START date, rather than all days an event is ongoing.

## Setup (Python 3.12)

```sh
git clone https://github.com/fuyuansun1118-byte/ai-event-city-explorer.git
cd ai-event-city-explorer
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

Fill in `PREDICTHQ_API_TOKEN` in local `.env` or enter it without echoing:

```sh
python scripts/configure_keys.py --provider predicthq
```

OpenAI is not required for event search. Skip its prompt with Enter if unavailable. Do not commit `.env` or put credentials into browser query strings.

## Start the backend and UI

Terminal 1, from the project folder with `.venv` activated:

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

API docs: http://127.0.0.1:8000/docs

Terminal 2, same project folder and environment:

```sh
python -m streamlit run ui/streamlit_app.py
```

UI: http://localhost:8501 . The UI calls FastAPI; the browser does not receive provider credentials.

Example backend query (replace the date as needed):

```sh
curl --get http://127.0.0.1:8000/events \
  --data-urlencode 'date=2026-12-10' \
  --data-urlencode 'category=concerts,performing-arts' \
  --data-urlencode 'radius_km=30' \
  --data-urlencode 'limit=20' \
  --data-urlencode 'page=0'
```

Read `docs/03_BACKEND_HANDOFF_ZH.md` for the full contract and error handling.

## Verification

```sh
python -m pytest -q
python scripts/check_apis.py --provider predicthq --live --events-only
```

25 offline tests passed. A running FastAPI instance returned 20 real events for 2026-12-10; the provider reported 344 total matches for the tested query. Cache repeat, input rejection and Streamlit-to-backend search were verified. This is one sample query, not proof of every region/date/category or full data accuracy. Evidence: `docs/verification.json`. No OpenAI request was made in this milestone; its last check failed due to insufficient API credits.

## Docker starter (not yet executed)

```sh
docker compose up --build
```

API: port 8000; UI: port 8501. `.env` is excluded from the image and passed only to the API service at runtime. Use a Docker Compose version supporting optional `env_file` entries.

## Data limitations

Empty results can reflect no matches or trial/subscription coverage. Five-minute cached data may be stale; source details and availability must be rechecked before finalizing a plan. Unknown times must not be treated as confirmed scheduling slots. Source event IDs provide traceability when original listing links are unavailable. The current data cannot guarantee verified-budget compliance or booking functionality. Real-provider snapshots are not included in the public repository.

## Next work

1. Validate candidate times and deterministic scheduling/transfer constraints.
2. Decide how to handle missing ticket prices and source listing links in the final scope.
3. Add LLM preference interpretation and grounded explanations once model access is available.
4. Add itinerary revision, verify Docker on a clean machine, and run approximately 20 evaluation scenarios.
5. Prepare the final report and presentation.

## Documentation

- `docs/01_SCOPE.md`: scope and implementation boundary.
- `docs/02_API_SETUP_ZH.md`: local credential setup.
- `docs/03_BACKEND_HANDOFF_ZH.md`: teammate deployment and API contract.
- PredictHQ API: https://docs.predicthq.com/api/events/search-events
- PredictHQ schema and midnight-time caveat: https://github.com/predicthq/api-specs/blob/main/openapi/events-api.yaml
- OpenAI Responses: https://developers.openai.com/api/reference/resources/responses/methods/create
