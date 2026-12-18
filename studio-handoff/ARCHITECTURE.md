# Product and Architecture

## Product definition

Open Movie Maker Studio is a standalone, browser-based production workspace for organizing animated projects and operating a local rendering workflow. It should feel like a practical creative application, not a static status dashboard.

The Studio should be useful before a renderer is connected: users can explore the interface, create local project records, organize scenes/shots, and configure render intent. Actual media processing is a separate capability supplied by a local companion/adapter.

## Architectural boundaries

### 1. Studio frontend

Responsibilities:
- Application shell, navigation, responsive layout, and accessible controls.
- Project metadata and scene/shot organization.
- Asset catalog metadata and references.
- Timeline and preview presentation.
- Render configuration, queue presentation, and job status display.
- Validation and clear capability/error states.

Non-responsibilities:
- Directly executing FFmpeg or Python in the browser.
- Uploading private project media to a hosted service by default.
- Pretending a UI-only control is connected to a rendering process.
- Reimplementing the Movie Machine assembly engine.

### 2. Local rendering companion (future integration)

A separately installed local process will expose a narrow, versioned API to the Studio. It will validate requests and invoke approved Open Movie Machine scripts locally. The companion owns filesystem access, process execution, progress reporting, and safe error handling.

Do not implement arbitrary shell-command execution or accept executable paths/arguments from untrusted project data.

### 3. Open Movie Machine engine/template

The existing repository remains the reusable production template and source of the assembly/lip-sync scripts and workflow conventions. The Studio consumes a documented integration contract; it should not fork or silently copy engine behavior.

## Suggested technology

Use a conventional TypeScript frontend:
- React + TypeScript.
- Vite for development/build.
- CSS modules or a small token-based CSS system; avoid a heavy component framework unless justified.
- Vitest + Testing Library for unit/component tests.
- Playwright for critical end-to-end flows.

Keep the first milestone frontend-only. Select and pin current stable package versions at implementation time; do not bake speculative version numbers into this handoff.

## Application structure

Suggested initial layout:

```text
open-movie-maker-studio/
  public/
  src/
    app/
      App.tsx
      routes.tsx
    components/
      AppShell/
      Sidebar/
      TopBar/
      Panel/
      EmptyState/
      StatusBadge/
    features/
      dashboard/
      projects/
      scenes/
      assets/
      timeline/
      render/
      settings/
    domain/
      project.ts
      scene.ts
      shot.ts
      asset.ts
      render-job.ts
      render-settings.ts
    services/
      storage/
      engine/
    styles/
      tokens.css
      globals.css
    test/
  docs/
  index.html
  package.json
  tsconfig.json
  vite.config.ts
  README.md
  LICENSE
```

Adjust the structure if implementation reveals a simpler, clearer design. Keep domain types separate from view components.

## Data ownership and persistence

Milestone 1:
- Use browser-local persistence (IndexedDB preferred; localStorage acceptable only for small settings) for UI-created project metadata.
- Store media as references/metadata only; do not copy large media into browser storage.
- Clearly label sample/demo data.
- Include export/import of project metadata only if it can be done safely and validated.

Later:
- The local companion becomes authoritative for local project directories and actual media files.
- Define explicit reconciliation behavior when browser metadata and local project files differ.
- Never silently overwrite project files.

## Navigation model

Primary destinations:
1. Dashboard
2. Projects
3. Scenes & Shots
4. Asset Library
5. Timeline
6. Render Studio
7. Quality Control
8. Settings

A selected project should remain visible in the application context while navigating between its sections.

## Visual direction

- Dark, focused production interface with restrained contrast and a single high-visibility accent.
- Compact but readable typography; strong hierarchy; avoid excessive cards and decorative gradients.
- Persistent left navigation on desktop; collapsible navigation on narrow screens.
- Clear empty, loading, disconnected, error, and completed states.
- Do not use THE FROG CREW characters, artwork, production files, or private assets in public demo content. Use neutral placeholder assets or original generic sample material.

## Accessibility

- Keyboard-operable navigation and controls.
- Visible focus states.
- Semantic headings, buttons, labels, and landmarks.
- Text labels in addition to color for status.
- Sufficient contrast and reduced-motion support.
- Slider must have an associated label, current numeric value, and keyboard support.

## Non-goals for milestone 1

- Cloud rendering or hosted media storage.
- Multi-user collaboration and accounts.
- AI-generated content workflows.
- Full nonlinear video editor or frame-by-frame drawing suite.
- Production-ready FFmpeg integration.
- Claims of native 200 FPS visual quality or guaranteed render speed.