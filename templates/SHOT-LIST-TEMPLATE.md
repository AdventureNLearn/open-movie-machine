# [SERIES NAME] [SEASON][EPISODE] "[EPISODE TITLE]": Shot List [VERSION]

Status: DRAFT
Frame rate: [24] fps
Target runtime: [MM:SS]

## 1. Visual rules

### Look
- [Describe the overall look in one or two lines.]

### Palette
| Token | Name | Hex | Use |
|---|---|---|---|
| [token] | [name] | [#000000] | [where it is used] |

### Camera language
- [Per scene or act: framing and moves.]

### Lighting moods
- [Per scene or act.]

### Lip-sync policy
- Close-ups and medium close-ups of a speaking character get synced mouths, driven by the locked dialogue WAV.
- Upper lip stays still; only the lower jaw moves; mouth closed on silence.
- Wides, backs, helmets and small figures: no sync.
- Narration and off-screen comms: no sync.
- Characters with no mouth: never sync.

### Transitions
- **Chained:** last frame of one clip is the first frame of the next.
- **Match cut:** a shape or motion links two shots.
- **Sound carryover / J-cut:** sound from the next shot starts before the picture changes.
- **Dissolve:** soft blend for time or place changes.
- **Hard cut:** only for jolts.
- **Cut:** plain cut.

## 2. Shot list

### [SCENE NAME] ([IN] to [OUT], [N] shots, [S] s)

| Shot | In | Out | Sec | Scene | Framing and lens feel | Camera move | Lighting | Characters | Dialogue / SFX | Lip sync | Transition to next shot |
|---|---|---|---|---|---|---|---|---|---|---|---|
| [SC-01] | 0:00 | 0:04 | 4 | [scene] | [framing] | [move] | [lighting] | [characters or none] | [line or sound] | [yes/no] | [transition] |
| [SC-02] | 0:04 | 0:09 | 5 | [scene] | [framing] | [move] | [lighting] | [characters or none] | [line or sound] | [yes/no] | [transition] |

### Timing math

| Scene | Shots | Seconds | Frames |
|---|---|---|---|
| [scene] | [N] | [S] | [S x fps] |
| **Total** | [N] | [S] | [frames] |

## 3. Continuity (optional)

After picture, fill a continuity review for adjacent shots ([CONTINUITY-REVIEW.example.json](CONTINUITY-REVIEW.example.json)) and run `scripts/continuity_gate.py`. The 12-column table above is unchanged and is still what `build_episode.py` reads.

## Optional credit

Optional end-credits line (not required):

```
Built with Open Movie Machine by @AdventureNLearn
```
