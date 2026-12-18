# 200 FPS Motion-Rate Scale — Exploration

**Status:** Exploratory design; not a change to the default production pipeline.  
**Branch:** explore/200fps-rendering  
**Base:** main

## Goal

Explore a user-adjustable motion-rate control that can move from the established 24 FPS workflow up to a genuine 200 FPS render. The control changes the number of motion samples generated per second; it must not merely relabel or duplicate a 24/60 FPS video.

## Proposed control

Use one continuous slider with a displayed numeric readout:

- **Minimum:** 24 FPS
- **Maximum:** 200 FPS
- **Default:** 60 FPS for this experimental renderer (existing production defaults remain unchanged)
- **Step:** 1 FPS
- **Suggested snap marks:** 24, 30, 48, 60, 90, 120, 144, 200 FPS

The user should be able to drag continuously, type an exact FPS value, or select a snap mark. The UI should always show both the selected FPS and the estimated frame count for the chosen shot duration.

### Frame-count estimate

For duration D seconds and selected rate F FPS:

frames = ceil(D × F)

Examples for a 10-second shot:

| Slider value | Frames generated | Relative to 24 FPS |
|---:|---:|---:|
| 24 FPS | 240 | 1× |
| 30 FPS | 300 | 1.25× |
| 48 FPS | 480 | 2× |
| 60 FPS | 600 | 2.5× |
| 90 FPS | 900 | 3.75× |
| 120 FPS | 1,200 | 5× |
| 144 FPS | 1,440 | 6× |
| 200 FPS | 2,000 | 8.33× |

## What the current renderer already does

scripts/rhubarb_cel_rig.py already accepts --fps (or video.fps in the character config), calculates a frame count from audio duration, samples its animation curves at each frame midpoint, advances its spring channels using the selected frame rate, and streams every rendered frame to FFmpeg. This means a 200 FPS render path is already substantially present in the CPU cel-rig renderer.

The existing renderer is not restricted to repeating 60 FPS frames: its time-dependent facial, head, spring, and audio-envelope channels are evaluated at the selected rate. Rhubarb's phoneme cues remain timed intervals, while the renderer synthesizes intermediate visual states between cue boundaries.

The assembly engine's --fps option also controls output timing, but converting a lower-rate source to 200 FPS does not create new animation detail. A true high-rate result requires source animation to be sampled or generated at the target rate before assembly.

## Slider behavior and safeguards

1. Keep the existing production defaults unchanged. The experiment is opt-in.
2. Treat the slider as a **motion sampling rate**, not a quality or resolution setting.
3. Validate values in the inclusive 24–200 FPS range in the proposed UI. Preserve the renderer's existing direct --fps interface for advanced/manual use unless a later compatibility review chooses to constrain it.
4. Estimate render workload before starting: frame count, output duration, and a rough relative workload against the 24 FPS baseline.
5. Warn that memory, CPU time, encoding time, and file size can rise with frame count. Actual cost also depends on resolution, effects, codec, and hardware.
6. Keep audio duration and synchronization authoritative. Use frame timestamps derived from the selected FPS; do not round all timing to 24/60 FPS boundaries.
7. Preserve source assets. Regenerate motion frames, not character plates, backgrounds, or other unchanged art assets.
8. Never silently interpolate or duplicate frames to claim the selected motion rate. If a future mode uses optical-flow interpolation, label it clearly as interpolation rather than native motion sampling.

## Suggested experiment stages

### Stage A — Baseline and correctness

Render the same short dialogue/performance segment at 24, 60, 120, and 200 FPS. Verify:
- expected frame count and duration;
- audio start/end alignment and lip-sync timing;
- no dropped frames or timestamp discontinuities;
- representative frame differences show the animation is being evaluated at new time samples;
- nose-bridge and other existing cel-rig visual invariants remain valid.

### Stage B — Performance characterization

Record render wall time, average frame time, peak memory if available, output size, resolution, codec settings, and frames per second achieved by the renderer. Compare scaling against 24 FPS; do not assume render time scales perfectly linearly.

### Stage C — Slider integration

Only after the renderer experiment is validated, add a front-end slider or equivalent control. The control should pass its exact selected FPS to the renderer and show the frame-count/workload estimate before rendering.

## Current limitations / open questions

- The existing 60 FPS cel-rig script contains a few comments and descriptions that still call it a 60 FPS pipeline; those should be generalized if the experiment becomes production-ready.
- The renderer rounds the configured FPS to an integer before frame generation. The proposed slider is integer FPS, so that is compatible.
- Rhubarb cue boundaries are not themselves newly generated at 200 Hz. The visual state is evaluated at 200 samples per second, but phoneme recognition remains based on cue intervals.
- A 200 FPS export is not automatically perceptually better. Motion content, temporal consistency, source detail, display support, and playback pipeline all matter.
- The present CPU implementation may be too slow for real-time 200 FPS at full resolution. Benchmark before promising throughput.

## Recommendation

Prototype the slider as a thin control over the existing renderer's --fps input, with 24–200 FPS bounds and snap marks. Do not fork or replace the assembly engine. First establish that 200 FPS cel-rig renders are temporally correct and visually useful; then decide whether a dedicated animation-rendering module or UI is warranted.
