# Generic reproducible examples

Five synthetic, public-domain concepts. No private production titles, characters, or media. Clips and WAVs are **not** committed; generate them locally with `python3 scripts/make_production_examples.py` (optional FFmpeg proof) or your own tools.

Every example folder states **Verified**, **Experimental**, and **Planned** so it is obvious what the engine actually runs today versus what is a documented process.

| Tier | Folder | Concept | What you can run locally |
|---|---|---|---|
| 1 Talking avatar | [01-talking-avatar](01-talking-avatar/) | Lighthouse keeper, one locked line | Manifest validation; cel-rig path is the existing `rhubarb_cel_rig.py` smoke test |
| 2 Proof slice | [02-proof-slice](02-proof-slice/) | Harbor skiff crate handoff, 4 shots | Manifests + continuity gate; optional FFmpeg splice via the examples script |
| 3 Short film | [03-short-film](03-short-film/) | Workshop mentor, ~4 minutes | Shot list + checkpoints + polish ledger (assembly uses existing `build_episode.py`) |
| 4 Episodic | [04-episodic](04-episodic/) | Mars rover documentary, 3 episode stubs | Shared versioned canon registry across episodes |
| 5 Feature | [05-feature-length](05-feature-length/) | Indie courier film, 4 acts × 54 sequences | Blueprint, lane schedule, call-budget stubs, handoff bundle |

## Maturity labels

- **Verified** — covered by scripts in this repo and by tests or smoke tests.
- **Experimental** — process proven in production experiments, only partly automated here.
- **Planned** — architecture only (for example a compiled runner, a full 90-minute assembly, a Studio GUI consuming these JSON manifests).

## Quick checks (no media)

```bash
python3 scripts/validate_manifest.py --dir examples
python3 scripts/continuity_gate.py --review examples/02-proof-slice/CONTINUITY-REVIEW.json \
  --shot-status examples/02-proof-slice/SHOT-STATUS.json \
  --turnaround examples/02-proof-slice/TURNAROUND-CAMERAS.json --dry-run
python3 -m pytest -q tests
```
