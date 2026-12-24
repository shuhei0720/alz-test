---
id: ADR-0021
title: Build the management group hierarchy with the bootstrap identity, and let governance handle only policies
status: approved
updated: 2026-12-23
source_hash: "912ed7a85c5c"
---

# ADR-0021: Build the management group hierarchy with the bootstrap identity, and let governance handle only policies

## Context

In [ADR-0003](ADR-0003-stacks-and-identities.en.md), the governance identity was to handle creating management groups,
placing the platform subscriptions, and applying policies, all together.
Its permission to assign roles is narrowed with conditions (the assignee can only be the managed identities of policies, and the role can only be one on a list).

Before the implementation, we checked in the live environment, using the governance identity, whether it really works with these permissions and whether the conditions really take effect
(2026-12-17). We found the following two things.

| What was checked | Result |
|:--|:--|
| Whether a conditioned "Role Based Access Control Administrator" can move subscriptions between management groups | It cannot. Azure denies it with `Permission to write and delete on resources of type 'Microsoft.Authorization/roleAssignments' is required on the subscription or its ancestors`. An unconditioned permission is needed |
| What permissions the identity that created a management group has on it | It becomes Owner (Azure behavior; it takes a little while to take effect). As Owner, governance could create assignments of roles not on the list, and assignments to itself |

In other words, if governance creates the management groups, the conditions mean nothing inside the management groups it created.
If the permission to move subscriptions is added, the conditions themselves disappear.

The conditions themselves worked as designed. The results of checks made while the Owner permission had not yet taken effect are as follows.

| Operation | Result |
|:--|:--|
| Assign a role on the list to a managed identity of a policy | Succeeded |
| Assign a role not on the list | Denied |
| Assign a role on the list to a CI identity (including itself) | Denied |
| Assign without stating the type of assignee (`principalType`) | Denied |
| Delete an assignment it created | Succeeded |
| Create a custom role definition | Denied |

## Decision

- The management group hierarchy and the placement of the platform subscriptions stay in the `management-groups` stack,
  and are applied with the **bootstrap identity**.
- Seeding gives bootstrap the following permissions.
  - Management Group Contributor on `alz` and `alz-canary`
  - User Access Administrator on `alz` (unconditioned). It is needed to move subscriptions
- Governance handles **only policies**. Its permissions are Resource Policy Contributor on `alz` and `alz-canary`, and
  a conditioned Role Based Access Control Administrator. It is not given Management Group Contributor.
  Assignments per subscription are also dropped (they are inherited from the hierarchy).
- The platform subscriptions are placed directly under `alz` even while the platform is not deployed. Seeding moves them.
  When the platform is destroyed, subscriptions whose placement is removed go back to the default placement (`alz`) (verified in the live environment).
- For each stack, the resource types it may handle are written in `resource_types` in `config/stacks.yaml`.
  If a plan contains any other type, the plan check fails.

## Reasons

- Bootstrap is already the identity that creates the CI identities and assigns roles, and it is handled most carefully as a path for privilege escalation.
  We avoid adding more identities with strong permissions.
- The conditions of governance actually take effect. Policy definitions and assignments change often, and they also change with ALZ library updates.
  The permissions of an identity that runs often can be kept narrow.
- The `management-groups` stack is a small stack with only management groups and placements, and it rarely changes.
  Because of the `resource_types` check, unrelated resources cannot be slipped into a stack applied with a strong identity.

## Consequences

- Bootstrap is equivalent to Owner under `alz`. It also becomes Owner of the management groups it created (including the canary hierarchy).
  This is stated as an exception to "narrowed with conditions" in [requirement FR-IAM-04](../requirements/REQ-001-requirements.en.md).
- The assignments that make it Owner are created automatically by Azure, so they are outside Terraform's management. They go away together when the management groups are deleted.
  The live specs check that no CI identity other than bootstrap has a role equivalent to Owner outside the decided
  subscriptions ([ADR-0016](ADR-0016-defender-for-cloud.en.md)), and that what bootstrap has stays within the decided scope.
- Changes to `stacks/bootstrap` and `stacks/management-groups` are reviewed more carefully than other changes.
- Of the policy role assignments, those whose target is a specific resource (the log destination, Private DNS zones)
  are assigned by the `policy` stack. The stacks that create the targets are deployed before the policies
  ([ADR-0024](ADR-0024-policy-after-platform-resources.en.md)).
