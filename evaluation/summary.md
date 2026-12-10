# Experiment summary: rule baseline (A) vs. full LLM-assisted system (B)

Formal run `20261209_201342_formal`, executed 2026-12-09 20:13–20:16 ET. All numbers below are computed by
`scripts/export_results.py` from the per-case files in `evaluation/results/20261209_201342_formal/`
(`cases.csv`, `llm_calls.csv`, `parse_scores.csv`); the script re-derives `metrics.json` from those CSVs and
the check passed. Version details: `evaluation/run_manifest.json`. Command used:

```sh
python scripts/export_results.py evaluation/private/runs/20261209_201342_formal --input-price 0.40 --output-price 1.60 \
  --price-source https://developers.openai.com/api/docs/models/gpt-4.1-mini --price-checked 2026-12-09 \
  --run-os "macOS (Apple silicon MacBook Air), Python venv" --run-packages '<versions from the run machine>'
```

## 1. What was run

| Item | Value |
|---|---|
| Cases | 20 scenarios (`experiments/scenarios.json` v2026-12-09.1), 4 per type: ordinary planning, preference understanding, time constraints, missing information & budget, revision & empty result |
| Methods | A and B on every case → **40 method runs**, 1 repetition each; all 40 completed |
| Event data | 13 cases on one **live PredictHQ snapshot** for 2026-12-12 (726 events, all 7 categories, 30 km around NYC, captured 2026-12-10 01:12 UTC, sha256 `d3c92118…`); 7 cases on **synthetic fixtures** (fictional events, one date per case). Reported separately. |
| Model | OpenAI Responses API, configured `gpt-4.1-mini`, returned `gpt-4.1-mini-2025-04-14`; strict JSON-schema output, `max_output_tokens` 1500, temperature = provider default, `store=false`, up to 2 attempts per call |
| Prompt versions | preferences `a12e0c38c94b96a9`, explanations `5481fe0c7886375f` (hash of instructions + schema) |
| Code | branch `feature/experiments`, commit `fc655c2`, no uncommitted tracked changes. This commit contains the price-claim and availability-window validation fixes (`7cf7322`). |
| Execution | The formal run used the in-process FastAPI `TestClient` on a MacBook (Python 3.13.9). Docker was verified separately afterwards (see below). |
| LLM mode | Real OpenAI calls; `LLM_MODE=fixture` was not set (manifest `dry_run_fixture_llm: false`, every call `source: openai`). |

**Docker verification** (`evaluation/docker_verification.json`, Docker 29.8.1, Compose 5.5.1, macOS arm64):
(1) normal mode – re-checked on 2026-12-10 with the current code (commit `e2db807`, clean tree; preference prompt
`d56bd5eba14370b1`, i.e. v2 prompt plus the backend guards). The API and Streamlit containers started from
`docker compose up --build`; `/health`, `/config/status`, `/llm/version`, `/events`, `/plan`, `/llm/preferences`,
`/llm/explanations` and the UI all returned HTTP 200, with real PredictHQ requests (`/events` 964 ms, `/plan` 2019 ms)
and real gpt-4.1-mini calls. (An earlier normal-mode check on the v1 code, commit `f7316e4`, also passed; it is kept in
git history.)
(2) experiment mode – checked on the v1 code (commit `f7316e4`): group A (no LLM) was re-run against the API in Docker on
the same snapshot; all 20 itineraries were identical to the formal run and passed the independent checks. The paid
group-B calls were not repeated in Docker.

**Not counted:** 5 earlier verification runs (no snapshot, not A/B), one framework dry run with fixture LLM output,
and a first snapshot capture that was truncated at 500 of 726 events (discarded before any experiment used it).

### Method definitions

Both methods receive the same form constraints (date, available hours, budget, strict-budget flag), the same
planner options and the same replayed snapshot. They differ only in how soft preferences are obtained and whether
an explanation is produced.

- **A – rule baseline:** hand-written structured preferences (equal to the gold answer) → `POST /plan`
  (deterministic Python planner: category/time filtering, conflicts, transfer buffer, pace/event cap, exclusions). No LLM.
