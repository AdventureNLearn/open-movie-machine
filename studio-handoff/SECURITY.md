# Security and Privacy Requirements

## Local-first defaults

- No account, analytics, telemetry, or cloud upload is required for the first milestone.
- Project metadata stays in the user's browser storage unless the user explicitly exports it.
- Media stays on the user's machine; browser preview is user-initiated and local.
- Do not include private production assets, character designs, scripts, voices, or episode materials in public examples.

## Secrets and repository hygiene

- Never commit API keys, passwords, access tokens, private URLs, personal data, or local absolute paths.
- Include and maintain an appropriate `.gitignore`.
- Do not request secrets for frontend-only milestones.
- Do not place credentials in browser source or Vite environment variables prefixed for public exposure.

## Browser safety

- Validate imported project metadata and file references.
- Treat project names, descriptions, filenames, and metadata as untrusted text.
- Avoid unsafe HTML rendering.
- Do not allow project data to create executable scripts or arbitrary URLs.
- Restrict external links to known documentation/repository destinations or require clear user confirmation.

## Local companion safety

The companion is a privileged local process and requires a separate security review before release. Apply ENGINE-INTEGRATION.md requirements, including loopback-only binding, strict origin/session validation, allowlisted operations, path containment, argument-array process invocation, and minimal process environment.

## Public contribution workflow

- Keep changes on feature branches.
- Provide tests and a concise implementation report.
- Do not merge, release, or alter canonical engine behavior without Owner approval.
- Report security issues privately through the channel documented in the repository's SECURITY.md; do not publish exploit details in public issues.