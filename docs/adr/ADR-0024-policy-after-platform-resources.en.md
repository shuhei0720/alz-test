---
id: ADR-0024
title: Deploy policies after the platform resources, and destroy them first
status: approved
updated: 2026-12-20
source_hash: "223d03ca007f"
---

# ADR-0024: Deploy policies after the platform resources, and destroy them first

## Context

In phase 2, the stack order was "management groups → policies", assuming that platform resources such as the log destination
would be created after the policies. Of the roles given to the remediation identities, those whose target is a specific resource
(the log destination, Private DNS zones) were to be assigned in a separate stack after the target existed
([ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).

When we added the `management` stack in phase 3, we found that with this order the platform could not be destroyed.

- ALZ assigns a policy that denies deletion of the identity for the Azure Monitor Agent (`DenyAction-DeleteUAMIAMA`)
  to the `platform` management group. Its target is the name of the identity that the `management` stack creates.
- Destroy runs in the reverse order of deploy. If the policies are deployed first, `management` is destroyed first.
  The policy is still in effect, so deletion of the identity is denied.

The relationships between policies and platform resources are as follows. Each of them only has meaning while the resource exists.

| What the policy does | Direction |
|:--|:--|
| Holds the IDs of the log destination and data collection rules in the assignment parameters | Policy → resource |
| Assigns roles targeting the log destination and Private DNS zones to the remediation identities | Policy → resource |
| Denies deletion of platform resources | Policy → resource |

## Decision

- The order of the production stacks is "management groups → platform resources → policies → vending".
  The stacks that create resources referenced by the policies (`management`, the connectivity stacks) are placed above the policies.
- Destroy runs in reverse order, so the policies are removed first. The policies that deny deletion are gone before the platform resources are deleted.
- Role assignments whose target is a specific resource are made by the `policy` stack. No separate stack is created.
  Only roles whose target is created by a stack above the policies are assigned (the list in `modules/policy/settings.tf`).
- In the canary hierarchy (`policy-canary`), roles whose target is a specific resource are not assigned.
  The canary hierarchy has no subscriptions, so remediation does not run. It does not depend on production resources, so
  it is deployed before the production stacks ([ADR-0027](ADR-0027-canary-first.en.md)).

## Reasons

- The official ALZ Terraform modules depend in the same direction too (management resources first, policies after).
- There is one fewer stack and state. A role assignment and the policy assignment that uses it appear in the same plan.
- To destroy, we do not need a step that removes policy assignments by hand first, or an exception to the order.

## Consequences

- In the first deploy, platform resources are created before the policies take effect. Even if they violate a policy
  with the deny effect, they are not stopped at creation time. This is covered by the following.
  - After creation, they are evaluated by the policies. Noncompliance is recorded, and the next apply that changes the resource is denied.
  - Live specs check that platform resources have no noncompliance with policies that have the deny effect.
- When `policy` is deployed and `management` is not, the apply of `policy` fails
  (the role target does not exist). A full deploy proceeds from the top in order, so this state does not normally happen.
- After a policy assignment is removed, it can take some time until the deny actually stops taking effect.
  In destroy, `connectivity` and then `management` are destroyed after the destroy of `policy` finishes, so several minutes or more pass.
