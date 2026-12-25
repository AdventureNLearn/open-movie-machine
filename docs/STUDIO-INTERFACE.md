# Open Movie Maker Studio — interface contract notes

This repository is the **headless engine and template**. [Open Movie Maker Studio](https://github.com/AdventureNLearn/open-movie-maker-studio) is a **separate** browser UI. This pull request does **not** modify Studio.

Goal: keep every change here **backward compatible** with the Studio adapter described in Studio's `docs/CUT-MANIFEST.md` (v0.1.0).

## What Studio already calls

Studio generates argument arrays (never a shell string) of the form:

```text
python3 {engineRoot}/scripts/build_episode.py
  --shots {projectRoot}/SHOT-LIST.md
  --clips {projectRoot}/clips
  --audio-manifest {projectRoot}/AUDIO-BUS.csv
  --audio-root {projectRoot}/audio
  --out {projectRoot}/output/episode.mp4
  --width 1920 --height 1080 --fps 24
  [--dry-run]
```

Those flags still mean the same thing. Defaults without `--profile` remain 1920×1080, 24 fps, -14 LUFS, -1.4 dBTP, `limiter_mode=normalize`. `--dry-run` still writes nothing.

Studio also parses a **Studio-side** `CUTS.csv` with columns `cut_id,frame_budget,fps,duration_seconds,audio,plate_path,plate_status` and synthesizes a 12-column `SHOT-LIST.md` for the engine. That Studio-side CSV is **not** the same file as the engine platecheck `CUTS.csv`.

## Two CUTS.csv contracts (do not collapse them)

| File | Owner | Required columns | Used by |
|---|---|---|---|
| Engine `CUTS.csv` | this repo | `cut,in_frame,out_frame,frames,fps` (template also has source, timecodes, pipeline, camera, blocking, sheets, dialogue) | `platecheck.py`, `mixcheck.py audio` |
| Studio `CUTS.csv` | Studio repo | `cut_id,frame_budget,fps,duration_seconds,audio,plate_path,plate_status` | Studio timeline + engine adapter |

Engine `CUTS.csv` already allows extra columns (existing tests). Do not rename `cut` to `cut_id` in the engine template. Studio must keep mapping its ids onto 12-column shot lists and `<ShotID>.mp4` clip names.

## Additive engine surface (Studio may ignore)

| Addition | Compatibility |
|---|---|
| `--profile NAME` / `--profile-file PATH` | Optional. Unset = historical defaults. |
| `--limiter-mode normalize\|limit-only` | Optional. Default `normalize`. |
| `--json-report PATH` | Optional. Default remains `<out>-report.md`. Not written on `--dry-run`. |
| JSON manifests under `templates/` and `schemas/` | Optional files beside the existing Markdown/CSV. Extra JSON keys are allowed. |
| `scripts/validate_manifest.py`, `continuity_gate.py`, `checksum_bundle.py` | New CLIs. Studio does not need to call them for v0.1.0. |

Suggested later Studio reads (not required now):

- `omm.project_manifest.v1` — project kind, fps, profile id, relative paths
- `omm.canon_registry.v1` — versioned characters / vessels / sets / props
- `omm.shot_status.v1` — checkpoint board
- `omm.qa_receipt.v1` — assembly QA receipt
- `omm.handoff_bundle.v1` — checksummed export
- `omm.continuity_review.v1` — sequence gate result
- `omm.render_profiles.v1` — named profiles matching `--profile`

All paths in those JSON files are workspace-relative POSIX paths. Absolute paths, `..`, drive letters, and UNC paths are errors.

## Local companion (unchanged, still future)

Studio's `ENGINE-INTEGRATION.md` describes a loopback companion that may later invoke this engine. Until that companion exists:

- Studio must not report a successful render.
- This engine still runs only as a local CLI the user starts in a terminal.
- New scripts keep `shell=False`, minimal `env` (`PATH`, `HOME`, `TMPDIR`, `LANG`), and no network.

## Repository boundary

Do not copy Studio application code into this repo. Do not copy engine scripts into Studio except as documented adapters. Shared contracts are these CLI flags, the 12-column shot list, AUDIO-BUS.csv, engine CUTS.csv / RIG.csv, and the optional JSON schemas above.
