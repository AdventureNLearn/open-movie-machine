# Interface and Interaction Specification

## Overall shell

Desktop layout:
- Left sidebar: product identity and primary destinations.
- Top bar: current project/breadcrumb, local-engine connection state, help/settings access.
- Main workspace: responsive feature content with a consistent spacing/grid system.

Mobile/tablet:
- Sidebar becomes a drawer or compact navigation.
- Panels stack vertically.
- Timeline supports horizontal scrolling without causing page-wide overflow.
- Critical controls remain reachable and usable by touch and keyboard.

## Dashboard

Show:
- Recent projects (clearly distinguish sample projects).
- Create/open project actions.
- Project activity or next-step checklist.
- Engine connection status with a plain-language explanation.
- Recent render jobs only when real job data exists; otherwise show an honest empty state.

Do not fabricate live progress, estimated completion times, or render history.

## Projects

Project list fields:
- Project name.
- Series/production label (optional).
- Last opened/updated timestamp.
- Local project path only when supplied by a connected local companion; otherwise display “Not linked to a local folder”.
- Status (draft, active, archived).

Actions:
- Create project.
- Open project.
- Rename project.
- Archive project (confirm before destructive or hard-delete behavior).
- Link local folder only when the companion is connected.

## Scenes and shots

Provide a project outline:
- Scene identifier and title.
- Shot identifier, duration, description, framing/camera notes.
- Character and asset references.
- Dialogue/audio references and lip-sync flag.
- Shot source/clip state.

Allow adding, editing, reordering, and removing scene/shot metadata. Confirm destructive removal. Do not imply that a shot has rendered media unless a real file reference exists.

## Asset library

Categories:
- Characters/rigs.
- Backgrounds/environments.
- Props.
- Audio.
- Fonts and other production resources.

Each asset entry should support name, category, source/reference, preview when available, license/attribution notes, and tags. Keep original assets reusable and independent from rendered output. Editing asset metadata must not trigger regeneration.

Do not ingest or publish private media by default. Avoid sample content derived from private productions.

## Preview monitor

Milestone 1:
- A neutral placeholder preview area with a clear “No preview loaded” state.
- Support a local image/video preview only when a user explicitly selects a file through a supported browser file picker, and keep the preview local to the session.
- Display basic metadata when known (scene, shot, dimensions, duration, source FPS).

Future:
- Companion-provided frame/clip preview and playback.
- Clear stale/unsupported media states.

Never display a fabricated animation as though it were the current project output.

## Timeline

Milestone 1:
- Visual timeline scaffold with tracks for video/shot blocks, dialogue, music, and sound effects.
- Show shot order and duration using sample data only when visibly labeled.
- Basic selection and metadata editing may be implemented.
- No claim of frame-accurate editing or export unless connected to engine functionality.

Future:
- Real clip placement, waveform display, frame/time ruler, playback and scrubbing, and companion synchronization.

## Render Studio

Controls:
- Output FPS: integer slider 24–200, step 1.
- Preset ticks: 24, 30, 48, 60, 90, 120, 144, 200.
- Numeric readout and exact numeric entry.
- Resolution selector (initially display-only or configuration-only).
- Output format/quality settings only where values are understood and validated.
- Shot/sequence duration estimate where duration is known.
- Frame count estimate: ceil(duration_seconds × fps).
- Relative frame workload compared with 24 FPS baseline.

Warnings:
- Higher FPS increases frame count and can increase CPU time, memory, encode time, and file size.
- Performance depends on resolution, rig complexity, effects, codec, and hardware.
- A higher output FPS does not make a low-FPS source contain genuine new motion samples.
- Do not claim interpolation is occurring unless a real, tested interpolation stage exists.
- Preserve audio time as authoritative; do not round audio timing to a fixed frame grid.

Milestone 1 control is a render-settings editor only. The “Render” action must be disabled or explicitly labeled “Rendering companion not connected” until a real adapter is implemented. A UI preview may calculate frame counts, but it must not create a fake job.

## Render queue

Show actual jobs only when returned by the companion. Each job should have:
- Job ID.
- Project/scene/shot scope.
- Requested FPS and resolution.
- Status: queued, running, succeeded, failed, cancelled.
- Progress only when supplied by the renderer.
- Output path only when returned by the companion.
- Error summary and a way to inspect logs where safe.

## Quality Control

Display checks as not-run, passed, warning, or failed. Planned checks include:
- Expected frame count and duration.
- Audio/video synchronization.
- Audio loudness and true peak when applicable.
- Decode validation.
- Missing media and invalid references.

Do not show “passed” for checks that have not run.

## Settings

Include:
- Theme preference if supported.
- Local engine connection status and endpoint information only when connected.
- Application version.
- Privacy/security notes.
- Link to documentation and issue reporting.

## UI copy rules

Prefer explicit language:
- “Not connected” instead of “Offline” if the companion state is unknown.
- “Estimate” instead of “Expected render time” unless benchmark data supports the estimate.
- “Render settings saved” only when persistence succeeds.
- “Preview” only for actual selected media or clearly labeled illustrative placeholders.