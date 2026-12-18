# Implementation Plan and Acceptance Criteria

## Milestone 0 — Repository bootstrap

1. Owner creates a separate public repository, recommended name: `AdventureNLearn/open-movie-maker-studio`.
2. Copy this handoff package into the new repository under `docs/`.
3. Add an appropriate license and attribution policy after Owner confirmation.
4. Establish default branch protection/review expectations as desired by the Owner.
5. Add a README describing the frontend-only status and local-first direction.

**Exit criteria:** clean standalone repository; no production assets, credentials, or unrelated engine changes.

## Milestone 1 — Studio shell and dashboard

Implement:
- Vite + React + TypeScript baseline.
- Responsive app shell, sidebar, top bar, routing/navigation.
- Dashboard with sample/recent-project empty states.
- Project metadata creation/listing/editing.
- Local persistence for metadata.
- Consistent visual tokens and reusable components.

Acceptance:
- App installs and runs using documented commands.
- Production build completes without errors.
- Navigation works on desktop and mobile widths.
- Create, rename, reopen, and archive project metadata flows work.
- Reloading the app preserves project metadata.
- Empty states are honest and actionable.
- No private production material is bundled.

## Milestone 2 — Production workspace

Implement:
- Scene and shot list CRUD/reordering.
- Asset catalog metadata and categories.
- Timeline scaffold with clearly labeled sample/demo content.
- Preview panel with honest no-preview state and safe local preview selection.
- Render settings editor, including 24–200 FPS slider.

Acceptance:
- Scene/shot edits persist and remain scoped to the correct project.
- Asset metadata can be edited without triggering asset regeneration.
- Timeline displays durations and tracks without implying unsupported editing.
- FPS control accepts every integer from 24 through 200.
- Preset ticks are available at 24, 30, 48, 60, 90, 120, 144, and 200.
- For known duration, frame estimate equals ceil(duration × FPS).
- Relative workload estimate is computed against 24 FPS.
- Keyboard users can operate the slider and numeric field.
- Audio duration is not quantized or rewritten by FPS setting.
- Render execution is visibly unavailable while no companion is connected.

## Milestone 3 — Integration design and local companion

Do not begin until Milestones 1–2 are reviewed and accepted. Implement a narrow, versioned local API according to ENGINE-INTEGRATION.md.

Acceptance:
- Companion health/version handshake works.
- Requests are schema-validated.
- Only allowlisted operations and known engine scripts can be invoked.
- No arbitrary shell execution or arbitrary filesystem access.
- User explicitly chooses/authorizes project root.
- Job status and logs are accurately surfaced.
- Failure, cancellation, timeout, and disconnect states are tested.
- CORS/origin restrictions and local API authentication/CSRF protections are addressed.

## Milestone 4 — Real render and QC workflow

Implement only after companion integration is proven:
- Submit a render request.
- Poll/subscribe for real job progress.
- Display actual output paths and logs.
- Run appropriate frame-count, duration, sync, loudness, true-peak, and decode checks.

Acceptance:
- Integration tests use a disposable synthetic project.
- Rendered output is verified with ffprobe/FFmpeg.
- No UI success state is shown until companion confirms success and output verification passes.
- FPS variants are tested at 24, 60, 120, and 200 on the same short sample.
- Benchmark records include hardware, resolution, codec, elapsed time, output size, and achieved throughput.

## Required automated checks

At minimum:
- TypeScript typecheck.
- Lint.
- Unit tests for domain calculations and state.
- Component tests for navigation and render settings.
- Playwright smoke test for create project → edit settings → reload.
- Build test in CI (if CI is added, document exactly what runs and avoid secrets).

## Handoff completion checklist

- [ ] Standalone repository exists.
- [ ] README and license are approved.
- [ ] App shell and dashboard are implemented.
- [ ] Project metadata persists.
- [ ] Scene/shot and asset catalog work.
- [ ] Timeline and preview have truthful placeholder states.
- [ ] 24–200 FPS settings control works and is tested.
- [ ] No fake rendering/progress/completion claims.
- [ ] Security and privacy requirements reviewed.
- [ ] Owner has reviewed the implementation before merge/release.