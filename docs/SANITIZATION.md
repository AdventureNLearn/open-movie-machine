# Public sanitization rules

This is a public repository. Treat every commit as world-readable.

Do not add:

- Private production titles, character names, or artwork from unreleased shows
- Personal data (emails, phone numbers, addresses, real names, information about minors)
- Host paths (`/Users/…`, `/home/…`, `C:\…`) or internal hostnames
- Secrets, tokens, key files, `.env` contents
- Account identifiers, session ceilings, remaining quotas, or spend figures
- Internal bot, agent, or governance names
- Cloud-drive folder URLs that point at private production

Do use:

- Generic callsigns and synthetic examples (see `examples/`)
- Relative paths inside a project folder
- SHA-256 checksums of *your* local files (the hashes are fine; the media stays out of git)
- License and attribution lines for audio and fonts you have the right to use

`.gitignore` already drops media, mix/plate output, and credential filenames. If private material is committed by mistake, follow [SECURITY.md](../SECURITY.md) instead of discussing the contents in a public Issue.