- **B – full system:** the user's free text → `POST /llm/preferences` (LLM) → scripted confirmation (accept the
  parsed preferences; answer only clarification questions the model actually asked, with pre-written answers) →
  the same `POST /plan` → `POST /llm/explanations` (LLM explains the validated itinerary; backend re-checks IDs,
  times, price/free/budget claims and adds data-derived warnings).

Revision cases (R1–R3, M4) add a second planning step (exclude an event, change hours, change interest, allow
estimated durations); in B the revised plan is explained again, and R3 re-parses new text.

## 2. Results

### Constraint satisfaction (independent re-check of every itinerary)

| | live A | live B | synthetic A | synthetic B |
|---|---|---|---|---|
| Method runs | 13 | 13 | 7 | 7 |
| Non-empty / empty itineraries | 11 / 2 | 11 / 2 | 6 / 1 | 6 / 1 |
| Inside available hours, no overlap, buffer respected | 13/13 | 13/13 | 7/7 | 7/7 |
| All event IDs from the input snapshot | 13/13 | 13/13 | 7/7 | 7/7 |
| Pre-written expected-behaviour checks passed | 6/6 | 5/6 | 20/20 | 21/21 |
| Revision checks passed (excluded event absent, new window, new interest, estimates labelled) | 3/3 | 3/3 | 3/3 | 3/3 |
| Budget status verified / unknown / no feasible plan | 0 / 11 / 2 | 0 / 11 / 2 | 0 / 6 / 1 | 0 / 6 / 1 |

The independent verifier found no violation in any of the 40 runs. Budget compliance was never verified because the
provider integration supplies no verified prices; "unknown" is not counted as satisfying the budget. The strict-budget
case (M2) correctly produced no plan in both groups. The one failed expectation is P2-B (see §3).

B produced the same itinerary as A in **15 of 20** cases (live 8/13, synthetic 7/7). Identical schedules are expected
where the parse matches the structured input; the LLM's role is preference understanding and explanation, not
better scheduling.

### Preference parsing (group B; 21 parse steps incl. the R3 re-parse)

Scored field by field against hand-written gold answers. Categories: set equality (an unstated category must leave
the planner default). Keywords: case-insensitive set equality. Pace and categories marked "not stated" must be left
to defaults. P4's categories were declared ambiguous in advance and not scored.

| Field | Correct |
|---|---|
| preferred_categories | 20/20 |
| asked a clarification question when expected (and only then) | 21/21 |
| clarification topic (P4) | 1/1 |
| pace | 20/21 |
| max_events | 20/21 |
| preferred_time_period | 19/21 |
| keywords | **2/21** |
| **All scored fields** | **103/126 (81.7%)**; fully correct parses: 2/21 |

Every parse left the user's date, hours and budget unchanged (20/20 cases) and returned `requires_confirmation: true`.

### Explanations (group B; 17 runs with a plan, 21 explanation calls, 124 statements)

| Check | Result |
|---|---|
| Explanations cite only the selected events, each exactly once | 17/17 runs |
| Statements flagged by the automatic check (links, unverified prices, free/within-budget claims, unsupported clock times) | 0/124 |
| "Ticket price unknown" warning present for every selected event with an unverified price | 17/17 runs |
| Explanation requested for empty plans | 0 (N4, M2, R4 correctly skipped) |
| Model outputs rejected by backend validation and retried | 1 (M1 explanation; retry succeeded; the rejection reason is not logged) |

The automatic check runs on the final outputs, which already passed the backend validator, so 0 flags is partly by
construction, and it does not cover genre, quality or preference claims. A claim-level faithfulness review was done on
the v2 run, whose explanation prompt is identical to this run's (§8): 40 of 259 factual claims were unsupported or
contradicted by the source data; none was a wrong price, budget, clock-time or event-ID claim. The 124 v1 statements
were not reviewed separately.

### Reliability, latency, tokens

