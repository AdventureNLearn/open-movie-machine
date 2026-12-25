# Production lessons (cinematic, local-first)

Empirical lessons from multi-sequence local-first production, written as reusable process for this template. Private titles, characters, paths, account metrics, and governance names are omitted.

Labels:

- **Verified** — exercised end-to-end with the scripts in this repository, or as a hard process gate those scripts can check.
- **Experimental** — seen in production experiments; only partly automated here.
- **Planned** — architecture only.

The eight-stage playbook in [PROCESS.md](../PROCESS.md) is unchanged. This page extends it.

## 1. Cinematic consistency

**Verified.** Four-view turnaround sheets invented from independent 2D prompts drift in 3D (symmetrical parts swapping axis between front, side, and ventral views). Model hero hard-surface assets once, store named cameras in that scene, render the four blocking views from those cameras, detail each render without inventing new geometry, and lock the sheet with SHA-256 before any video generation. See [templates/TURNAROUND-CAMERA-BLOCK.example.json](../templates/TURNAROUND-CAMERA-BLOCK.example.json) and [templates/VISUAL-BIBLE-TEMPLATE.md](../templates/VISUAL-BIBLE-TEMPLATE.md).

**Verified.** Single-clip QA is not enough. Sequence-level continuity review compares adjacent shots against the locked sheets on silhouette, screen direction, set architecture, prop persistence, and lighting temperature. `scripts/continuity_gate.py` fails unreviewed or failed axes.

**Experimental.** Automated multimodal frame-grid review catches frozen action, uncanny mouths, and obvious prop morphs. Subtle ship/set drift still wants a human side-by-side against the sheet.

## 2. Canon management

**Verified (schema).** Versioned registries for characters, vessels, sets, and props: `templates/CANON-REGISTRY.example.json`. Bump `version` / `registry_version`, mark the old row `superseded`, and copy the old file into an immutable archive (`scripts/checksum_bundle.py archive`). Never overwrite a locked checksummed file in place.

## 3. Character animation

**Verified.** Voice-first talking shots: lock the WAV, then drive the mouth (`rhubarb_cel_rig.py` for 60 fps cel-rig plates, or a native talking take plus mouth QA). `mixcheck.py rigsync` checks traces for stuck or never-opening mouths.

**Verified anti-pattern.** 2.5D still-image pans/zooms with a flat voiceover fail the cinematic gate for narrative acting shots. Do not use them as performance.

**Verified QA.** Every talking shot needs intelligibility/pacing review and mouth/anatomy inspection (including unwanted teeth or grins forbidden by the style contract).

## 4. Voice-first production

**Verified.** On-camera lines: performance WAV first. Off-screen VO, comms, and narration may use local CPU TTS so those lanes spend no external API budget. Skip lip sync on VO, comms, backs, helmets, and characters with no mouth.

**Experimental.** ASR (for example a local Whisper-class transcriber you install yourself) as a pacing/intelligibility check on talking takes.

## 5. Asset persistence

**Verified.** SHA-256 on locked outputs (`build_episode.py` reports, `platecheck.py` SHA256SUMS, `checksum_bundle.py`). Superseded files go to `archive/superseded-*` and are refused if a different checksum would overwrite them.

## 6. Provider-independent handoffs

**Verified (schema).** A self-contained Markdown status file plus a checksummed manifest bundle (`omm.handoff_bundle.v1`) can move between machines and compute providers without vendor lock-in. Paths are relative. No host home directories, credentials, or account identifiers.

## 7. Parallel execution

**Verified (process).** Lock the Visual Bible before fanning out sequence lanes. Running parallel lanes before that lock multiplies rework.

**Verified (schema).** Per-run generation-call budgets (`omm.call_budget.v1`) keep a sequence under *your* provider ceiling. This repository does not publish or track anyone's quotas. Put a safety margin in `max_generation_calls`.

## 8. Workload redistribution

**Verified (process).** The handoff bundle is the compute/model boundary. Picture generation, local TTS, Blender blocking, and FFmpeg assembly can sit on different machines as long as they exchange checksummed files and Markdown status. Do not encode a vendor SDK into the engine scripts.

## 9. Checkpoint recovery

**Verified (schema).** Shot-level `omm.shot_status.v1` records `status`, `qa_pass`, `retry_count`, and checksum. Re-shoot only failing shots and splice with `build_episode.py`.

**Verified (process).** Minor acting issues go in `POLISH-PASS-NOTES` and do not block the next sequence.

## 10. Rendering profiles

**Verified.** Historical default remains **1920×1080 @ 24 fps, -14 LUFS, true peak ≤ -1.4 dBTP**, two-pass `loudnorm` then oversampled `alimiter`. Opt-in `iteration_720p24`: **1280×720 @ 24 fps, -16 LUFS target, true peak ≤ -1.8 dBTP**, `alimiter` with `level=disabled` (non-normalizing). Select with `build_episode.py --profile iteration_720p24`. Explicit `--width` / `--target-lufs` flags still override.

## 11. Deterministic assembly

**Verified.** `build_episode.py` still concatenates from the shot list and audio bus with argument-list FFmpeg, minimal `env`, and SHA-256 on the output. Optional `--json-report` writes `omm.qa_receipt.v1` without changing the Markdown report.

## 12. Feature-length production

**Verified as architecture.** Four acts, 54 sequences of about 100 seconds, about 90 minutes. See [examples/05-feature-length/SEQUENCE-BLUEPRINT.md](../examples/05-feature-length/SEQUENCE-BLUEPRINT.md). Cross-sequence continuity is a table plus the canon registry.

**Planned.** Full 54-sequence assembly, a compiled (for example Rust) runner, and a continuity graph tool. Python prototypes stay the engine until those schemas have been stable in use.

## What this does not add

- No bundled Blender, TTS, or ASR binaries.
- No GitHub Actions, no bots, no network calls in scripts.
- No change to the 12-column shot list or AUDIO-BUS.csv columns.
- No change to platecheck `CUTS.csv` required columns.
- No Studio GUI in this repository.
