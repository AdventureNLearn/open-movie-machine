# Capability maturity matrix

Companion to [PRODUCTION-LESSONS.md](PRODUCTION-LESSONS.md). Generic examples live under [examples/](../examples/).

## Verified (tested in this engine or as an enforceable process gate)

| Capability | Where |
|---|---|
| Deterministic FFmpeg assembly, 24 fps, SHA-256, decode-error check | `scripts/build_episode.py`, `scripts/make_smoke_test.py` |
| Default loudness -14 LUFS / true peak ≤ -1.4 dBTP (two-pass loudnorm + limiter) | `build_episode.py` defaults; smoke test |
| Opt-in 720p iteration profile and non-normalizing limiter | `--profile iteration_720p24`, `--limiter-mode limit-only` |
| 12-column shot list + AUDIO-BUS.csv | unchanged parsers |
| 60 fps cel-rig lip sync from locked WAV | `rhubarb_cel_rig.py`, lip-sync smoke test |
| Plate QC + cut-boundary contact sheets | `platecheck.py` |
| Mix loudness / dialogue align / rigsync | `mixcheck.py` |
| JSON manifest validation (project, canon, shot status, QA, handoff, profiles, continuity, turnaround, call budget) | `scripts/validate_manifest.py` |
| Continuity hard gate | `scripts/continuity_gate.py` |
| Checksum write / verify / immutable superseded archive | `scripts/checksum_bundle.py` |
| Optional QA receipt JSON | `build_episode.py --json-report` |
| Talking avatar / proof slice / short / episodic / feature example files | `examples/` |

## Experimental (partly automated; still needs a human)

| Capability | Notes |
|---|---|
| Multimodal frame-grid video QA | Catches freeze-frames, uncanny mouths, obvious morphs; subtle drift needs the sheet |
| CPU-only 3D blocking renders | Fast enough for turnaround sheets; not a 90-minute photoreal renderer |
| Parallel three-lane sequence production | Works after Visual Bible lock; rework explodes if started earlier |
| Local ASR pacing checks on talking takes | Optional tool you install; not bundled |
| Native audiovisual talking takes | Pair with mouth + speech QA; cel-rig path is the verified local CPU option |

## Planned (not implemented here)

| Capability | Notes |
|---|---|
| Compiled runner / QA orchestrator | Wait until JSON schemas have been stable in Python |
| Full 54-sequence (~90 min) assembly and continuity graph | Blueprint exists; per-sequence assembly already works |
| Studio GUI consuming the new JSON manifests | [open-movie-maker-studio](https://github.com/AdventureNLearn/open-movie-maker-studio) stays a separate repo; see [STUDIO-INTERFACE.md](STUDIO-INTERFACE.md) |
| Bundled Blender / TTS / ASR | Remain optional user-installed tools |

## Example tiers

| Tier | Example | Verified core | Experimental | Planned |
|---|---|---|---|---|
| 1 | [Talking avatar](../examples/01-talking-avatar/) | Voice-first + cel-rig path | Native AV + ASR | TTS on on-camera lines (not recommended) |
| 2 | [Proof slice](../examples/02-proof-slice/) | 4-shot splice, continuity gate, checksums | Auto frame-grid QA | Photoreal CPU feature render |
| 3 | [Short film](../examples/03-short-film/) | Multi-scene list, checkpoints, polish ledger | Full generated picture | Compiled orchestrator |
| 4 | [Episodic](../examples/04-episodic/) | Shared versioned canon | Cross-episode graph | Studio series UI |
| 5 | [Feature](../examples/05-feature-length/) | 54-seq blueprint, lanes, budgets, handoff | Early-act production method | 90-minute compile |
