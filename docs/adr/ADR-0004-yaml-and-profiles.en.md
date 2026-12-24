---
id: ADR-0004
title: Input is written in YAML, and costly parts are switched with profiles
status: approved
updated: 2026-12-19
source_hash: "d455deb8c399"
---

# ADR-0004: Input is written in YAML, and costly parts are switched with profiles

## Context

- In an environment used for verification, we do not want costly parts such as Azure Firewall and gateways to exist all the time. At the same time, we want the configuration to be the same as production.
- The input is read not only by Terraform, but also by the validation tool, the tests and the forms of the portal.

## Decision

- The input is only the YAML in `config/`, and it is validated with JSON Schema.
- Costly parts and optional features become "toggles". A set of values is called a profile, and we provide `free` and `production`.
- Values are decided by the profile. There are no per-region overrides.
  To change toggles one by one, write only the toggles to change in the platform settings ([ADR-0035](ADR-0035-toggles-can-be-changed-one-by-one.en.md);
  at first, we had also decided not to have per-toggle overrides).
- Toggles are defined only in `schemas/toggles.schema.json`.

## Reasons

- YAML and JSON Schema can be read from Terraform, Python and the browser alike. The same schema can be used for validation in CI and for the forms of the portal.
- A disabled part is simply not created; the rest of the design does not change. A configuration verified on `free` becomes, as it is, part of `production`.
- There is only one layer of overrides (`toggles` in the platform settings), so the current values can be known by reading the profile and that one place.

## Consequences

- The code that reads the settings and the naming rules exist in both Terraform and Python. Tests confirm that they give the same results (NFR-TST-04).
- Parts cannot be varied per region. To use `production` while a firewall cannot be created in Japan East,
  a per-region setting would need to be added (`free` is not affected).
- In a configuration without a part, some things cannot be verified. For example, on `free`, traffic through the firewall cannot be verified.
- Type checking of Terraform variables does not apply. Mistakes in the input are found by the schema and `alzkit validate`.
