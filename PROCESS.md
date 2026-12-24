# Movie Machine Process Playbook

A practical, generic playbook for making an animated episode with the Movie Machine process. Replace the bracketed placeholders with your own series details.

## Roles

| Role | Owns |
|---|---|
| **Producer** | Story direction, approvals, locks, final sign-off |
| **Director** | Script, shot list, visual rules, picture quality |
| **Sound Designer** | Sound palette, voices, dialogue, music, sound effects, ambience, mix |
| **Assembly Engineer** | Deterministic FFmpeg assembly, manifests, technical QA |

Keep a short `STATUS.md` that says which stage is current, what is locked, and what is waiting for the Producer. A blank file is [templates/STATUS-TEMPLATE.md](templates/STATUS-TEMPLATE.md).

Capability labels used in this playbook and in [docs/PRODUCTION-LESSONS.md](docs/PRODUCTION-LESSONS.md): **Verified** (engine or enforceable gate), **Experimental** (partly automated), **Planned** (architecture only).

## Stage gates

Each stage is locked by the Producer before the next one starts. When something changes after a lock, write a new version and keep the old one.

1. Script lock
2. Shot list lock
3. Voice and dialogue lock
4. Picture lock (per shot)
5. Audio bus lock
6. Assembly and QA
7. Final cut approval

## Step 1: Script

- Write the episode script with scene headings, action lines and dialogue.
- Give every speaking character a fixed name or callsign.
- Mark lines that are voice-over, heard over comms, or spoken by a character with no mouth.
- Lock the script before planning shots.

## Step 2: Shot list

- Use [templates/SHOT-LIST-TEMPLATE.md](templates/SHOT-LIST-TEMPLATE.md).
- One row per shot: shot ID, in and out timecodes, length in seconds, scene, framing, camera move, lighting, characters, dialogue and sound, lip-sync flag, transition to the next shot.
- Work in frames. Pick one frame rate (for example 24 fps) and keep it everywhere. At 24 fps, 1 second = 24 frames.
- Check the timing math: shot lengths add up to each scene, and scenes add up to the episode runtime.
- Lock the shot list.

## Step 3: Voice-first audio and lip sync

**Lesson learned from Episode 1 of the first series built with this process:** the picture clips were generated before the dialogue tracks existed, so the mouths were animated from text prompts, not from the voices. Many mouths stayed shut, and others moved at random, out of time with the words. Moving the audio could not fix it, because a shut mouth cannot open and random motion cannot be lined up with speech after the fact. There was also one placement bug where several short lines in a multi-character shot were stacked at the start instead of placed on each character's own cut.

Do it in this order instead:

1. **Pick voices first.** Audition a few voice options per character and have the Producer lock one.
2. **Record and lock every dialogue line as its own WAV** before any talking shot is made. Keep one file per line, named by line ID.
3. **Measure each line**: duration, and where the syllables and pauses fall.
4. **Place each line on the timeline** at its exact start frame from the shot list. In shots with several speakers, place each line on that speaker's own cut.
5. **Make the talking shots from the locked audio.** Drive mouth movement from the locked WAV, frame by frame. Keep the upper lip still and move only the lower jaw. Close the mouth on silence. Keep the look consistent with your style contract (no unwanted teeth or grins if your style forbids them). For 60 fps cel-rig plates, `scripts/rhubarb_cel_rig.py` can render from locked audio, Rhubarb mouth cues, and a character config (see [templates/CHARACTER-RIG-CONFIG.example.json](templates/CHARACTER-RIG-CONFIG.example.json)).
6. **Skip lip sync where it does not apply:** wide shots, backs of heads, helmets, small figures, voice-over narration, off-screen comms, and characters with no mouth.
7. **Run a small pilot first.** Lip sync a handful of talking shots, have the Producer watch them, then do the rest.
8. **Check sync** shot by shot: the mouth opens on the first sound and closes when the line ends.

## Step 3b: Canon registry and Visual Bible (before picture)

Do this after the script lock and before generating talking or action clips. Lock the Visual Bible **before** starting parallel sequence lanes.

- Fill a versioned canon registry: [templates/CANON-REGISTRY.example.json](templates/CANON-REGISTRY.example.json).
- For hero hard-surface assets, build a 3D-locked four-view turnaround from named cameras in one scene file ([templates/TURNAROUND-CAMERA-BLOCK.example.json](templates/TURNAROUND-CAMERA-BLOCK.example.json)). Do not invent four views from independent 2D prompts.
- Write the Visual Bible: [templates/VISUAL-BIBLE-TEMPLATE.md](templates/VISUAL-BIBLE-TEMPLATE.md).
- Validate JSON with `python3 scripts/validate_manifest.py --file CANON-REGISTRY.json`.

## Step 4: Picture

