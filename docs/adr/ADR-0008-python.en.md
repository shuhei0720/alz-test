---
id: ADR-0008
title: Write code other than Terraform in Python
status: approved
updated: 2026-12-17
source_hash: "4a67834417aa"
---

# ADR-0008: Write code other than Terraform in Python

## Context

Besides Terraform, we need configuration validation, plan checks, live specs, the logic that converts requests into configuration files, and the portal.
If we split these across languages, how the configuration is read and how toggles are resolved must be implemented once per language.

## Decision

Everything other than Terraform is written in Python. Shared logic is put in `src/alzkit` and used from the tests, CI, and the portal.

- Packages and virtual environments are managed with `uv`. Dependency versions are pinned in `uv.lock`.
- Formatting and lint use `ruff`; tests use `pytest`.
- The portal is built with FastAPI and server-side templates. It has no JavaScript build.
- Plan checks are also written in pytest. A policy-specific language (such as OPA) is not used.

## Reasons

- Reading and validating the configuration happens in one place. Form validation in the portal and validation in CI are the same code.
- Maintainers need to read only two languages: Terraform and Python.

## Consequences

- Only toggle resolution also needs an implementation on the Terraform side ([ADR-0004](ADR-0004-yaml-and-profiles.en.md)).
- The portal screens are kept within what can be built on the server side.
