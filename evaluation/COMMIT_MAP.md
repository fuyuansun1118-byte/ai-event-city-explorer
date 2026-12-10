# Commit map (history rewritten before merging into main)

Before merging into `main`, the commits from `feature/llm`, `feature/experiments` and `feature/demo-llm-ui` were replayed onto one
branch (`integration`) with author metadata normalised. Records written earlier (`evaluation/run_manifest.json`,
`evaluation/docker_verification.json`, `docs/llm_verification.json`, snapshot manifests) keep the commit IDs they actually
ran on; use this table to find the corresponding commit in `main`.

"Same code" means the two commits have the identical git tree hash, i.e. every file is byte-for-byte identical.

| Original commit | Commit in main | Same code | Subject |
|---|---|---|---|
| `86fba44` | `c5e2f2a` | yes | Add LLM preference understanding and grounded explanations |
| `7cf7322` | `34f5374` | yes | Fix review findings: unverified price claims and constraint window re-check |
| `fe6fdc1` | `32e40ef` | yes | Record verifiable LLM runs and write a sanitized verification summary |
| `fc655c2` | `229b427` | yes | Add experiment framework: scenarios, snapshot replay and A/B runner |
| `741962a` | `bdb7329` | yes | Add formal experiment results (20 cases x A/B, real model, live snapshot) |
| `f7316e4` | `a71d7b4` | yes | Add Docker verification script |
| `dd08b81` | `9bae3b2` | yes | Add Docker verification record and update experiment summary |
| `e861a47` | `2aa670a` | yes | README: record Docker verification |
| `e67df37` | `34c1e9e` | no (now also contains earlier commits from the other branches) | Add sanitized LLM verification summary |
| `194c66b` | `00fb9c9` | no (now also contains earlier commits from the other branches) | Connect demo UI to confirmed LLM preferences and grounded explanations |

The formal experiment (`fc655c2`) and the Docker verification (`f7316e4`) correspond to commits with identical code.
The final `integration` tree is identical to merging the three original branches.
