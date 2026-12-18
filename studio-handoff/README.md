# Open Movie Maker Studio — Build Handoff

**Status:** Owner-approved implementation handoff  
**Target application:** A new, standalone repository named `open-movie-maker-studio` (recommended; confirm availability before creating).  
**Engine/template dependency:** [AdventureNLearn/open-movie-machine](https://github.com/AdventureNLearn/open-movie-machine)  
**Handoff branch:** `studio-app-prototype` in the Open Movie Machine repository.

## Purpose

Build a browser-based, open-source graphical studio for creating and managing animated productions. The studio is a user interface and workflow orchestrator; Open Movie Machine remains the reusable production template and local rendering engine.

This package defines the first implementation milestone. It is deliberately not authorization to alter the existing production engine or to claim that rendering is integrated before a real local adapter is implemented and verified.

## Read in this order

1. [Product and architecture](ARCHITECTURE.md)
2. [Interface and interaction specification](UI-SPEC.md)
3. [Implementation plan and acceptance criteria](IMPLEMENTATION.md)
4. [Engine integration contract](ENGINE-INTEGRATION.md)
5. [Security and privacy requirements](SECURITY.md)

## First milestone

Deliver a responsive dashboard shell with project navigation, scene/shot organization, asset-library views, a preview placeholder, timeline layout, and a functional 24–200 FPS control prototype with frame-count estimates. The FPS control is initially a UI-only planning control; it must not report that a render has started or completed.

## Repository strategy

Create a separate public repository for the application. Keep this handoff package in the existing Open Movie Machine exploration branch as a staging reference. Do not place the Studio application source inside the engine/template repository.

## Governance

The Owner retains project direction, scope decisions, repository creation/permissions, canonicalization, and merge approval. The build environment is an implementation contributor. Work should be branch-based, reviewable, and draft-first. Do not merge or publish releases without Owner approval.

## License recommendation

Before the new repository is created, confirm the intended split and copy the applicable license files/attribution notices deliberately. Do not assume the engine's documentation and code license split automatically governs the new application.