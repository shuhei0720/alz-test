---
id: ADR-0014
title: Keep the always-on part outside the platform, so that the platform can be created and destroyed
status: approved
updated: 2026-12-29
source_hash: "d62e20faeaf9"
---

# ADR-0014: Keep the always-on part outside the platform, so that the platform can be created and destroyed

## Context

This environment is used for learning and verification, so the platform is created and destroyed many times.
If the portal, the state and the identities for CI are inside the platform, the following problems occur.

- Destroying the platform also deletes the portal and the records of requests.
- The means of rebuilding the platform (the identities of the pipeline and the state) are deleted too.
- The portal depends on the policies and the network of the platform, and does not work while there is no platform.

## Decision

- The following three are the "always-on part", placed in the subscription `control_plane.subscription_id`.
  This subscription is not placed in the management group hierarchy of the platform.
  - The storage for state
  - The identities and federation for CI (the `bootstrap` stack)
  - The portal and the questions agent (the `portal` stack)
- The other stacks are the "platform", deployed and destroyed together by a dedicated workflow.
- The administrator pages of the portal start this workflow and show the progress of each stack.
  The portal has no permission to change the platform or the landing zones (as in [ADR-0009](ADR-0009-portal-requests-become-pull-requests.en.md)).
  If approvers are set on the GitHub environment, apply and destroy stop for approval.
- Destroy deletes the stacks in reverse order of their dependencies. The log export destination and the teams normally stay, and are deleted only when that is chosen.
  The stack of reservation purchases is not deleted ([ADR-0042](ADR-0042-log-archive.en.md), [ADR-0038](ADR-0038-teams-in-entra.en.md),
  [ADR-0037](ADR-0037-reservation-purchases.en.md)). Neither vended subscriptions nor platform subscriptions are deleted.
  Only what the platform created (connections, roles, budgets and so on) is removed, and the subscriptions are moved back directly under the top-level management group (they do not leave the hierarchy).
  Workloads that users created in other resource groups are not touched. The network resource groups of the vendings, and the AI services, data services and
  Databricks created by requests, are deleted together with what was placed in them.
- For what gets stuck on rebuilding (soft delete, reserved names), the handling is decided per stack,
  and confirmed by repeating destroy and redeploy in the live environment.

## Reasons

- Even if the platform is destroyed, the portal, the records of requests, the documents and the means of rebuilding the platform remain.
- The portal does not depend on the platform, so building can start from the portal, in a state where there is no platform.
- Keeping destroy separate from the path of normal changes means a mistake in the settings never deletes everything.

## Consequences

- The policies of the platform do not apply to the subscription of the always-on part.
  Rules such as tags, regions and public access are met by the stacks of the always-on part themselves, and confirmed by live specs.
- The portal is not connected to the network of the platform (the hub). It stays exposed to the internet,
  and is protected by Entra ID authentication and managed identities.
- If approvers are set on the GitHub environment, deploy and destroy take two steps (start in the portal, approve in GitHub).
  Without approvers, they complete with the portal operation alone, but there is no gate to stop them. Which to choose is decided in operation.
- The top-level management groups (`alz`, `alz-canary`) are included in the always-on part, as the place for the platform.
  This narrows the permissions of the pipeline to these two, instead of the tenant root. Their content (child management groups and policies) is the platform.
- Destroying the platform also deletes the state of vending. Vended subscriptions remain, so
  the same subscriptions are imported again on redeploy.
