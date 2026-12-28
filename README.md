# Open Movie Machine

A blank, ready-to-use template for making your own animated series with the Movie Machine process. Clone it, fill in the templates, and build your episode with the included assembly script.

It was developed while making the animated series *THE FROG CREW*. That series stays in its own private production repo; this repo is a clean, blank starting point for anyone. The public *THE FROG CREW* material here is limited to a short series description and an optional community form for guest character requests (see the bottom of this page).

## Risks / Read First

Please read this before you clone, run, or post anything.

- **Security boundary.** This repo holds templates, a process playbook and local assembly scripts only. It holds no private production files, no API keys and no secrets. Keep your own keys and tokens out of the repo, out of Issues, and out of committed files. `.gitignore` ignores `.env`, credential files, local render and QC output, and OS/editor junk.
- **Local execution.** Assembly runs **FFmpeg and Python on your own machine**. Read a script before you run it. The scripts here pass commands as argument lists, never use `shell=True`, and give child processes a minimal environment with only `PATH`, `HOME`, `TMPDIR` and `LANG`. They make no network calls.
- **No automated bots.** Nothing in this repo runs automatically on Issues, pull requests or pushes. There are no GitHub Actions workflows. Community requests are read by hand by [@AdventureNLearn](https://github.com/AdventureNLearn).
- **Public Issues.** Anything posted in an Issue is public, and it stays public. GitHub keeps Issue history, and copies can be cached or stored elsewhere by others. Assume anything you type can be seen by anyone, forever.
- **No personal data.** Do not post email addresses, addresses, phone numbers, birthdays, school names, real names, or the real name of any minor. Use made-up callsigns.
- **No copyrighted IP.** Use original characters and assets you have the right to use. Music, sound effects, voices and fonts must be licensed for your use (for example CC0 or CC BY 4.0 with attribution). Record every license.
- **Never paste keys, passwords or tokens** into an Issue.

## What is in this repo

| Path | What it is |
|---|---|
| [PROCESS.md](PROCESS.md) | Step-by-step playbook for the Movie Machine process |
| [templates/SHOT-LIST-TEMPLATE.md](templates/SHOT-LIST-TEMPLATE.md) | Blank shot list |
| [templates/AUDIO-BUS-TEMPLATE.csv](templates/AUDIO-BUS-TEMPLATE.csv) | Blank audio bus (one row per cue, placed by frame) |
| [templates/SOUND-STYLE-TEMPLATE.md](templates/SOUND-STYLE-TEMPLATE.md) | Blank sound palette |
| [templates/STYLE-CONTRACT-TEMPLATE.md](templates/STYLE-CONTRACT-TEMPLATE.md) | Blank visual style contract |
| [templates/CHARACTER-RIG-CONFIG.example.json](templates/CHARACTER-RIG-CONFIG.example.json) | Example character geometry & landmark config for 60 fps cel-rig lip sync |
| [templates/CUTS-TEMPLATE.csv](templates/CUTS-TEMPLATE.csv) | Blank 60 fps cut manifest for `platecheck.py` and `mixcheck.py audio` |
| [templates/RIG-TEMPLATE.csv](templates/RIG-TEMPLATE.csv) | Blank dialogue/rig manifest for `mixcheck.py align` and `rigsync` |
| [templates/VISUAL-BIBLE-TEMPLATE.md](templates/VISUAL-BIBLE-TEMPLATE.md) | Blank Visual Bible (turnarounds + continuity gate) |
| [templates/CANON-REGISTRY.example.json](templates/CANON-REGISTRY.example.json) | Versioned character / vessel / set / prop registry |
| [templates/RENDER-PROFILES.json](templates/RENDER-PROFILES.json) | Named assembly profiles (`broadcast_1080p24`, `iteration_720p24`) |
| [docs/PRODUCTION-LESSONS.md](docs/PRODUCTION-LESSONS.md) | Cinematic production lessons (Verified / Experimental / Planned) |
| [docs/CAPABILITY-MATRIX.md](docs/CAPABILITY-MATRIX.md) | Evidence matrix |
| [docs/STUDIO-INTERFACE.md](docs/STUDIO-INTERFACE.md) | Backward-compatible contract notes for Open Movie Maker Studio |
| [examples/](examples/) | Generic talking-avatar, proof-slice, short, episodic, and feature examples |
| [schemas/](schemas/) | JSON Schema documents for the optional manifests |
| [scripts/build_episode.py](scripts/build_episode.py) | Deterministic FFmpeg assembly and loudness QA |
| [scripts/make_smoke_test.py](scripts/make_smoke_test.py) | Builds a tiny 2-shot demo project and checks the result |
| [scripts/rhubarb_cel_rig.py](scripts/rhubarb_cel_rig.py) | Local CPU 60 fps Rhubarb cel-rig lip-sync renderer |
| [scripts/make_lip_sync_smoke_test.py](scripts/make_lip_sync_smoke_test.py) | Synthetic 5-plate smoke test for `rhubarb_cel_rig.py` |
| [scripts/platecheck.py](scripts/platecheck.py) | Plate QC: checks finished 60 fps plates against `CUTS.csv` and builds cut-boundary contact sheets |
| [scripts/mixcheck.py](scripts/mixcheck.py) | Audio and lip-sync QC: master loudness and peaks, dialogue-stem alignment, and lip-sync trace checks |
| [scripts/validate_manifest.py](scripts/validate_manifest.py) | Validate optional JSON manifests (project, canon, checkpoints, handoff, profiles) |
| [scripts/continuity_gate.py](scripts/continuity_gate.py) | Cut-to-cut spatial continuity hard gate |
| [scripts/checksum_bundle.py](scripts/checksum_bundle.py) | SHA-256 write / verify / immutable superseded archive |
| [tests/](tests/) | Automated tests for the QC scripts, the raw performance trace, the WAV reader, and the production-lesson manifests |
| [scripts/README.md](scripts/README.md) | Script usage, inputs, safe defaults |
| [.github/ISSUE_TEMPLATE/](.github/ISSUE_TEMPLATE/) | Optional *THE FROG CREW* guest character request form |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to contribute, and the guest character guide |
| [SECURITY.md](SECURITY.md) | How to report a privacy leak or security problem |

## Quickstart

Requirements: Python 3.9 or newer, and FFmpeg (`ffmpeg` and `ffprobe` on PATH). Episode assembly (`build_episode.py`, `make_smoke_test.py`) uses the Python standard library only. Plate and mix QC (`platecheck.py`, `mixcheck.py`) need **Python 3.10+**. The optional 60 fps cel-rig lip-sync script (`rhubarb_cel_rig.py`) additionally uses `numpy`, `opencv-python`, `Pillow`, and optionally the Rhubarb Lip Sync CLI. Install the lip-sync dependencies with:

```bash
python3 -m pip install numpy opencv-python Pillow
```

```bash
# 1. Get the template
git clone https://github.com/AdventureNLearn/open-movie-machine.git
cd open-movie-machine

# 2. Prove it works: builds a 2-shot demo and checks 24 fps, -14 LUFS, <= -1.4 dBTP, 0 decode errors
python3 scripts/make_smoke_test.py

# 3. Start your own project from the blank templates
mkdir -p my-episode/clips my-episode/audio
cp templates/SHOT-LIST-TEMPLATE.md my-episode/SHOT-LIST.md
cp templates/AUDIO-BUS-TEMPLATE.csv my-episode/AUDIO-BUS.csv

# 4. Check your inputs without writing anything
python3 scripts/build_episode.py --shots my-episode/SHOT-LIST.md --clips my-episode/clips \
  --audio-manifest my-episode/AUDIO-BUS.csv --audio-root my-episode/audio \
  --out my-episode/output/episode.mp4 --dry-run

# 5. Build the episode, plus a small phone copy
python3 scripts/build_episode.py --shots my-episode/SHOT-LIST.md --clips my-episode/clips \
  --audio-manifest my-episode/AUDIO-BUS.csv --audio-root my-episode/audio \
  --out my-episode/output/episode.mp4 --phone-copy my-episode/output/episode-phone.mp4
```

Put each shot clip in `my-episode/clips/` named after its shot ID, for example `SC-01.mp4`. Shots with no clip become slate cards, so the cut always builds end to end. `my-episode/`, `output/` and media files are ignored by git.

## The Movie Machine process

The process is built around four roles. One person or one tool can fill more than one role.

1. **Producer** owns the story, approves each stage, and locks decisions.
2. **Director** writes the script and the shot list, and sets the visual rules.
3. **Sound Designer** builds the sound palette, and records and places dialogue, music, sound effects and ambience.
4. **Assembly Engineer** runs the deterministic FFmpeg assembly and the technical checks.

The pipeline, in order:

1. **Script.** Lock the story and dialogue first.
2. **Shot list.** Break the script into timed shots with framing, camera, lighting, characters, dialogue, lip-sync flag and transitions.
3. **Voice-first audio and lip sync.** Record and lock every dialogue line as a WAV **before** the talking shots are made, then drive mouth movement from the locked audio so mouths match the words.
4. **Audio bus.** List every audio cue in one table with exact frame positions, gains and fades.
5. **Deterministic FFmpeg assembly and loudness QA.** Assemble picture and audio the same way every time from the shot list and audio bus, then check loudness (target **-14 LUFS**, true peak at or below **-1.4 dBTP**), frame count, sync and decode errors. Optional `--profile iteration_720p24` selects 1280×720 and a non-normalizing limiter; omitting `--profile` keeps the defaults above.

Multi-sequence and feature-length work adds a locked Visual Bible, a continuity hard gate, shot-status checkpoints, and provider-independent checksummed handoffs. See [docs/PRODUCTION-LESSONS.md](docs/PRODUCTION-LESSONS.md) and [examples/](examples/).

Full steps: [PROCESS.md](PROCESS.md).

Open Movie Maker Studio ([AdventureNLearn/open-movie-maker-studio](https://github.com/AdventureNLearn/open-movie-maker-studio)) is a separate GUI. Engine CLI flags that Studio already generates stay valid; new flags and JSON manifests are optional. Contract notes: [docs/STUDIO-INTERFACE.md](docs/STUDIO-INTERFACE.md).

## Optional community channel: THE FROG CREW Guest Character Requests

This section is only for people who want to suggest a guest character for *THE FROG CREW*. You do not need it to use the template for your own series.

*THE FROG CREW* is an original animated series. Season 1 is ***The Crack in the Hourglass***: above Frog Planet, the great ship North Star keeps watch, until a crack of gold light splits the sky and sand starts falling upward. Commander Ribbit and the crew suit up to find out who, or what, is breaking time. The crew are original armored battle frogs in a dramatic, dark-armored battle-poster look, never meme frogs and never cute cartoon frogs.

How guest character requests work:

1. **You design your own frog.** Guests create their own original armored battle frog and make their own picks for look, gear and vibe.
2. **You describe it in the form.** Open a [Guest Character Request](../../issues/new?template=guest-character-request.yml) and fill in the fields: callsign, role, armor and look, personality, sample lines and voice vibe.
3. **It gets read by hand.** @AdventureNLearn reads each request and may reply in the Issue with questions or design notes.
4. **Design stage.** If your frog moves forward, you work through the design with the team and keep making your own picks.
5. **Credit.** If your frog appears in the series, you can be credited by the public X or GitHub handle you give in the form.

**Timing:** guest character work begins after Episode 1 wraps. You can send requests now, and they will be read in order.

**Inclusion:** submitting is not a promise of inclusion. Not every character will make it into the series, and a submission may be adapted to fit the story and the series style.

- [Submit a Guest Character Request](../../issues/new?template=guest-character-request.yml)
- [CONTRIBUTING.md](CONTRIBUTING.md): what makes a great guest frog, and the series style rules
- [SECURITY.md](SECURITY.md): how to report a privacy leak or abuse

Submitted character concepts stay credited to their creators. By submitting, you give @AdventureNLearn permission to adapt and feature your character in *THE FROG CREW* with credit, as stated in the request form.

## Built With / Third-Party Tool Credits

Open Movie Machine is @AdventureNLearn's production process and local assembly/QC toolkit. It is built on existing open tools. It does not invent, bundle, or replace them. You install each tool separately, and each stays under its own license.

| Tool | Used for | License |
|---|---|---|
| [Rhubarb Lip Sync](https://github.com/DanielSWolf/rhubarb-lip-sync) by Daniel S. Wolf | Optional: mouth cues for the cel-rig lip-sync script | MIT License (Rhubarb itself). Not bundled here. If you omit `--cues` and run Rhubarb with `--recognizer pocketSphinx`, Rhubarb may use its own optional PocketSphinx recognizer; that is Rhubarb's dependency, not this repo's. |
| [FFmpeg](https://ffmpeg.org/) | Assembly, encoding and loudness checks (`ffmpeg` and `ffprobe`) | GNU Lesser General Public License (LGPL) version 2.1 or later. A build that includes FFmpeg's optional GPL-covered parts is under the GNU General Public License (GPL) version 2 or later. |
| [NumPy](https://numpy.org/) | Cel-rig lip-sync script | BSD-3-Clause |
| [OpenCV](https://opencv.org/) (`opencv-python`) | Cel-rig lip-sync script | OpenCV is Apache-2.0. The `opencv-python` packaging/scripts are MIT. Official wheels may also ship other binaries (for example FFmpeg under LGPL). |
| [Pillow](https://python-pillow.org/) | Cel-rig lip-sync script and `platecheck.py boundary` contact sheets | MIT-CMU |

## License

The current license for eligible original material is [MITNC-1.0](LICENSE-MITNC) (LicenseRef-MITNC-1.0).

MITNC-1.0 applies to eligible original code, documentation and templates only to the extent AdventureNLearn holds relicensing rights. Existing Apache-2.0 and CC BY 4.0 grants remain valid, including applicable patent grants, attribution and redistribution obligations. Third-party and contributor material retains its existing licenses and notices; guest character permissions and user-created media are unchanged.

The following historical and retained licenses remain available:

- **Code (historical and retained Apache License 2.0):** previously granted rights in [`scripts/`](scripts/) and [`tests/`](tests/) remain under the Apache License, Version 2.0. The full text is in [`LICENSE-APACHE-2.0`](LICENSE-APACHE-2.0), and the [`NOTICE`](NOTICE) file records the copyright and the license split.
- **Docs and templates (historical and retained CC BY 4.0):** [`README.md`](README.md), [`PROCESS.md`](PROCESS.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md), [`scripts/README.md`](scripts/README.md), everything in [`templates/`](templates/), and [`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/) retain previously granted rights under the Creative Commons Attribution 4.0 International License. See [`LICENSE-DOCS.md`](LICENSE-DOCS.md) for the attribution notice and a copy-paste attribution line.

Optional credit: if you make a film with this template and want to credit it, you can add "Built with Open Movie Machine by @AdventureNLearn" to your credits.