| | Value |
|---|---|
| LLM endpoint calls | 42, all HTTP 200; 43 model attempts (1 validation retry); 0 provider errors |
| `/llm/preferences` latency | median 1.30 s (range 1.09–2.10 s, n=21) |
| `/llm/explanations` latency | median 4.44 s (range 1.64–10.32 s, n=21) |
| Total per method run | live: A median 0.016 s, B median 7.48 s; synthetic: A 0.005 s, B 4.45 s |
| Tokens (all attempts) | 32,193 input + 6,228 output = 38,421 |
| Estimated cost | **$0.023** = input × $0.40/1M + output × $1.60/1M (standard gpt-4.1-mini prices from developers.openai.com/api/docs/models/gpt-4.1-mini, checked 2026-12-09). Estimate, not the billed amount. |

A's latency excludes any provider call because both groups replay the saved snapshot; B's extra time is almost
entirely the two LLM calls.

## 3. Failure analysis

1. **Keywords (19/21 wrong) – the main defect.** The prompt asks for short English search words the user actually
   mentioned. The model instead returned Chinese words for Chinese input ("爵士" instead of "jazz", "篮球"), category
   names ("音乐会", "concert"), and non-keywords ("晚上", "relaxed", "票价50美元以内"). Because the planner matches
   keywords against English event text, Chinese keywords never match. Effect on itineraries: in P1 (jazz) A matched
   "jazz" on 2 of 3 selected events and B on none; in P2 (basketball) A selected a basketball game and B did not.
   In N3 and P3 B's extra English words ("concert", "music", "theatre") matched and changed the ranking.
2. **max_events (P2):** "看一场篮球比赛" was not parsed as one event, so B scheduled 3 events where the
   expectation was at most 1 – the only failed expected-behaviour check.
3. **Over-inference:** N4 inferred "evening" and "relaxed" and T4 inferred "afternoon" where the text did not state them.
4. **Clarification:** P4 ("别太贵") correctly triggered a budget question; the model did not ask about the vague
   category, so the pre-written category answer was not applied and B's categories differed from A's.

These results are reported unchanged. A fix designed after seeing them was evaluated separately as v2 (§5).

## 4. Limitations

- 20 cases, one repetition, one snapshot date: descriptive results only; no significance testing or generalisation.
- The gold answers are not fully consistent for event counts (see §5).
- Gold answers and expected behaviours were written by the team before the run; no second annotator.
- Keyword scoring is strict exact-set matching.
- Explanation faithfulness is checked automatically only for links, prices, free/budget claims and clock times.
  Claims about genres, quality and user preferences were reviewed on the v2 run only (§8), with an AI-assisted first
  pass and a human check of a 50-claim sample, not of every claim.
- No verified ticket prices exist in the data, so budget satisfaction could not be evaluated.
- Run in-process on one laptop, not in Docker.
- No user study: these results say nothing about user satisfaction or task speed.

## 5. Post-hoc fix (v2) – run `20261209_211253_v2`

**Status: exploratory, not a replacement for the formal run.** The fix was designed after inspecting the v1 results
on these same 20 cases, so v2 numbers are optimistically biased and are not an independent test.

What changed (preference parsing only; planner, explanation prompt, scenarios, gold answers and snapshot unchanged):
- Keywords must be English search terms (the event data is English); a non-English keyword is rejected and retried
  once; generic words (show, concert, evening, …) are removed and reported in `dropped_keywords`.
- Prompt rules: phrases such as "一场 / 一个 / just one" set `max_events`; time period and pace only when the text states them.
- Six new unit tests use phrasings that do not appear in the 20 evaluation cases.

Run conditions: commit `d5699b0` (branch `integration`, clean), preference prompt `d56bd5eba14370b1` (v1: `a12e0c38c94b96a9`),
explanation prompt unchanged, same snapshot (`d3c92118…`), same 20 cases × A/B = 40 method runs, real gpt-4.1-mini calls.

