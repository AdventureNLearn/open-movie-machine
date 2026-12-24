# Tier 1 — Talking avatar (Keeper Wren)

Generic public-domain concept: a lighthouse keeper records a weather notice. One character, one locked line, voice-first.

## Maturity

| Item | Label | Notes |
|---|---|---|
| Voice-first order (WAV before picture) | **Verified** | Playbook + `rhubarb_cel_rig.py` |
| 60 fps cel-rig lip sync from locked audio | **Verified** | `scripts/make_lip_sync_smoke_test.py` |
| Mouth / anatomy QA checklist | **Verified** (process) | Visual Bible + mixcheck `rigsync` |
| Native audiovisual talking take + ASR pacing check | **Experimental** | Optional; not automated in this engine |
| Local CPU TTS for this on-camera line | **Planned for this example** | On-camera lines should be a performance take, not TTS |

## Anti-pattern

Do not Ken-Burns a still of Wren and lay a flat voiceover on it. That fails the cinematic acting gate.

## Run

```bash
python3 scripts/validate_manifest.py --dir examples/01-talking-avatar
# Cel-rig path (synthetic plates, not this character art):
python3 scripts/make_lip_sync_smoke_test.py
```
