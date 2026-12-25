# VISUAL BIBLE: [SERIES OR FILM] [VERSION]

Status: DRAFT (lock after Producer approval)
Maturity: [verified / experimental / planned]

Lock this bible **before** generating talking or action clips, and **before** fanning out parallel sequence lanes. A locked bible is the spatial source of truth. Single-clip QA is not enough.

## 1. Locked assets

Use the canon registry ([CANON-REGISTRY.example.json](CANON-REGISTRY.example.json)) as the index. Every hero hard-surface asset (vessel, vehicle, key prop) and every speaking character listed below must have a version and, once locked, a SHA-256.

| ID | Kind | Name | Version | Turnaround | Checksum | Status |
|---|---|---|---|---|---|---|
| [CHAR-001] | character | [callsign] | 1 | [path] | [sha256 or pending] | [draft / locked] |
| [VES-001] | vessel | [name] | 1 | [path] | [sha256 or pending] | [draft / locked] |
| [SET-001] | set | [name] | 1 | [path] | [sha256 or pending] | [draft / locked] |
| [PROP-001] | prop | [name] | 1 | [path] | [sha256 or pending] | [draft / locked] |

## 2. 3D-locked turnaround rule (hard-surface)

Do not generate four orthographic views of a ship, vehicle, or hero prop from independent 2D prompts. That produces geometry that cannot exist in 3D (axis flips between front, side, and ventral views).

Verified method:

1. Model the asset once in a 3D tool you install yourself (for example Blender 4.x LTS; CPU-only blocking is enough).
2. Store named cameras in that one scene file. See [TURNAROUND-CAMERA-BLOCK.example.json](TURNAROUND-CAMERA-BLOCK.example.json).
3. Render the four blocking views from those cameras.
4. Apply any photoreal detailing pass **anchored to each render**, not as a new invention.
5. Lock the 4-panel sheet with SHA-256 before any video generation.
6. Named cameras also give deterministic establishing and action blocking frames later.

## 3. Cut-to-cut spatial continuity hard gate

After each sequence is assembled, compare every adjacent pair side-by-side against the locked sheets:

- silhouette
- screen direction
- set architecture
- prop persistence
- lighting temperature

Record the review in [CONTINUITY-REVIEW.example.json](CONTINUITY-REVIEW.example.json) and run `scripts/continuity_gate.py`. Unreviewed or failed axes fail the gate. Impressive single shots that break continuity are a sizzle-reel failure, not a pass.

## 4. Character animation rules

- Talking shots are voice-first: lock the WAV, then drive the mouth from that audio (cel-rig or native audiovisual generation plus QA).
- **Anti-2.5D still-image acting:** pans and zooms on a still frame with a flat voiceover fail the cinematic gate for narrative acting shots. Do not use them as a substitute for performance.
- Mouth and anatomy QA on every talking shot: catch shut mouths, random motion, robotic cadence, and uncanny anatomy (for example human teeth on a stylized non-human face).
- Off-screen VO, comms, narration, backs of heads, helmets, and characters with no mouth: no lip sync. Local CPU TTS is allowed for those lines.

## 5. Approvals

| Item | Version | Status | Date |
|---|---|---|---|
| Canon registry | [n] | [draft / locked] | [date] |
| Turnaround sheets | [n] | [draft / locked] | [date] |
| This Visual Bible | [n] | [draft / locked] | [date] |
