# Manifest schemas

JSON Schema documents for the optional Open Movie Machine manifests. They are **additive**. Existing `SHOT-LIST.md` (12 columns), `AUDIO-BUS.csv`, engine `CUTS.csv` (platecheck), and `RIG.csv` contracts are unchanged.

| Schema id | Template | Validator |
|---|---|---|
| `omm.project_manifest.v1` | `templates/PROJECT-MANIFEST.example.json` | `scripts/validate_manifest.py` |
| `omm.canon_registry.v1` | `templates/CANON-REGISTRY.example.json` | `scripts/validate_manifest.py` |
| `omm.shot_status.v1` | `templates/SHOT-STATUS.example.json` | `scripts/validate_manifest.py` |
| `omm.qa_receipt.v1` | `templates/QA-RECEIPT.example.json` | `scripts/validate_manifest.py`, `build_episode.py --json-report` |
| `omm.handoff_bundle.v1` | `templates/HANDOFF-BUNDLE.example.json` | `scripts/validate_manifest.py` |
| `omm.render_profiles.v1` | `templates/RENDER-PROFILES.json` | `scripts/validate_manifest.py`, `build_episode.py --profile` |
| `omm.continuity_review.v1` | `templates/CONTINUITY-REVIEW.example.json` | `scripts/continuity_gate.py` |
| `omm.turnaround_cameras.v1` | `templates/TURNAROUND-CAMERA-BLOCK.example.json` | `scripts/validate_manifest.py` |
| `omm.call_budget.v1` | `templates/CALL-BUDGET.example.json` | `scripts/validate_manifest.py` |

Unknown extra keys are allowed so later fields can be added without breaking older files.

## Studio interface

[Open Movie Maker Studio](https://github.com/AdventureNLearn/open-movie-maker-studio) currently maps a Studio-side `CUTS.csv` to `scripts/build_episode.py` argv (`--shots`, `--clips`, `--audio-manifest`, `--audio-root`, `--out`, `--width`, `--height`, `--fps`, optional `--dry-run`). That mapping stays valid. New flags (`--profile`, `--limiter-mode`, `--json-report`) and these JSON manifests are optional. This repository does not modify Studio.

See [docs/STUDIO-INTERFACE.md](../docs/STUDIO-INTERFACE.md).
