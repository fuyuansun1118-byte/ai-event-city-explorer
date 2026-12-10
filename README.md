# AI Event City Explorer

AI Event City Explorer plans a one day itinerary of real events in New York City. A user describes what they want in plain language (for example "evening jazz, relaxed pace"). A large language model turns that text into structured preferences, the user confirms them, a deterministic planner builds a schedule that respects hard time constraints, and the model then explains the plan using only the selected events. The backend checks every explanation for invented links, prices, times and budget claims before it is returned.

Value added over calling an LLM directly: the model never schedules events or touches the user's hard constraints, so every itinerary is guaranteed to fit the available time window, avoid overlaps and keep transfer buffers. Explanations are grounded in the real event data and rejected if they claim facts the data does not support.

Repository: https://github.com/fuyuansun1118-byte/ai-event-city-explorer
Branches: `main` is the final version (identical to `integration`).

## Quick start with Docker (for graders)

Requirements: Docker with Docker Compose, a PredictHQ API token and an OpenAI API key.

```sh
git clone https://github.com/fuyuansun1118-byte/ai-event-city-explorer.git
cd ai-event-city-explorer
cp .env.example .env
```

Open `.env` and fill in two values (`OPENAI_MODEL=gpt-4.1-mini` is already set):

```
PREDICTHQ_API_TOKEN=<your PredictHQ token>
OPENAI_API_KEY=<your OpenAI key>
```

Start the API and the web UI:

```sh
docker compose up --build
```

* API and interactive docs: http://localhost:8000/docs
* Web UI: http://localhost:8501

Which endpoints need which key:

| Endpoint | Purpose | Needs |
|---|---|---|
| `GET /health` | Service is up | nothing |
| `GET /config/status` | Shows which keys are configured (never the values) | nothing |
| `GET /events` | Search real events by date, category, keyword, radius | PredictHQ |
| `POST /plan` | Build a validated one day itinerary; also returns `llm_context` | PredictHQ |
| `POST /llm/preferences` | Free text to structured preferences plus clarification questions | OpenAI |
| `POST /llm/explanations` | Grounded explanation of a plan (send the `llm_context` from `/plan`) | OpenAI |
| `GET /llm/version` | Model, parameters and prompt versions | nothing |
| `GET /experiment/status` | Live data or saved snapshot replay | nothing |

Example requests (use today or a future date; PredictHQ only returns events for real dates):

```sh
curl http://localhost:8000/health

curl --get http://localhost:8000/events \
  --data-urlencode 'date=2026-12-20' \
  --data-urlencode 'category=concerts,performing-arts' \
  --data-urlencode 'limit=10'

curl -X POST http://localhost:8000/llm/preferences \
  -H 'Content-Type: application/json' \
  -d '{"user_text":"evening jazz, relaxed pace","constraints":{"date":"2026-12-20","available_start":"17:00","available_end":"23:00","ticket_budget_usd":80,"strict_budget":false}}'

curl -X POST http://localhost:8000/plan \
  -H 'Content-Type: application/json' \
  -d '{"constraints":{"date":"2026-12-20","available_start":"10:00","available_end":"23:00","ticket_budget_usd":100,"strict_budget":false},"max_pages":3}'
```

To get an explanation, copy the `llm_context` object from the `/plan` response and send it as the body of `POST /llm/explanations`. The easiest way to try the full flow is the web UI or the `/docs` page.

Without keys the containers still start and `/health`, `/config/status` and `/llm/version` respond; the event and LLM endpoints return a clear error message.

The UI and API accept requests in English or Chinese. Keywords are always normalized to English so they match the event data, and explanations can be returned in either language (`output_language`: `en` default, or `zh`).

## How it works

