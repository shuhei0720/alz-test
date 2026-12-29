---
id: ADR-0003
title: Separate stacks, state and identities by trust boundary
status: approved
updated: 2026-12-29
source_hash: "666142b8bce8"
---

# ADR-0003: Separate stacks, state and identities by trust boundary

## Context

If the whole platform is handled with one state and one identity, the following problems occur.

- Even a one-line change to a firewall rule runs a plan of every resource. If it fails, everything stops.
- The CI identity keeps permissions equivalent to an owner of the whole tenant. If the same identity can be used from the pull request workflow, the permissions can be used before approval.

## Decision

- State is separated per stack. The list of stacks is in chapter 4 of the [architecture document](../design/DES-001-architecture.en.md).
- The identity for plan (read) and the identity for apply are separated. Pull requests use only the plan identity.
- Apply identities are separated per boundary: governance, management and security, connectivity, teams (Entra ID), vending,
  reservation purchases, and the portal.
  Within governance, the management group hierarchy is handled by the bootstrap identity, and policies by the governance identity
  (revised in [ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).
- Apply identities can be used only from apply jobs that run the content of `main`
  (revised in [ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md); approvers on the GitHub environments are optional).
- Stacks do not read each other's state. Values are built from the naming rules or read from the live environment.

## Reasons

- The effect of a change, and the damage when it fails, stay inside the stack.
- If one identity is taken over, it cannot reach outside its boundary.
- Reading the state of another stack requires the reading identity to have read access to the whole of that state. State contains values that can be sensitive.

## Consequences

- A change across stacks takes several applies. The order is decided by the workflow.
- Identities that can create role assignments (bootstrap, governance) are themselves a path for privilege escalation.
  The roles they can assign are narrowed with conditions, but the path cannot be removed. Bootstrap has unconditioned permissions
  on the top management group of the platform so that it can move subscriptions between management groups
  ([ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).
- management and connectivity are made Owner of the platform subscriptions they are responsible for (without conditions). This is needed to enable
  the protection of Defender for Cloud ([ADR-0016](ADR-0016-defender-for-cloud.en.md)). They cannot reach outside those subscriptions.
- Changing the naming rules affects every stack that depends on them.
