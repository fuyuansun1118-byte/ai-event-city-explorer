# Parallel development contracts

- `plan_request.schema.json`: generated from the FastAPI request model, including input bounds.
- `plan_request.example.json`: synthetic example; replace its date before live use.
- `llm_explanation_request.example.json`: synthetic grounded explanation context matching `/plan`'s `llm_context` envelope.
- `llm_explanation_response.example.json`: proposed LLM teammate response; that service is not implemented here.

All example activities are fictional fixtures, not real listings. The example's missing price and source URL are intentional. Runtime context includes only source records for selected events, plus planned intervals and any estimated-end flags. LLM explanations must preserve these caveats and reference only selected IDs.

Full integration responsibilities: `docs/04_PLANNING_AND_LLM_HANDOFF_ZH.md`.