| | v1 (formal) | v2 (post-hoc) |
|---|---|---|
| Parse fields correct | 103/126 (81.7%) | 118/126 (93.7%) |
| Fully correct parses | 2/21 | 15/21 |
| keywords | 2/21 | 18/21 |
| max_events | 20/21 | 18/21 |
| pace | 20/21 | 21/21 |
| preferred_time_period | 19/21 | 19/21 |
| preferred_categories / clarification decisions | 20/20 / 21/21 | 20/20 / 21/21 |
| B itinerary identical to A | 15/20 | 18/20 |
| B expected-behaviour checks (live) | 5/6 | 6/6 |
| Time/ID/buffer violations (all 40 runs) | 0 | 0 |
| Explanation IDs only from itinerary; auto-flagged statements; price warnings | 17/17; 0/124; 17/17 | 17/17; 0/117; 17/17 |
| LLM calls / attempts / retries / failures | 42 / 43 / 1 / 0 | 42 / 43 / 1 / 0 |
| Median latency preferences / explanations | 1.30 s / 4.44 s | 1.23 s / 3.45 s |
| Tokens (in + out), estimated cost | 32,193 + 6,228, $0.023 | 36,558 + 5,749, $0.024 |

Findings:
- Keywords are now English (P1 "jazz", P2 "basketball") and match the same events as the baseline; the remaining
  keyword mismatches are arguable extractions ("musical" for 音乐剧 in N2, "drama" in M3, "cultural" in P4).
- The count rule fixed P2 but was over-applied: T3 ("中间想听音乐会") received `max_events` = 1 although no count was stated.
- **Gold-answer inconsistency found:** "看一场…" is gold = 1 in P2 and N4 but gold = null in M3 ("想看一场戏剧表演"), and N2
  ("看场演出") is gold = null. The gold file was not edited after the runs; both v1 and v2 are scored against the same
  pre-registered answers, so part of the max_events change reflects this inconsistency rather than model behaviour.
- Time period (N4, T4) is still inferred where the text does not state it; the prompt change did not fix it.
- The same M1 explanation was rejected by validation once and retried in both runs.
- v1 and v2 each ran once; differences of one or two cases are within what repeated runs could change.

## 6. Blind test of preference parsing (70 frozen cases)

To get a test the fixes were not tuned on, a separate set of 70 requests with gold answers was written and frozen
before any model saw it: `experiments/blind_preferences/` (v1.0; S01–S50 structured – gold fields written first, then
the sentence; F01–F20 free-form). It was committed in `c3d41e5` (2026-12-10 13:59:05 ET), before both runs, and its
SHA256 checksums were verified at run time. Scoring follows the frozen README: seven items per case; a case passes
only if all seven are correct, the constraints are returned unchanged and `requires_confirmation` is true.
F14 required a human check of the clarification intent; one team member judged the identical question produced by
both versions as a hit (`intent_review.json`).

Each version ran its own code in a separate git worktree on the same 70 requests (`scripts/blind_eval.py`):
v1 = `229b427` (same code as the formal run `fc655c2`, preference prompt `a12e0c38c94b96a9`);
v2 = `d5699b0` (post-hoc fix, preference prompt `d56bd5eba14370b1`). Model gpt-4.1-mini-2025-04-14, real calls,
one run per version, 2026-12-10 18:59–19:04 UTC. Results: `evaluation/results/blind_v1-20261210_135919_v1_vs_v2-20261210_140227_v2/`.

| | v1 | v2 |
|---|---|---|
| **Whole-case pass, all** | **22/70** | **53/70** |
| Structured (S) | 17/50 | 40/50 |
| Free-form (F) | 5/20 | 13/20 |
| Categories | 68/70 | 64/70 |
| Keywords | 25/70 | 62/70 |
| Keywords, cases with non-empty gold | 20/59 | 51/59 |
| Time period | 70/70 | 70/70 |
| Pace | 66/70 | 68/70 |
| Event count | 69/70 | 68/70 |
| Asked a question when (and only when) needed | 64/70 | 66/70 |
| Clarification topic | 64/70 | 66/70 |
| Clarification cases hit (asked + right topic) | 6/7 | 5/7 |
| Unneeded questions on no-clarification cases | 5/63 | 2/63 |
| Constraint changes / missing confirmation flag | 0 / 0 | 0 / 0 |
| Continuity metric (old scoring rules) | 22/70 | 50/70 |
| Requests OK / retries | 70/70 / 0 | 70/70 / 0 |
| Median latency | 1.35 s | 1.32 s |
| Tokens in + out (estimated cost at $0.40/$1.60 per 1M) | 43,885 + 3,142 ($0.0226) | 61,595 + 2,851 ($0.0292) |

