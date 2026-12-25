# Tier 5 — Feature-length (The Last Parcel)

Generic public-domain concept: an indie sci-fi courier must deliver a sealed crate across orbital harbors before a tide-lock window closes. Four acts, 54 sequences, about 100 seconds each, about 90 minutes.

This folder is a **blueprint and operations kit**, not a finished movie. The engine can assemble any one sequence the same way it assembles an episode. A compiled 54-sequence runner is planned.

## Maturity

| Item | Label |
|---|---|
| 4-act / 54-sequence math and table | **Verified** as a document + tests count 54 ids |
| Parallel lanes after Visual Bible lock | **Verified** (process) |
| Per-lane call-budget stubs | **Verified** (schema) |
| Provider-independent handoff bundle | **Verified** (schema) |
| Full 90-minute assembly and continuity graph tool | **Planned** |
| Studio GUI for feature boards | **Planned** (other repository) |

## Run

```bash
python3 scripts/validate_manifest.py --dir examples/05-feature-length
```
