# AI Event City Explorer

A New York single-day ticketed-event planner. **Milestone: steps 1-3 (scope, API setup, project scaffold).** This is not yet a working event-search or itinerary application.

## Implemented
- Frozen initial scope in `docs/01_SCOPE.md`.
- FastAPI `/health` and credential-presence-only `/config/status`.
- Streamlit input shell with an honest disabled planning button.
- Hidden local credential entry and offline/live API checking scripts.
- Docker/Compose starter definitions; Docker execution is not yet verified.
- Tests using synthetic HTTP fixtures, not real events or model outputs.

## Repository

https://github.com/fuyuansun1118-byte/ai-event-city-explorer

## Recorded local verification

9 tests passed. FastAPI returned HTTP 200 from a running server. Streamlit AppTest rendered the UI and successfully called the real local backend. Evidence: `docs/verification.json`. No live provider checks or Docker execution have been completed.

## Local setup (Python 3.12)

From this project folder:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs or http://127.0.0.1:8000/health .
In another terminal, activate the same `.venv`, then:

```sh
python -m streamlit run ui/streamlit_app.py
```

Open http://localhost:8501 . Both servers start without API keys.

## API credentials

Follow `docs/02_API_SETUP_ZH.md`, then:

```sh
python scripts/configure_keys.py
python scripts/check_apis.py
python scripts/check_apis.py --live
```

Keep keys only in local `.env` or environment variables; never commit them. Blank `.env.example` is the shareable template. The default check makes no requests; `--live` makes a small real LLM call and a selected event-provider call. Configuration presence alone does not prove provider access. API probes catch HTTP/network errors without printing credentials or credential-bearing URLs.

## Tests

```sh
python -m pytest -q
```

## Container starter (not yet tested)

```sh
docker compose up --build
```

API: port 8000. UI: port 8501. `.env` is excluded from the image and passed only to the API service at runtime. Requires Docker Compose supporting optional `env_file` entries.

## Next work
1. Implement real `/events` retrieval, normalization and caching.
2. Add deterministic time/budget filtering and a scheduling validator.
3. Add LLM preference interpretation and grounded explanations.
4. Connect UI, add revision flow, verify Docker on a clean machine.
5. Run approximately 20 scenarios, then prepare report and 5-10 minute presentation.

No live data, model replies, evaluation metrics or completed provider checks are fabricated. Existing assignment repositories/branches are independent of this project.

## References
- Ticketmaster Discovery: https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/
- OpenAI Responses: https://developers.openai.com/api/reference/resources/responses/methods/create
- API onboarding: https://developers.openai.com/api/docs/quickstart

## PredictHQ token setup

PredictHQ is now the default event-provider candidate; real access remains unverified until a valid local token is supplied. Ticketmaster remains available as a fallback while its approval is pending.

Add `PREDICTHQ_API_TOKEN` to local `.env`, keeping `EVENT_PROVIDER=predicthq`, or use hidden terminal entry:

```sh
python scripts/configure_keys.py --provider predicthq
python scripts/check_apis.py --provider predicthq --live --events-only
```

The last command calls only PredictHQ, so it does not require OpenAI credentials or send an LLM request. It queries one sample of active events within 30 km of New York City for the next 30 local-calendar days. Empty results or old examples do not pass the check. Successful access to this query does not guarantee other dates, categories or regions. No prices or ticket links are invented.

PredictHQ documentation: https://docs.predicthq.com/api/events/search-events