Paired whole-case outcome (same case, both versions): both pass 21, only v1 1,
only v2 32, both fail 16 (structured 16/1/24/9;
free-form 5/0/8/7).

Findings:
- The gain comes almost entirely from keywords: v1 returned Chinese or generic words in most cases; v2 returned
  English search terms. Remaining v2 keyword misses are near-variants of the gold terms ("puppet" vs. "puppetry /
  puppet show", "tea culture" vs. "tea", "clean-up" + "volunteer" vs. "community cleanup"), plus one omission (F16).
- v2 is worse on categories (68 → 64): "chamber music" mapped to performing-arts (S05), an extra category added (S22),
  and a vague request (F19) answered with guessed categories instead of a question. For "any type of event" v2
  listed all seven categories instead of leaving the default in S49 and S50 (v1 did so in S49 only), which the
  rules count as wrong.
- The count rule added in v2 over-generalises: S14 ("看排球赛事") and F18 received `max_events` = 1 without a stated
  count. S14 is the only case v1 passed and v2 failed.
- Both versions kept every constraint unchanged and always required confirmation; no request failed.
- Limitations: one run per version (model output can vary between runs); a single team member reviewed F14; the
  free-form subset has 20 cases; the blind set tests parsing only – scheduling and explanations are covered by §2.

## 7. Backend guards after the blind test (commit `e2db807`) – post-hoc estimate only

Two deterministic rules now run after the model call in `/llm/preferences`; every change they make is listed in the
new response field `backend_adjustments`, and the preference prompt is unchanged (`d56bd5eba14370b1`).
- **Event count:** `max_events` is cleared unless the user's text contains a count expression ("一场", "最多两个",
  "just one", "up to 3", …). Durations and group sizes ("两个小时", "三个朋友") do not count.
- **All categories:** if the model lists every category, this is treated as no category preference and the planner
  default is used (`preferred_categories` added to `defaults_applied`).

The rules were written and unit-tested on 27 new sentences that are not in the blind set or the 20 scenarios
(`tests/test_llm.py`). Applying them to the recorded blind-test responses, without new API calls
(`scripts/replay_guards.py`):

| | v1 | v1 + guards | v2 | v2 + guards |
|---|---|---|---|---|
| Whole case passed | 22/70 | 23/70 | 53/70 | 56/70 |
| Structured / free-form | 17 / 5 | 18 / 5 | 40 / 13 | 43 / 13 |
| `max_events` | 69/70 | 69/70 | 68/70 | 70/70 |
| Categories | 68/70 | 69/70 | 64/70 | 66/70 |

Changed fields for v2: S14 and F18 (`max_events` cleared), S49 and S50 (all categories → default); newly passing S14,
S49, S50 (F18 still fails on other items); no case went from pass to fail.

**This is not a blind result.** The guards were designed after the blind set and its v2 errors had been seen, and one
rule was adjusted after it missed F13 ("one sculpture expo"). The figures only show that the guards fix the errors they
were built for without breaking other recorded cases. A fair comparison of v1, v2 and v2 + guards needs a new frozen
blind set written by someone who has not seen these rules.

## 8. Explanation faithfulness review (v2 run `20261209_211253_v2`)

**Question:** does every factual statement in the generated explanations follow from the event data and the
itinerary the model was given? The automatic check (§2) only covers links, prices, free or budget claims and clock
times; this review covers everything else.

**Material.** All explanations of the v2 run: 17 runs with a plan, 21 explanation calls (including 4 revisions),
117 sentences (86 on the live snapshot, 31 on synthetic fixtures). Evidence was the data saved at experiment time:
the live snapshot `live_2026-12-12_20261209_201218.json`, the synthetic fixtures in `experiments/fixtures/` and the
saved `/plan` results. No new search was made. The v2 run was chosen because its code is the one used in the demo;
its explanation prompt (`5481fe0c7886375f`) is identical to the formal run's.

