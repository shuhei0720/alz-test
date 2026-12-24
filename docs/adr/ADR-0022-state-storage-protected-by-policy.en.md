---
id: ADR-0022
title: The state storage is protected from deletion by a policy, not a delete lock
status: approved
updated: 2026-12-18
source_hash: "f62997736707"
---

# ADR-0022: The state storage is protected from deletion by a policy, not a delete lock

## Context

If the storage account that holds the Terraform state is deleted, the platform can no longer be managed with Terraform
([requirement NFR-OPS-05](../requirements/REQ-001-requirements.en.md)). Seeding placed a
delete lock (CanNotDelete) on this account.

In phase 2, the responsibilities of the governance identity were changed ([ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).
The `bootstrap` stack tried to delete the role assignment on the `tfstate-management-groups` container
that governance had held, and apply on `main` failed (2026-12-18).

```text
409 Conflict  ScopeLocked
... cannot perform delete operation because following scope(s) are locked:
'.../storageAccounts/<state storage>'. Please remove the lock and try again.
```

A delete lock stops not only the deletion of the resource it is placed on, but also the deletion of everything under it.
Under the state storage, there are things that the pipeline adds and removes.

| What is under the storage account | When deletion is needed |
|:--|:--|
| A container per stack | A stack is retired |
| Role assignments on containers | The identity responsible for a stack changes, or a stack is retired |

As long as there is a lock, such changes cannot be completed by the pipeline alone. A person has to remove the lock,
run apply again, and put the lock back.

## Decision

- Stop using the delete lock, and protect the account with a **policy (effect DenyAction)**.
  - Definition: deny delete operations on the storage account with the specified name. The mode is Indexed,
    and `cascadeBehaviors.resourceGroup` is `deny`. Placed in the subscription of the always-on part.
  - Assignment: the resource group of the always-on part. The target is the name of the state storage.
- Seeding creates the definition and the assignment. The delete lock placed by earlier seeding is removed by seeding after it creates the assignment.
- The live specs check the content of the assignment and the definition, that there are no exemptions, and that no lock applies to the state storage.

## Reasons

A definition of the same form was assigned to a storage account for verification and checked in the live environment (2026-12-18).

| Operation | Result |
|:--|:--|
| Deleting the storage account with the specified name | Denied (`RequestDisallowedByPolicy`). Took effect within 1 minute of the assignment |
| Deleting the resource group that contains the account | Accepted, then failed. The resources inside remain |
| Deleting a storage account in the same resource group whose name is not specified | Succeeded |
| Deleting a container under the account | Succeeded |
| Creating and deleting a role assignment on a container | Succeeded |

- What we want to stop is only "losing the state together with its location". A policy can stop just that.
- A container or blob deleted by mistake can be restored within 30 days (soft delete, versioning).
  What cannot be restored is the deletion of the account itself.
- Only people who can change policies can remove the protection. The CI identities do not have that permission in the always-on part.
  With the delete lock too, only an Owner or a User Access Administrator could remove it, so the strength does not change.
- The built-in definition with mode All ("Do not allow deletion of resource types") is not used.
  By Azure's design, a definition with mode All does not deny operations that delete the whole resource group.

## Consequences

- Operations that delete a whole subscription are not stopped by the policy (by Azure's design).
  A delete lock could stop them. Only an Owner can cancel the subscription of the always-on part,
  and there is a grace period between cancellation and complete deletion, so we accept this.
- When the always-on part is retired, delete the policy assignment before deleting the resource group
  ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
- A policy assignment can take a little time to start taking effect. Right after seeding removes the delete lock,
  there can be a time when the protection is not in effect. Seeding is a one-time operation run by a person, so we accept this.
