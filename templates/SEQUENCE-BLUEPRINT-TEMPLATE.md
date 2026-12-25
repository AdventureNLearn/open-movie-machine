# SEQUENCE BLUEPRINT: [FILM TITLE] [VERSION]

Status: DRAFT
Kind: feature
Target: 4 acts, 54 sequences, about 100 seconds each, about 90 minutes total
Frame rate: 24 fps
Render profile: [broadcast_1080p24 / iteration_720p24]

This is a planning document. It does not assemble picture. Fill sequence rows before writing per-sequence shot lists. Cross-sequence continuity (costume, vessel damage, time of day, prop state) is tracked in the notes column and in the canon registry.

## Runtime math

| Act | Sequences | Seconds (plan) | Frames at 24 fps |
|---|---|---|---|
| I | 01–14 (14) | 1400 | 33600 |
| II | 15–28 (14) | 1400 | 33600 |
| III | 29–42 (14) | 1400 | 33600 |
| IV | 43–54 (12) | 1200 | 28800 |
| **Total** | **54** | **5400 (~90 min)** | **129600** |

Adjust per-sequence lengths so the film still adds to the target. Keep one frame rate everywhere.

## Sequences

| Seq | Act | Plan sec | Location | What happens | Continuity carry | Parallel lane |
|---|---|---|---|---|---|---|
| SEQ-01 | I | 100 | [place] | [one-line action] | [state that must persist] | A |
| SEQ-02 | I | 100 | [place] | [one-line action] | [state] | A |

Copy rows through SEQ-54. Do not start lanes B or C until the Visual Bible is locked.

## Parallel lanes (after bible lock)

| Lane | Sequences | Call budget file | Notes |
|---|---|---|---|
| A | [ids] | CALL-BUDGET.json | One sequence pipeline |
| B | [ids] | [file] | Do not start before bible lock |
| C | [ids] | [file] | Do not start before bible lock |

Each lane keeps its own `SHOT-STATUS.json` so a failed shot is re-shot and spliced without regenerating the whole sequence.

## Cross-sequence continuity log

| After seq | Character / vessel / prop | State now | Next seq that must match |
|---|---|---|---|
| SEQ-01 | [id] | [state] | SEQ-02 |
