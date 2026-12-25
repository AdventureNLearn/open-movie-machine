# Scripts

Episode assembly scripts (Python 3.9+ standard library only + FFmpeg) and local CPU 60 fps cel-rig lip-sync scripts (Python 3.9+ with `numpy`, `opencv-python`, `Pillow`, FFmpeg, and optionally Rhubarb Lip Sync CLI). Plate and mix QC scripts (`platecheck.py`, `mixcheck.py`) use Python 3.10+ and FFmpeg; `platecheck.py boundary` also uses `Pillow`. Every script invokes external tools as argument lists with a minimal environment (`PATH`, `HOME`, `TMPDIR`, `LANG`) and never uses `shell=True`.

| Script | Purpose |
|---|---|
| `build_episode.py` | Deterministic episode assembly from a shot list, clips and an audio bus, with loudness and technical QA |
| `make_smoke_test.py` | Creates a tiny 2-shot demo project in a temp folder, builds it, and checks the output |
| `rhubarb_cel_rig.py` | Local CPU 60 fps cel-rig lip-sync renderer from an aligned 5-plate cel bank, audio WAV, Rhubarb cues, and character config JSON |
| `make_lip_sync_smoke_test.py` | Generates a synthetic 5-plate cel bank, WAV, and cues in a temp folder, runs `rhubarb_cel_rig.py`, and verifies the 60 fps MP4 |
| `platecheck.py` | Checks finished 60 fps plates against a `CUTS.csv` cut manifest (see `templates/CUTS-TEMPLATE.csv`) and builds cut-boundary contact sheets |
| `mixcheck.py` | Checks master audio (sample rate, channels, duration, loudness, true peak), dialogue-stem placement drift, and lip-sync performance traces against `RIG.csv` (see `templates/RIG-TEMPLATE.csv`) |
| `omm_manifest.py` | Shared helpers for optional JSON manifests (imported by the scripts below; not a CLI) |
| `validate_manifest.py` | Validate optional JSON manifests (`omm.*.v1`) |
| `continuity_gate.py` | Sequence-level cut-to-cut continuity hard gate |
| `checksum_bundle.py` | Write / verify SHA-256 manifests; immutable superseded archive |
| `make_production_examples.py` | Validate the generic examples; optional FFmpeg proof-slice splice |

## Smoke test

```bash
python3 scripts/make_smoke_test.py            # temp folder, removed afterwards
python3 scripts/make_smoke_test.py --out-dir output/smoke --keep
```

It makes two 4-second shots (color bars and a test pattern), two dialogue test tones, a music bed, a zero-fade sound effect, a zero-fade ambience loop and an intentional silence, then runs `build_episode.py --dry-run` and a full build. It passes only if the output is 24 fps, 192 frames, -14 LUFS (+/- 0.5), true peak at or below -1.4 dBTP, 0 decode errors, the dry run wrote nothing, anti-click fades were applied, and there are no dialogue overlaps.

## build_episode.py

```bash
python3 scripts/build_episode.py \
  --shots my-episode/SHOT-LIST.md \
  --clips my-episode/clips \
  --audio-manifest my-episode/AUDIO-BUS.csv \
  --audio-root my-episode/audio \
  --out my-episode/output/episode.mp4 \
  [--dry-run] [--credits-seconds 0] [--credits credits.mp4] \
  [--phone-copy my-episode/output/episode-phone.mp4] [--strict-dialogue] [--test]
```

