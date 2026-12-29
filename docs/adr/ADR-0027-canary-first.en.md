---
id: ADR-0027
title: Platform changes go through the canary hierarchy before they reach production
status: approved
updated: 2026-12-29
source_hash: "fa67e755866e"
---

# ADR-0027: Platform changes go through the canary hierarchy before they reach production

## Context

We want to check platform changes in a live environment before they go into production. There was a canary hierarchy (`alz-canary`, management groups
with the same structure as production), but only policies went through it first, and the order was as follows.

- The hierarchy itself, both production and canary, was created at the same time by one stack (`management-groups`).
  A change to the hierarchy went into production before it was checked in the canary.
- The canary policies (`policy-canary`) were applied after the production log platform and network.
  Even if a policy change had a problem, the production stacks had already run before it.

## Decision

Split the platform pipeline into two stages. The production stacks start only after all canary stacks have passed.
The always-on part (`bootstrap`) is applied before them. User requests do not go through this pipeline
([ADR-0028](ADR-0028-pipelines-by-who-changes.en.md)).

| Stage | Stacks (in order from the top) |
|:--|:--|
| Canary | `management-groups-canary` → `policy-canary` |
| Production | `management-groups` → `log-archive` → `management` → `connectivity` → `policy` → `entra` → `landing-zones` → `purchases` |

- For each stack, run plan, plan checks, apply, and live specs. If any of them fails, the stacks after it do not run.
  A change that fails in the canary does not reach production.
- Split the hierarchy stack into production and canary. The content is in `modules/management-groups`, and the stacks only pass
  the target hierarchy. This is the same shape as policy (`modules/policy`, with `policy-canary` and `policy`).
- The pipeline creates the canary hierarchy together with the platform, and removes it when the platform is destroyed. Destroying runs in reverse order: production is destroyed first, then the canary.
- No subscriptions are placed in the canary hierarchy.
- Merges and the daily runs go through the same order. In the daily run, drift in the canary hierarchy is also fixed.

### What is created inside subscriptions

What can be checked first in the canary hierarchy is what targets management groups (the hierarchy, policy definitions and assignments,
and role assignments for policy identities). The log platform, network, and vending create resources inside subscriptions.
No canary copies of these are made.

| Reason | Content |
|:--|:--|
| Subscriptions | To place copies, the canary hierarchy would need as many subscriptions as the platform has. If they were placed in the same subscriptions as production, the policies inherited from the management groups would be the production ones, and it would not be a test |
| Cost | Copies always run. In `production`, the cost of the Firewall and gateways would double (NFR-CST-01) |
| Simplicity | Every stack would need a branch for "which environment" and separate naming (NFR-MNT-04) |

What the missing copies would have covered is protected by the following.

| Protection | Content |
|:--|:--|
| Plan and checks on the PR | Differences are seen in review. Resources of types that are not allowed, and deleting or recreating protected resources, are stopped |
| Live specs for each stack | They run right after apply. If they fail, the stacks after it do not run |
| Order | Also in production, policy and vending come last. The platform tests pass before changes reach users' subscriptions |
| Whole-platform check | To try the whole platform in another environment, create another repository from the template and deploy to another tenant or subscription ([ADR-0025](ADR-0025-one-repository-per-platform.en.md)) |

## Reasons

- Changes that target management groups have the widest effect. One policy assignment can stop the deployments
  of every user. Checking these first is what works best.
- The canary hierarchy costs nothing (management groups and policies are free). It also needs no subscriptions.
- The canary policies do not depend on production resources (they do not assign roles whose scope is a specific resource;
  [ADR-0024](ADR-0024-policy-after-platform-resources.en.md)). They can be placed before the production stacks.

## Consequences

- The canary hierarchy has no subscriptions, so the effect of policies on real resources (deny, remediation) cannot be checked.
  What can be checked is that Azure accepts the definitions and assignments, and that the assignments are as designed.
- For changes to the log platform, network, and vending, production is the first place they are applied. The protections in the table above make up for this.
- There is one more stack, and the whole run takes a few minutes longer.
- When there are subscriptions to spare, this can be extended by placing canary subscriptions under the canary hierarchy
  and running the same stacks there first. This is not built now.
