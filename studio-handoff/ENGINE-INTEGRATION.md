# Local Engine Integration Contract

**Status:** Design contract only. No local companion/API currently exists by virtue of this document.

## Purpose

Define the boundary between the browser-based Studio and a future local rendering companion that operates Open Movie Machine on the user's computer.

## Connection lifecycle

1. Studio starts in a clearly visible “Not connected” state.
2. User initiates connection to the local companion.
3. Companion exposes a versioned health endpoint on loopback only.
4. Studio validates protocol compatibility and displays companion version/capabilities.
5. User explicitly selects or authorizes a project directory through the companion.
6. Studio can then request only advertised, allowlisted operations.

Do not scan the filesystem or attempt silent connection/permission escalation.

## Proposed protocol (subject to implementation review)

Base URL: loopback interface only (for example, localhost). Use a versioned prefix such as `/api/v1`.

### Health

`GET /api/v1/health`

Example response:

```json
{
  "status": "ok",
  "protocol_version": "1",
  "companion_version": "0.1.0",
  "engine": {
    "available": true,
    "version": "unknown"
  },
  "capabilities": ["project.inspect", "render.submit", "render.status", "render.cancel"]
}
```

Values above are illustrative schema examples, not an existing implementation.

### Submit render

`POST /api/v1/renders`

Request fields should be limited to:
- project identifier known to companion
- shot/sequence identifiers
- integer FPS (24–200 for the experimental profile)
- allowlisted resolution preset or explicit validated dimensions
- output profile identifier

Do not accept arbitrary executable names, shell strings, arbitrary environment variables, or arbitrary input/output paths from the browser.

Response:
- opaque job ID
- accepted configuration summary
- initial state

### Job status

`GET /api/v1/renders/{job_id}`

Return real state, progress if measurable, timestamps, safe error summary, and output metadata only when available.

### Cancel

`POST /api/v1/renders/{job_id}/cancel`

Only cancel a job owned by the active local companion session.

## Security requirements

- Bind to loopback only; never expose the companion on all network interfaces by default.
- Enforce strict allowed-origin checks for the Studio origin and protect against DNS rebinding/CSRF.
- Use an explicit pairing/session token or equivalent local authorization; do not rely on CORS alone.
- Validate every request against strict schemas and bounds.
- Resolve paths under an explicitly authorized project root; reject traversal and symlink escapes.
- Invoke known scripts using argument arrays, never shell string concatenation or `shell=True`.
- Use a minimal child-process environment.
- Do not make outbound network calls as part of local rendering.
- Keep logs local; redact secrets and sensitive paths from browser-visible diagnostics where appropriate.
- Provide clear user controls to disconnect/revoke the Studio session.

## Engine adapter mapping

Initial intended operations:
- Inspect project inputs and validate manifests.
- Run a dry-run/validation of a build request.
- Submit approved render/assembly operation.
- Query job status and safe logs.
- Cancel a running job where process semantics permit.

Map these operations to existing Open Movie Machine scripts only after reading and testing their actual CLI contracts. Do not assume CLI flags or capabilities from this handoff. Keep adapter code isolated so engine changes do not leak into UI components.

## Frame-rate semantics

- Distinguish render sampling FPS from final assembly/export FPS.
- The current cel-rig renderer supports configurable FPS; confirm current behavior and tests in the engine before relying on it.
- Higher FPS requests more frame samples and does not guarantee faster or perceptually superior animation.
- Audio timing remains time-based and authoritative.
- Do not silently duplicate or interpolate lower-rate source footage and label it native high-FPS animation.
- A 10-second sequence at 200 FPS has 2,000 frames; this is a frame-count estimate, not a render-time estimate.

## Compatibility and failure behavior

- Version the protocol and reject unsupported major versions.
- Handle companion absent, incompatible, busy, disconnected, request rejected, render failed, and output missing states.
- Retry only idempotent status reads automatically. Do not automatically resubmit render jobs after ambiguous network failures.
- The Studio must never report success without a confirmed companion result and output validation.