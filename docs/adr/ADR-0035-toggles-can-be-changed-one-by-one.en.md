---
id: ADR-0035
title: Let toggles be changed one by one in the portal
status: approved
updated: 2026-12-19
source_hash: "41dde3c239ac"
---

# ADR-0035: Let toggles be changed one by one in the portal

## Context

- Until now, the values of the toggles were decided only by the profile (`free` / `production`), with no override
  per toggle ([ADR-0004](ADR-0004-yaml-and-profiles.en.md)). The profile was chosen in `config/platform.yaml`.
- `production` puts every part on a higher SKU (about USD 7,800 / month). To lower the cost, it was not possible to
  "reduce only the Defender plans" or "stop only VM backups"; the only way was to add a profile file.
- The only files the portal can change by pull request are `config/landing-zones/` and `config/settings.yaml`
  ([DES-007](../design/DES-007-portal.en.md) 10.6). `platform.yaml` and `config/profiles/` cannot be changed from
  the portal.
- The parts that only `production` has (Azure Firewall, Bastion, gateways and so on) are not yet built in Terraform.
  If they could be chosen, only the value would change and nothing would be created.

## Decision

- Move the profile choice (`profile`) from `config/platform.yaml` to `config/settings.yaml`.
- Add `toggles` to `config/settings.yaml`. Of the profile's values, only the toggles written here change.
  The validation rules (for example, log replication and VM Insights cannot be chosen together) are applied to the
  values after the change.
- Add a "platform configuration" request to the portal (platform administrators only). It shows every toggle filled
  in with its current value,
  and writes only the toggles that differ from the chosen profile's values. When approved, it becomes a pull request,
  like other requests.
- For parts not yet built, write `x-planned` (the values that can be chosen until the part is built) in the toggle's
  definition.
  `alzkit validate` fails on any other value. The portal does not let that toggle be chosen, and keeps it at a
  choosable value when the profile is chosen again. When the part is built, remove `x-planned`.
  (No parts remained to be built, so this mechanism was removed in
  [ADR-0043](ADR-0043-no-network-security-perimeter.en.md).)

## Reasons

- The configuration can be chosen without changing the kinds of request or the range of files the portal can change.
  The CI file rules (the files a portal pull request may change) do not need to change either.
- There is only one place for overrides, so the current values can be found by reading the profile file and
  `toggles` in `settings.yaml`.
  The portal's "What changes" shows which value each toggle will have, not the difference in how it is written.

## Consequences

- There is one more layer of overrides. Terraform and Python layer them the same way, and tests confirm they give
  the same result (NFR-TST-04).
- It is no longer chosen at seeding, so the profile can be changed without seeding again.
  This is a change with a large effect on cost, so it is held at the approval of the request.
