# Evaluation

Experiment design and how to run: `docs/06_EXPERIMENT_ZH.md`.

**Formal results (run `20261209_201342_formal`, 20 cases x A/B = 40 method runs):**
- `summary.md` – methods, results, failure analysis, limitations (English); `RESULTS_ZH.md` – short Chinese explanation
- `run_manifest.json` – code commit, model, prompt versions, parameters, environment, snapshot identity of the primary run (each run also has `results/<run_id>/run_manifest.json`)
- `results/20261209_201342_formal/` – sanitized per-case `cases.csv`, `llm_calls.csv`, `parse_scores.csv` and `metrics.json`
- `figures/<run_id>/` – parse accuracy by field, latency by step, tokens per scenario
- `docker_verification.json` – Docker check: all endpoints + UI in normal mode; group A reproduced 20/20 in experiment mode (`scripts/docker_verify.py`)
- Regenerate from the private run directory: `python scripts/export_results.py evaluation/private/runs/<run_id> ...`
  (the command used is in `summary.md`/`run_manifest.json`); it re-derives `metrics.json` from the CSVs as a check.

- `results/blind_v1-…_vs_v2-…/` – blind test (70 frozen cases, `experiments/blind_preferences/`): per-case scores for v1 and v2, metrics, F14 human review; run with `scripts/blind_eval.py`
- `scripts/replay_guards.py` – post-hoc estimate of the backend guards (`e2db807`) on the recorded blind responses; see `summary.md` §7 (not a blind result)
- `COMMIT_MAP.md` – original commit IDs used in the records → corresponding commits in `main` (identical code)

Privacy:
- `evaluation/private/` is git-ignored: real event snapshots, full run logs with model text and real event titles,
  the manual review sheet, and live demo records. Public files contain no event titles, venues, IDs, model text or keys.
- Snapshot manifests (query, time, counts, sha256; no event content) are in `experiments/snapshot_manifests/`.
- Runs with `_DRYRUN` in the name used fixture LLM output and are never reported.
- Synthetic fixture cases and live snapshot cases are reported separately.
- `results/20261209_211253_v2/explanation_review.csv` + `explanation_review_summary.json` – per-claim faithfulness verdicts for the v2 explanations (codes only; AI review of every claim, random sample of 50 re-checked by a team member); built by `scripts/export_explanation_review.py` from a private sheet; see `summary.md` §8
