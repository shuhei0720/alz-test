---
id: ADR-0032
title: Do not use a container registry to release the portal
status: approved
updated: 2026-12-18
source_hash: "8dd38bdcbdd2"
---

# ADR-0032: Do not use a container registry to release the portal

## Context

Container Apps pulls container images from a registry. None of the candidate registries meets the conditions.

| Registry | What does not fit |
|:--|:--|
| Azure Container Registry | Even the cheapest SKU has a fixed cost of about USD 5 per month (NFR-CST-05) |
| GitHub registry (private) | Pulling needs a long-lived token (a secret) (NFR-SEC-01) |
| GitHub registry (public) | With a personal account, packages are created private at first. Switching to public is done by a person on the GitHub screens. There is no API. Some organizations forbid making packages public at all |

## Decision

- We do not build container images. We use the official Python image that Microsoft distributes (Microsoft Artifact Registry)
  as it is.
- The app, together with its dependencies, the built screens, and the documents, is packed into one file (the release package),
  and the pipeline puts it in the portal's storage.
- At startup, the container reads the release package with its managed identity, extracts it, and starts the app.
- Which release package to use is passed in an environment variable of the Container App. Changing the release package creates a new revision.

## Reasons

- No fixed cost, no secret, and no manual operation are added.
- The release package is in storage protected by Azure roles. The same steps work even if the repository is private, or the organization forbids making packages public.
- No image build is needed. We have no Dockerfile and no sign-in to a registry.
- The official image has no limit on the number of pulls.

## Consequences

- This is not a common approach. We own the startup steps (a dozen or so lines).
- Every startup reads and extracts the release package (a few seconds). A start from zero is slower by that much.
- Startup depends on the portal's storage. It is placed in the same region.
- For the official image, only the Python series (`3.12`) is specified; the patch version is not pinned. A patch version comes in when a new revision
  starts. Instead of the work of pinning and bumping versions, the same commit can run on different
  OS and Python patch versions depending on when it started. The app and its dependencies are pinned inside the release package.
- The release package is built with the same Python series as the official image. If they do not match, the app does not start, so a unit test checks that the two settings match,
  and the screen tests after deployment check that it actually starts.
- Putting the release package in storage, unlike pushing a container image, is outside the Container Apps mechanism.
  If apply runs before the package is put there, startup fails, so the pipeline puts the package first and then applies.
