# First version scope

Status: scope agreed as implementation starting point, not a completed application.

- City: New York, United States; local timezone America/New_York.
- One date per request. Inputs: date, interests/free-text preferences, available hours, per-person ticket budget in USD, excluded event IDs.
- Outputs planned: real event shortlist, non-conflicting itinerary, explanations, source links, missing-data labels, and revision after preference changes.
- Data: PredictHQ is the current primary provider, verified for sample real NYC queries; Ticketmaster is an optional fallback awaiting account approval. Coverage and required source links/prices must be verified before the final data-source decision. Update the proposal when that decision is confirmed.
- LLM: OpenAI Responses API initially; model configurable in OPENAI_MODEL.
- Hard constraints belong in Python. LLM recommendations must reference eligible source IDs and pass validation.
- Missing prices: exclude from strict-budget plans unless explicitly included; never claim confirmed total costs from indicative ranges.
- Missing end times: label estimated durations. Missing or uncertain start times: exclude from scheduled plans.
- Configurable transfer buffer; no claim of live travel time, hotel/restaurant planning, booking or ticket purchasing.
- Before finalization, recheck source listing information; details may change.

## Acceptance criteria for later application
1. Complete input -> real search -> eligible events -> valid itinerary -> revision flow.
2. No invented event IDs, dates, prices or links.
3. Explain empty results and unverified costs.
4. Docker-hosted FastAPI callable on another computer.
5. Real recorded comparison on approximately 20 scenarios; final report and presentation.

## Current implementation boundary

GET /events and POST /plan retrieve real PredictHQ records and are connected to the Streamlit page. Rules handle available hours, uncertain times, opt-in duration estimates, fixed buffers, verified-vs-unknown prices, pace and event-exclusion revisions. Sample live generation/revision and strict-budget empty results are verified; see docs/planning_verification.json. The search is page-bounded and is not guaranteed complete or optimal. LLM interpretation/explanation remains a separate teammate task, with JSON fixtures in contracts/. Docker execution and final evaluation/report/presentation remain pending. No booking or true travel-time guarantee is made.