| Option | Meaning |
|---|---|
| `--shots` | Markdown shot list with 12-column shot tables (see `templates/SHOT-LIST-TEMPLATE.md`) |
| `--clips` | Folder with `<ShotID>.mp4` clips. Missing clips become slate cards |
| `--audio-manifest` | `AUDIO-BUS.csv` (see `templates/AUDIO-BUS-TEMPLATE.csv`) |
| `--audio-root` | Folder that the relative `file` paths in the manifest point into (default: the manifest's folder) |
| `--out` | Output MP4 |
| `--dry-run` | Parse and check inputs, print the plan and any problems, write nothing |
| `--credits-seconds` | Add a black end-credits slot of this length (default: 0) |
| `--credits` | Append an end-credits clip instead of a black slot |
| `--phone-copy` | Also write a 960x540 copy with the same loudness targets |
| `--strict-dialogue` | Stop if dialogue lines overlap or run past their window |
| `--test` | Use slate cards for every shot |
| `--width`, `--height`, `--fps` | Output format (default 1920x1080 at 24 fps) |
| `--target-lufs`, `--target-tp` | Loudness targets (default -14.0 LUFS and -1.4 dBTP) |
| `--limiter-mode` | `normalize` (default, two-pass loudnorm then limiter) or `limit-only` (non-normalizing `alimiter`, `level=disabled`) |
| `--profile` | Optional named profile from `templates/RENDER-PROFILES.json`. Unset keeps historical defaults. Explicit size/loudness flags override the profile. |
| `--json-report` | Optional `omm.qa_receipt.v1` JSON (not written during `--dry-run`) |

Run `python3 scripts/build_episode.py --help` for every option.

### What it does

1. Reads the 12-column shot tables and gives each shot a start frame and a frame count at the chosen frame rate.
2. Normalizes each clip to the output size, frame rate and pixel format, trims or holds the last frame to the shot length, and joins shots with plain cuts. A transition cell that says "dissolve" blends into the next shot without changing the total length. "Fade to black" on the last shot fades the end.
3. Appends the credits clip or black credits slot, if any.
4. Reads the audio bus and places every row at its frame. `prelap_frames` starts a row that many frames early. Dialogue plays in full from its start. Music, sound effects and ambience are trimmed, or looped when `loop_or_trim` says loop, to their window.
5. Adds a **10 ms anti-click fade** at the start and end of every sound effect and ambience row whose fade is 0. Rows marked as intentional silence (`loop_or_trim` = `silence`, or no file) are skipped and never get fades.
6. Ducks music, sound effects and ambience under dialogue when a row sets `duck_db`.
7. Mixes at 48 kHz, normalizes to **-14 LUFS** with two-pass `loudnorm`, then applies **4x oversampled true-peak limiting** (`aresample=192000`, `alimiter`, `aresample=48000`) before AAC encoding, and measures the encoded file again. If loudness or true peak is out of range it adjusts and encodes again, up to 6 passes.
8. Checks frame count, decode errors, loudness and true peak, writes `<out>-report.md` with the SHA-256, and exits non-zero if a check fails.

### Dialogue checks

- **Overlaps:** any two dialogue lines whose placed audio overlaps.
- **Overruns:** a dialogue line that ends after its `out_frame`, or runs past the end of its shot.

Both are reported on screen and in the build report. Add `--strict-dialogue` to make them stop the build.

### Safe defaults

- Every external command is an **argument list**. `shell=True` is never used.
- Every `subprocess.run` passes a **minimal `env=`** with only `PATH`, `HOME`, `TMPDIR` and `LANG`.
- No network calls and no credentials.
- Inputs are read only. Output goes only to `--out`, `--phone-copy` and the report.
- Audio paths in the manifest must be relative and stay inside the audio root.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Build OK, all checks passed |
| 2 | Input or tool error |
| 3 | Dialogue overlap or overrun with `--strict-dialogue` |
| 4 | Build finished but a technical check failed |

## rhubarb_cel_rig.py (60 fps CPU cel-rig lip sync)

Renders smooth 60 fps lip sync and subtle facial motion from a base closed-mouth character plate, an aligned 5-plate cel bank (`cel_A_press.png`, `cel_C_mid.png`, `cel_D_wide.png`, `cel_F_pursed_quirk.png`, `cel_blink.png`), a character geometry/landmark config JSON (see `templates/CHARACTER-RIG-CONFIG.example.json`), a dialogue WAV, and Rhubarb mouth cues JSON.

Optional dependencies for this script only: `numpy`, `opencv-python`, `Pillow`, plus `ffmpeg`/`ffprobe` on PATH (and `rhubarb` CLI if `--cues` is omitted). Install the Python dependencies with:

```bash
python3 -m pip install numpy opencv-python Pillow
```

If they are missing, the script stops with `ModuleNotFoundError`.

### Lip-sync smoke test

```bash
python3 scripts/make_lip_sync_smoke_test.py            # temp folder, removed afterwards
python3 scripts/make_lip_sync_smoke_test.py --out-dir output/lip-sync-smoke --keep
```

Generates synthetic 512x512 aligned cel plates, a 1.5 s test WAV, synthetic Rhubarb cues, and a matching rig config; verifies `--dry-run` writes nothing, renders 60 fps H.264 + AAC, checks 0 decode errors, verifies the performance JSON frame count and contact sheet PNG, and confirms the nose-bridge skull pin stays at `0.000` max abs diff.

### Usage

```bash
python3 scripts/rhubarb_cel_rig.py \
  --image character/base_closed.png \
  --cels character/cels \
  --audio dialogue/line-001.wav \
  --cues dialogue/line-001-cues.json \
  --config character/rig-config.json \
  --out output/line-001-60fps.mp4 \
  [--sheet output/line-001-sheet.png] [--dry-run]
```

By default the renderer refuses (exit 2) to replace an existing `--out` file; pass `--overwrite` (or `-f`) to replace it. Input errors (bad cues JSON, non-WAV audio, `--fps` <= 0, missing config keys) exit 2 with a clear `ERROR:` message and no traceback, including under `--dry-run`.

If `--cues` is omitted, pass `--rhubarb-bin /path/to/rhubarb` (or ensure `rhubarb` is on `PATH`) and optionally `--dialog transcript.txt` and `--recognizer phonetic|pocketSphinx`. Every external command (`ffmpeg`, `ffprobe`, optional `rhubarb`) is invoked as an explicit argument list with `shell=False` and a minimal environment (`PATH`, `HOME`, `TMPDIR`, `LANG`), with no network calls.


### Audio input formats

`--audio` is read by a built-in RIFF/WAVE reader (Python standard library + `numpy`). It accepts PCM WAV at 8, 16, 24 and 32 bits, IEEE float WAV at 32 and 64 bits, and `WAVE_FORMAT_EXTENSIBLE` wrappers of those formats, including files with extra `JUNK`, `LIST`, `bext` or `iXML` chunks. 16-bit PCM files decode exactly as the previous reader did. Unsupported or unreadable files exit 2 with an `ERROR:` message.

### Plate length, line offset and raw performance trace

| Option | Meaning |
|---|---|
| `--plate-frames N` | Render exactly `N` frames instead of the audio duration, padding with closed-mouth silence |
| `--line-offset-frames N` | Start the dialogue WAV `N` frames into the plate (default 0); frames before the offset keep the mouth closed |
| `--no-audio` | Write a video-only plate (no audio stream) |
| `--raw-performance-out PATH` | Also save the per-frame performance trace (same JSON array as the performance log) to `PATH`, for example `output/CUT-01_raw-performance.json`, so `mixcheck.py rigsync` can check it. Written even with `--no-performance-json`. Without this option, output is unchanged |

```bash
python3 scripts/rhubarb_cel_rig.py \
  --image character/base_closed.png \
  --cels character/cels \
  --audio dialogue/line-001.wav \
  --cues dialogue/line-001-cues.json \
  --config character/rig-config.json \
  --out output/CUT-01.mp4 \
  --plate-frames 120 --line-offset-frames 15 --no-audio \
  --raw-performance-out output/perf/CUT-01_raw-performance.json
```

### Mouth modes (character config)

The optional `mouth.jaw_mode` config key selects how mouth shapes are drawn. The default, `legacy`, keeps the original jaw-guided morph. `discrete_cel_34` picks one painted cel per frame from the Rhubarb cue and audio envelope, with no cross-fade between cels; it can also use an optional `cel_files.E` plate. `clean_cel_34` and `hybrid_34` are optical-flow based 3/4-profile modes. Other optional tuning keys (for example `mouth.lock_upper_lip`, `mouth.open_scale`, `mouth.hold_on_n`, `performance.blink_hold_s`) default to the original behavior when omitted.

## platecheck.py (plate QC)

Checks finished plates against a `CUTS.csv` cut manifest (see `templates/CUTS-TEMPLATE.csv`). Required columns: `cut`, `in_frame`, `out_frame`, `frames`, `fps`. Needs `ffprobe`/`ffmpeg` on PATH; `boundary` also needs `Pillow`. Python 3.10+ standard library otherwise.

```bash
python3 scripts/platecheck.py validate \
  --cuts my-episode/CUTS.csv --plates my-episode/plates \
  [--pattern "{cut}.mp4"] [--out platecheck-out] [--silent all] \
  [--width 3840] [--height 2160] [--fps 60/1] [--time-base 1/60000] [--pix-fmt yuv420p]

python3 scripts/platecheck.py boundary \
  --cuts my-episode/CUTS.csv --plates my-episode/plates \
  --pair CUT-01:CUT-02 [--tail 6] [--head 6] [--out boundary.png]
```

- `validate` checks each plate's size, constant frame rate, time base, pixel format, decoded frame count against `CUTS.csv`, and audio streams (`--silent` lists cuts that must have no audio). It writes `SHA256SUMS.txt` and `report.json` to the output folder and exits non-zero if any plate fails.
- `boundary` builds a labeled contact sheet of the last frames of one cut and the first frames of the next, for checking cut continuity.

## mixcheck.py (audio and lip-sync QC)

Checks the master mix and lip-sync traces. Needs Python 3.10+ standard library and `ffmpeg`/`ffprobe` on PATH. Copy `templates/CUTS-TEMPLATE.csv` and `templates/RIG-TEMPLATE.csv` into your episode folder to start the manifests.

```bash
python3 scripts/mixcheck.py audio \
  --cuts my-episode/CUTS.csv --master my-episode/output/master.mov \
  [--target-lufs -14.0] [--lufs-tol 1.5] [--max-peak -1.0]

python3 scripts/mixcheck.py align \
  --rig my-episode/RIG.csv --master my-episode/output/master.mov \
  --stems-dir my-episode/audio/dialogue

python3 scripts/mixcheck.py rigsync \
  --rig my-episode/RIG.csv --perf-dir output/perf
```

- `audio` checks sample rate (default 48000), channels (default 2), duration against `CUTS.csv`, integrated loudness (default -14.0 LUFS +/- 1.5) and true peak (default at or below -1.0 dBTP).
- `align` measures where each dry dialogue take (`dry_take` in `RIG.csv`) sits inside the master mix, using normalized cross-correlation, and reports drift in frames.
- `rigsync` checks each `<cut>_raw-performance.json` trace (written by `rhubarb_cel_rig.py --raw-performance-out`) against `RIG.csv`: trace length, lead-in offset, stuck or never-opening mouth, and stepped frame pairs. `RIG.csv` needs the columns `cut`, `line`, `dry_take`, `plate_start`, `line_start`, `line_offset_in_plate`, `frames`.

Each subcommand writes a JSON report to its output folder (default `mixcheck-out`) and exits non-zero on failure.

## Tests

```bash
python3 -m pip install pytest numpy opencv-python Pillow
python3 -m pytest -q tests
```

`tests/` covers `platecheck.py`, `mixcheck.py`, the `--raw-performance-out` trace, the WAV reader, optional JSON manifests, render-profile defaults, continuity gates, checksum archives, example files, and a public sanitization scan. Media fixtures are generated in temporary folders at test time; tests that need `ffmpeg`/`ffprobe` or `Pillow` are skipped if those are missing.

### Optional JSON manifests and continuity gate

```bash
python3 scripts/validate_manifest.py --dir examples
python3 scripts/continuity_gate.py --review examples/02-proof-slice/CONTINUITY-REVIEW.json \
  --shot-status examples/02-proof-slice/SHOT-STATUS.json \
  --turnaround examples/02-proof-slice/TURNAROUND-CAMERAS.json --dry-run
python3 scripts/checksum_bundle.py write --root my-episode --out my-episode/SHA256SUMS.txt
python3 scripts/make_production_examples.py          # validate examples; --ffmpeg for a tiny splice
```

These scripts use the Python standard library only. They do not replace `build_episode.py`. The 12-column shot list, `AUDIO-BUS.csv`, engine `CUTS.csv`, and `RIG.csv` contracts are unchanged.
