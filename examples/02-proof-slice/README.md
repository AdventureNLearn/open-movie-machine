# Tier 2 — Proof slice (Harbor skiff handoff)

Generic public-domain concept: a courier skiff receives a sealed crate at a harbor crane. Four shots prove 3D-locked turnaround continuity plus deterministic FFmpeg splice and loudness QA.

## Maturity

| Item | Label | Notes |
|---|---|---|
| 12-column shot list + AUDIO-BUS assembly | **Verified** | `build_episode.py` |
| SHA-256 on outputs | **Verified** | build report + `checksum_bundle.py` |
| Continuity hard gate (process JSON) | **Verified** | `continuity_gate.py` |
| 3D-locked four-view turnaround | **Verified** (process) | Camera-block JSON; DCC not bundled |
| `iteration_720p24` profile (1280×720, -16 LUFS, limit-only) | **Verified** (opt-in flags) | Defaults remain 1080p / -14 LUFS |
| Automated multimodal frame-grid QA | **Experimental** | Human side-by-side still required for subtle drift |
| CPU photoreal 3D of the whole slice | **Planned** | Blocking renders only |

## Run

```bash
python3 scripts/validate_manifest.py --dir examples/02-proof-slice
python3 scripts/continuity_gate.py \
  --review examples/02-proof-slice/CONTINUITY-REVIEW.json \
  --shot-status examples/02-proof-slice/SHOT-STATUS.json \
  --turnaround examples/02-proof-slice/TURNAROUND-CAMERAS.json --dry-run
python3 scripts/make_production_examples.py --ffmpeg
# Synthetic splice uses 720p / -16 LUFS from iteration_720p24, with loudnorm
# so the fixture mix hits the target. A real mix already at -16 can omit
# --limiter-mode normalize and use the profile's limit-only limiter.
```
