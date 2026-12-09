# Evaluation

Experiment design, scenarios and how to run: `docs/06_EXPERIMENT_ZH.md`.

- `evaluation/private/` is git-ignored: real event snapshots (`snapshots/`), run outputs (`runs/`) and live demo records.
- Snapshot manifests (query, time, counts, sha256; no event content) are committed in `experiments/snapshot_manifests/`.
- Runs with `_DRYRUN` in the name used fixture LLM output and must never be reported as results.
- Synthetic fixture scenarios and live snapshot scenarios are reported separately.