1. **Search** (`app/events.py`, `app/providers.py`): PredictHQ events within a radius of NYC, normalized to IDs, titles, categories, local times, venues and coordinates. Five minute cache.
2. **Preference understanding** (`app/llm.py`, `POST /llm/preferences`): OpenAI Responses API with a strict JSON schema. The model returns categories, English keywords, time of day, pace, event count and clarification questions. The backend validates the output, retries once on invalid output, and always requires the user to confirm before planning.
3. **Planning** (`app/planner.py`, `POST /plan`): a deterministic greedy planner. It prioritizes keyword matches and the preferred time of day, then earlier finishing events. Hard checks: available hours, no overlap, transfer buffer (relaxed pace adds 30 minutes and caps at 2 events; balanced 3; busy 6). Events with unknown start times are excluded. The planner makes no model calls.
4. **Grounded explanation** (`app/llm.py`, `POST /llm/explanations`): the model explains only the selected events. The backend rejects outputs that mention unselected event IDs, invented links, prices, times or budget claims, and adds data based warnings (unknown ticket price, estimated end time, missing listing link).
5. **UI** (`ui/streamlit_app.py`): constraints, optional natural language input, confirmation, plan, revision by excluding events, and explanation.

## Evaluation

A rule based baseline (A, gold structured preferences) was compared with the full LLM assisted system (B) on 20 scenarios: 13 on one live PredictHQ snapshot (726 events, 12 December 2026) and 7 synthetic edge cases. Each method ran once per scenario (40 runs).

| Metric | A | B |
|---|---|---|
| Time constraints satisfied | 20/20 | 20/20 |
| Only input events used | 20/20 | 20/20 |
| Expected behaviour checks | 26/26 | 26/27 |
| Preference parsing, fields correct | | 81.7% |
| Explanations cite only selected events | | 17/17 |
| Median latency (live snapshot) | 0.016 s | 7.48 s |

Full results, failure analysis and limitations: `evaluation/summary.md`. Per case data and figures: `evaluation/results/` and `evaluation/figures/`. A revised prompt (v2) and a frozen blind test of 70 cases are reported there as exploratory follow ups. Commit IDs in older records map to `main` via `evaluation/COMMIT_MAP.md`.

Docker was verified with Docker 29.8.1 and Compose 5.5.1 (commit `e2db807`): both containers start and all endpoints return HTTP 200 with real PredictHQ and OpenAI calls. Record: `evaluation/docker_verification.json`; re check with `python scripts/docker_verify.py --mode live`.

## Local setup without Docker (Python 3.12)

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env          # then fill in the keys, or:
python scripts/configure_keys.py --provider predicthq
```

Terminal 1:

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2:

```sh
python -m streamlit run ui/streamlit_app.py
```

The browser never receives provider credentials; only the API reads `.env`. Do not commit `.env`.

`LLM_MODE=fixture` returns clearly labelled test replies for UI development without an OpenAI key; it was never used for evaluation.

## Tests

```sh
python -m pytest -q
```

171 offline tests (planner, events, LLM validation, experiment tooling, Streamlit UI). They use fixture model replies and make no paid calls.

Useful scripts:

* `scripts/check_apis.py`: check PredictHQ and OpenAI connectivity
* `scripts/llm_live_demo.py`: run the LLM pipeline from the command line
* `scripts/llm_usage_report.py`: token usage by model and task
* `scripts/run_experiment.py`, `scripts/export_results.py`, `scripts/blind_eval.py`: experiments
* `scripts/docker_verify.py`: Docker verification

## Data limitations

* Ticket prices are mostly missing in the data; they stay null, are never shown as free, and budget compliance is reported as "not confirmed".
* Original listing URLs are often missing; the source event ID is shown for traceability instead.
* Provider times are not independently verified; midnight starts are flagged as possibly unknown.
* Transfer time is a fixed buffer, not real travel time. Booking and availability are not checked.
* Searches are a radius around NYC, so some events may be outside city limits.
* Real event snapshots and full model outputs are kept out of the public repository (`evaluation/private/` is git ignored).

## Repository layout

```
app/           FastAPI backend: events, planner, LLM module, snapshot replay
ui/            Streamlit demo
tests/         offline tests
experiments/   scenarios, synthetic fixtures, blind test cases
evaluation/    published results, figures, verification records
scripts/       setup, demo, experiment and verification tools
contracts/     example JSON requests and schema
docs/          scope (English) and internal team handoff notes (Chinese)
```

## References

* PredictHQ Events API: https://docs.predicthq.com/api/events/search-events
* PredictHQ schema and midnight time caveat: https://github.com/predicthq/api-specs/blob/main/openapi/events-api.yaml
* OpenAI Responses API: https://developers.openai.com/api/reference/resources/responses/methods/create