- Lock a style contract first: [templates/STYLE-CONTRACT-TEMPLATE.md](templates/STYLE-CONTRACT-TEMPLATE.md).
- Make an approved first-frame still for each shot from the locked character designs, then turn it into a clip.
- Keep generated clips short and chain clips for longer shots.
- Reject or trim clips where designs drift, characters turn the wrong way, or unwanted text or logos appear.
- **Anti-2.5D still-image acting:** do not use a pan/zoom on a still plus a flat voiceover as a narrative acting shot.
- **Continuity hard gate:** after a sequence is cut, compare adjacent shots to the locked sheets and record [templates/CONTINUITY-REVIEW.example.json](templates/CONTINUITY-REVIEW.example.json). `python3 scripts/continuity_gate.py --review CONTINUITY-REVIEW.json` fails unreviewed or failed axes.
- Track shot status in [templates/SHOT-STATUS.example.json](templates/SHOT-STATUS.example.json). Re-shoot only failing shots (bisectional re-shoot) and re-assemble. Never overwrite a locked checksummed clip; archive it with `scripts/checksum_bundle.py archive`.
- Minor acting notes go in [templates/POLISH-PASS-NOTES-TEMPLATE.md](templates/POLISH-PASS-NOTES-TEMPLATE.md) and do not block the next sequence.
- Lock each shot. Work on copies when fixing a locked shot, and never overwrite the locked file.

## Step 5: Sound design and audio bus

- Write a sound palette first: [templates/SOUND-STYLE-TEMPLATE.md](templates/SOUND-STYLE-TEMPLATE.md). Every sound should fit the palette.
- Use only music and sounds you have the right to use, and record the license and attribution for each.
- Fill in [templates/AUDIO-BUS-TEMPLATE.csv](templates/AUDIO-BUS-TEMPLATE.csv): one row per cue, with bus (dialogue, music, sfx, ambience), file, in and out frames, gain, fades, pre-lap and ducking.
- Mark intentional silences as rows so they are not treated as mistakes.
- **Anti-click fades:** every sound effect and ambience cue needs a short fade at its edges. `scripts/build_episode.py` adds a 10 ms fade at the start and end of any sound effect or ambience row whose fade is 0, which prevents clicks at hard cuts. Intentional silences never get fades.
- Check that no dialogue line runs past its shot and that no two dialogue lines overlap unless planned.

## Step 6: Deterministic FFmpeg assembly

- Assemble from the locked shot list, locked clips and the locked audio bus, so the same inputs always give the same output.
- Keep SHA-256 checksums of locked inputs, and check them before and after the build.
- Use placeholder cards for missing clips so the cut always builds end to end.
- Build with `scripts/build_episode.py`. See [scripts/README.md](scripts/README.md) for usage and safe defaults.
- Optional render profiles ([templates/RENDER-PROFILES.json](templates/RENDER-PROFILES.json)): omit `--profile` for the historical 1920×1080 / -14 LUFS default, or pass `--profile iteration_720p24` for 1280×720, -16 LUFS measurement, and a non-normalizing true-peak limiter. Explicit `--width` / `--target-lufs` flags override a profile.
- Optional `--json-report` writes a QA receipt (`omm.qa_receipt.v1`) without replacing the Markdown build report.

## Step 7: Loudness and technical QA

- Target integrated loudness: **-14 LUFS**.
- True peak: **at or below -1.4 dBTP**. Limit true peak with oversampling (for example 4x), because AAC encoding can push inter-sample peaks above the sample peak.
- Measure the final encoded file, not just the mix before encoding.
- Check: exact frame count and runtime, constant frame rate, 0 decode errors (`ffmpeg -v error -i <file> -f null -`), 0 unplanned dialogue overlaps, and sync between picture and dialogue.
- Make a smaller copy for phones if needed (`--phone-copy`), and run the same checks on it.
- `scripts/build_episode.py` writes a build report with these checks and the output SHA-256.
- For 60 fps plate workflows, optionally run `scripts/platecheck.py` against a `CUTS.csv` (see [templates/CUTS-TEMPLATE.csv](templates/CUTS-TEMPLATE.csv)) and `scripts/mixcheck.py` against the master mix and a `RIG.csv` (see [templates/RIG-TEMPLATE.csv](templates/RIG-TEMPLATE.csv)).
- Write checksums (`SHA-256`) and a short notes file for every deliverable.

## Step 8: Final approval and release

- The Producer watches the full cut and approves it.
- Nothing is published, pushed or posted without the Producer's clear yes.
- Record lessons learned in the playbook before starting the next episode.

## Step 9: Handoffs, parallel lanes, and feature-length planning

- Package a provider-independent bundle with [templates/HANDOFF-BUNDLE.example.json](templates/HANDOFF-BUNDLE.example.json) and `scripts/checksum_bundle.py write`. Relative paths only.
- Parallel sequence lanes: one call-budget file per lane ([templates/CALL-BUDGET.example.json](templates/CALL-BUDGET.example.json)). Set `max_generation_calls` under your own provider ceiling with a safety margin. This repo does not record account quotas.
- Feature-length films: [templates/SEQUENCE-BLUEPRINT-TEMPLATE.md](templates/SEQUENCE-BLUEPRINT-TEMPLATE.md) (4 acts, 54 sequences of about 100 seconds). A filled example is [examples/05-feature-length/](examples/05-feature-length/). Assembling all 54 sequences as one program is **Planned**; assembling any one sequence with `build_episode.py` is **Verified**.

Worked generic examples (talking avatar, proof slice, short, episodic, feature) are under [examples/](examples/).

## Optional credit

Credit is not required to use this template for your own series. If you would like to credit it, you can add this line to your end credits:

```
Built with Open Movie Machine by @AdventureNLearn
```

The template's own licenses are listed in [README.md](README.md#license).
