# Tier 4 — Episodic (Sol Dust Log)

Generic public-domain concept: a three-episode documentary about a Mars rover named Dust-3. Recurring canon (rover, habitat, drill) is versioned once and reused. Episode project manifests treat `examples/04-episodic/` as the working root so the shared registry path is `canon/CANON-REGISTRY.json` (no parent-directory traversal).

## Maturity

| Item | Label | Notes |
|---|---|---|
| Versioned shared canon registry | **Verified** (schema + validator) | `canon/CANON-REGISTRY.json` |
| Per-episode shot lists and checkpoints | **Verified** | Same engine as a single episode |
| Cross-episode costume / damage continuity graph | **Experimental** | Tracked in notes; not a compiled graph |
| Series-level Studio UI for the registry | **Planned** | Studio consumes engine files; this repo does not implement the GUI |
