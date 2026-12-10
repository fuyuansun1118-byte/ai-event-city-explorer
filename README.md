# AI Event City Explorer

Working milestone: **connected demo with PredictHQ search, confirmed LLM preferences, rule-based planning/revision and grounded LLM explanations**. The planner itself makes no OpenAI calls.

Repository: https://github.com/fuyuansun1118-byte/ai-event-city-explorer

## Available now

- FastAPI `GET /events`: date, category, keyword, radius and bounded pagination.
- FastAPI `POST /plan`: provider retrieval, hard time checks, fixed buffers, opt-in estimated end times, missing-price rules, pace caps and excluded-ID revision.
- Downloadable `llm_context` and synthetic JSON contracts for the teammate implementing explanations.
- FastAPI `POST /llm/preferences` and `POST /llm/explanations` (included in this demo): OpenAI turns free text into soft preferences plus clarification questions without touching constraints, and explains `/plan`'s validated `llm_context` using only selected event IDs. Caveat warnings come from data, invented links/prices/times are rejected, and per-request token usage is logged. See `docs/05_LLM_MODULE_ZH.md`.
- Normalized event IDs, titles, categories, local times, available venues/addresses and coordinates.
- Five-minute per-process cache (up to 128 query pages), isolated when the token changes.
- Streamlit search page displaying real backend results and a JSON download.
- `/health`, safe `/config/status`, hidden credential entry and optional provider probes.
- Docker/Compose definitions, verified with Docker 29.8.1 / Compose 5.5.1: on the current code (2026-12-10, commit `e2db807`) the API and UI containers start and all endpoints return HTTP 200 with real PredictHQ and OpenAI calls; on the v1 code (commit `f7316e4`) the baseline also reproduced the formal experiment inside Docker. Record: `evaluation/docker_verification.json`; re-check with `python scripts/docker_verify.py --mode live`.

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

43 offline tests passed. A running FastAPI instance returned 20 real events for 2026-12-10; the provider reported 344 total matches for the tested query. Cache repeat, input rejection and Streamlit-to-backend search were verified. This is one sample query, not proof of every region/date/category or full data accuracy. Evidence: `docs/verification.json`. No OpenAI request was made in this milestone; its last check failed due to insufficient API credits.

## Docker starter (not yet executed)

```sh
docker compose up --build
```

API: port 8000; UI: port 8501. `.env` is excluded from the image and passed only to the API service at runtime. Use a Docker Compose version supporting optional `env_file` entries.

## Data limitations

Empty results can reflect no matches or trial/subscription coverage. Five-minute cached data may be stale; source details and availability must be rechecked before finalizing a plan. Unknown times must not be treated as confirmed scheduling slots. Source event IDs provide traceability when original listing links are unavailable. The current data cannot guarantee verified-budget compliance or booking functionality. Real-provider snapshots are not included in the public repository.

## Rule-based planning

The page includes availability, pace, ticket-budget strictness, transfer buffer and opt-in estimated durations. Optionally parse natural-language preferences, review and explicitly confirm them, then generate a rule-based plan and request its explanation. Select an event under exclusions and regenerate to revise. Editing inputs invalidates old plans and explanations without making model calls. See `docs/07_DEMO_UI_ZH.md` for the full walkthrough.

```sh
curl -X POST http://127.0.0.1:8000/plan \
  -H 'Content-Type: application/json' \
  -d '{"constraints":{"date":"2026-12-10","available_start":"10:00","available_end":"23:00","ticket_budget_usd":100,"strict_budget":false},"max_pages":3}'
```

Replace the date with today or a future date. At most 5 pages of 50 records are retrieved; a limit warning is returned when more results exist. Three real activities were scheduled from 150 retrieved records in the recorded 2026-12-10 sample. The page cap was reached, so this was **not** a complete search. Exclusion revision and strict-budget empty results were verified against the same cached data. UI generation/revision were tested against the running backend. See `docs/planning_verification.json`.

The deterministic greedy heuristic prioritizes keyword matches and a soft time-period preference, then earlier finishing activities. It is not an optimal or AI schedule. Unknown starts are excluded; estimates require opt-in. Relaxed pace adds 30 minutes to the requested buffer and caps selections at 2; balanced at 3, busy at 6. Conflicts and gaps use UTC elapsed time to handle daylight-saving transitions. Actual travel, booking and ticket availability are not verified.

`budget_verified=false` and `total_ticket_cost_usd=null` mean exactly that costs are unknown. Strict mode with the current unpriced PredictHQ records correctly produces an empty plan. No paid LLM request is needed.

## LLM module

```sh
python scripts/llm_live_demo.py --text "evening jazz, relaxed pace"   # real LLM calls only (no PredictHQ needed)
python scripts/llm_live_demo.py --with-plan --date YYYY-MM-DD           # full pipeline incl. PredictHQ + /plan
python scripts/llm_usage_report.py                                                       # token usage by model/task
```

Requires `OPENAI_API_KEY` and `OPENAI_MODEL` in `.env`. `LLM_MODE=fixture` returns clearly labelled test data for UI development without a key; never use it for evaluation. Contract, rules and error codes: `docs/05_LLM_MODULE_ZH.md`.

## Experiments (branch `feature/experiments`)

20 scenarios (`experiments/scenarios.json`), fixed event snapshots (`scripts/capture_snapshot.py`, replayed via `EVENT_SNAPSHOT_PATHS`), and an A/B runner (`scripts/run_experiment.py`) that exports per-run JSONL, summary CSVs and a manual review sheet. Group A = structured input + rule planner, no LLM; group B = LLM parsing + confirmation + same planner + LLM explanation, on the same snapshot. Design and run instructions: `docs/06_EXPERIMENT_ZH.md`.

## Next work

1. Run the core experiments on a frozen integrated version; preserve source snapshots and model/prompt versions.
2. Confirm final handling of missing ticket prices and original listing links, and update the proposal accordingly.
3. Verify Docker on a clean machine; use the integrated demo to check both LLM routes.
4. Run approximately 20 actual evaluation scenarios, then prepare report and presentation.

## Documentation

- `docs/01_SCOPE.md`: scope and implementation boundary.
- `docs/02_API_SETUP_ZH.md`: local credential setup.
- `docs/03_BACKEND_HANDOFF_ZH.md`: teammate deployment and search API contract.
- `docs/04_PLANNING_AND_LLM_HANDOFF_ZH.md`: rule planning and LLM integration responsibilities.
- `contracts/`: shareable synthetic JSON examples and request schema.
- PredictHQ API: https://docs.predicthq.com/api/events/search-events
- PredictHQ schema and midnight-time caveat: https://github.com/predicthq/api-specs/blob/main/openapi/events-api.yaml
- OpenAI Responses: https://developers.openai.com/api/reference/resources/responses/methods/create

## Connected demo verification

114 offline tests passed, including Streamlit interaction tests and real FastAPI route contracts with fixture model replies. No paid model calls were made for this UI change. The teammate’s sanitized real-call evidence is in `docs/llm_verification.json`; Docker execution remains to be verified. Demo instructions: `docs/07_DEMO_UI_ZH.md`.