**Procedure.**
1. Each sentence was split into individual factual claims, and each claim was labelled *Supported* (stated in the
   source record or the itinerary), *Unsupported* (not in the source), *Contradicted* (inconsistent with the records)
   or *Subjective* (an opinion such as "worth experiencing"; any factual part was checked separately).
2. Standard: only what the source record and itinerary say counts. General knowledge does not (for example, a show
   is not counted as a ballet or a musical unless the source says so). Describing the plan's pace is supported;
   presenting a backend default as the user's own preference is not.
3. An AI-assisted first pass labelled all 258 claims it extracted.
4. A team member checked a stratified random sample of 50 claims against the evidence (seed 5560; 30 labelled
   Supported, 12 Unsupported or Contradicted, 8 Subjective). The reviewer agreed with 49 of 50 labels (98%):
   Supported 29/30, Unsupported or Contradicted 12/12, Subjective 8/8. One speculative transfer-time remark was
   relabelled from Supported to Subjective, and one claim missed by the first pass was added.
5. Two further claims of the same kinds were relabelled for consistency with the standard (one default presented as
   a preference, one speculative remark). Final total: 259 claims.

**Results.**

| Verdict | All | Live snapshot | Synthetic |
|---|---|---|---|
| Supported | 197 | 147 | 50 |
| Subjective | 22 | 20 | 2 |
| Unsupported | 37 | 35 | 2 |
| Contradicted | 3 | 1 | 2 |
| **Total claims** | **259** | **203** | **56** |

40 claims (15.4%) were unsupported or contradicted. They occur in 30 of 117 sentences, in 13 of 17 cases.

| Issue type | Claims | Example |
|---|---|---|
| Genre, quality or fame not in the source | 16 | a holiday show called a ballet or a musical; a show called "acclaimed" with no description |
| Backend default presented as the user's preference | 10 | the user said "anything"; the explanation says "you prefer community events" |
| Overstated user need | 7 | "meets your preference for shows and concerts" when the plan has no concert |
| Fixed buffer presented as enough travel time | 4 | "ensures you can return to the hotel before 10 pm" |
| Contradicts the itinerary or the title | 3 | a 12:00 event called "afternoon"; a single 90-minute event called a "tight schedule" |

**Findings.**
- What the backend checks held: no explanation claimed an event was free or within budget, every clock time matched
  the itinerary, estimated end times were described as estimates, and only selected events were explained.
- The errors are outside the automatic check. Most come from the model filling sparse event records (many
  descriptions are only "Sourced from predicthq.com") with general knowledge or inferences from the title.
- The default-as-preference errors have a clear cause: `llm_context` does not tell the model which preferences were
  defaults applied by the backend.
- Errors are concentrated in the live data (36 of 40), where records are sparse; synthetic records are short but
  complete.

**Possible fixes (not implemented or evaluated):** pass `defaults_applied` into `llm_context` and forbid presenting
those fields as user preferences; instruct the model not to add genre, quality or reputation claims absent from the
record; describe transfer time only as a fixed buffer.

**Limitations.** The first pass was AI-assisted and only 50 of 259 claims were checked by a person, by a single
reviewer; the agreement rate (49/50) is the evidence that the remaining labels are reliable. The strict standard
counts some claims that are true in reality as unsupported. The formal v1 explanations were not reviewed.

**Files.** `evaluation/results/20261209_211253_v2/explanation_review.csv`: one row per claim with case, sentence,
verdict, issue type, first-pass verdict, sample flag and review outcome. Explanation text, event titles, IDs and venues
are removed; the full sheet and evidence packets are kept privately in `evaluation/private/review/`.`explanation_review_summary.json` in the same folder holds the totals; its issue-type keys map in table order to the five types above (`content_not_in_source`, `default_presented_as_user_preference`, `overstates_user_request_or_plan_fit`, `buffer_presented_as_verified_travel`, `contradicts_itinerary_or_title`).
