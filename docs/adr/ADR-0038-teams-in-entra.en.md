---
id: ADR-0038
title: Teams and app registrations are created from definitions with the msgraph provider, and team administrators change the members in the portal
status: approved
updated: 2026-12-22
source_hash: "930de6b05adb"
---

# ADR-0038: Teams and app registrations are created from definitions with the msgraph provider, and team administrators change the members in the portal

## Context

We want to grant permissions on vended subscriptions to teams, not to individual people. We want team administrators to add and remove
team members without approval by a platform administrator. We also want app registrations, which users' apps use to sign in with Entra ID,
to be created by request.

There are constraints.

- `azapi` cannot create Entra ID objects (groups, app registrations) ([ADR-0002](ADR-0002-azapi-only.en.md)).
- The verification tenant has no Entra ID P1/P2 license. Conditional Access, PIM, and restrictions on creating Microsoft 365 groups cannot be used.
- The identities that make changes trust only the apply job of `terraform.yaml` running the content of `main`
  ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).
- Values are passed between stacks by naming rules and reading the live environment; the state of other stacks is not read
  (chapter 4 of [DES-001](../design/DES-001-architecture.en.md)).

The following was confirmed in the live environment (2026-12-19; chapter 8 of the requirements document).

- A group created with the application permission `Group.Create` can have the identity that created it as an owner, and that identity can change its members.
  It cannot change other groups. For about 30 seconds right after creation, even the owner is rejected with 403.
- An owner of a group can be added in this way only at creation (`owners@odata.bind`). Trying to change it after creation gives 400.
- An app registration created with `Application.ReadWrite.OwnedBy` automatically has the identity that created it as an owner.
- A deleted app registration remains in "Deleted items" for 30 days, and during that time one with the same unique name (`uniqueName`) cannot be created.
  Groups can be created.
- Adding federated credentials to the same app registration at the same time is occasionally rejected with "a property with the same value exists".
  Retrying succeeds.

## Decision

- **Definition**: `config/teams/<name>.yaml`. One file is one team. It holds the display name, description, team administrators (UPN) and app registrations.
  Requests go through a pull request and approval (merge), like other definitions.
- **What is created**: the `entra` stack creates them with the Microsoft `msgraph` provider. The exception to ADR-0002 is
  limited to Entra ID objects.
  - Per team, a security group `<root_id>-team-<name>` (the display name and the unique name are the same).
  - Per app, an app registration (unique name `<root_id>-app-<team>-<app>`, own tenant only),
    a service principal, and federated credentials (GitHub Actions or a managed identity). Secrets and certificates are not created.
  - Group members are not handled. Team administrators change them in the portal (no request).
- **Owners of groups**: the identity of this stack (directory) and the identity of the portal. They are added at creation.
  The identity of the portal can change only the members of team groups.
- **Owners of app registrations**: only the identity of this stack. People in the team cannot add secrets.
- **Identity**: a dedicated identity (directory). Seeding creates it, and it trusts only the GitHub environment `directory` on `main`.
  Seeding grants the Graph permissions (`GRAPH_PERMISSIONS` in `src/alzkit/seed.py`).
  - directory: `Application.Read.All`, `Application.ReadWrite.OwnedBy`, `Group.Create`, `Group.ReadBasic.All`, `User.ReadBasic.All`.
    It can change only the groups and app registrations it owns. It reads the names and descriptions of groups across the tenant
    (added on 2026-12-22. Without it, reading a group that was deleted by hand returns 403 instead of 404, and the apply stops).
  - plan: `Application.Read.All`, `Group.ReadBasic.All`, `User.ReadBasic.All` (read only).
  - vending: `Application.Read.All`, `Group.ReadBasic.All` (only to look up the IDs of team groups and of the service principals of team apps).
  - The identity of the portal: changing members, and creating accounts (`Group.Create`, `User.Create` and so on). Guests are not invited.
- **Link to vending**: writing `team: <name>` in `access` of a landing zone definition grants roles to the group of that team.
  Writing `application: <team>/<app>` grants roles to the service principal of that app.
  The vending stack reads the IDs of groups and app registrations from Graph by the unique names that follow from the naming rules. It does not read the entra state.
- **Tenant defaults**: users are not allowed to create security groups, app registrations, tenants, or agent identity blueprints.
  Guests can be invited only by administrators and people with the Guest Inviter role (`authorizationPolicy`; set by seeding).
- **Deletion**: teams and apps removed from the definitions are deleted. When an app is put back in a definition, an app with the same name remaining in Deleted items
  is permanently deleted before it is created (it is not restored). Normally, destroying the platform does not delete this stack.
  It is deleted only when "Also delete what normally stays" is chosen (`destroy: on_request` in `config/stacks.yaml`).

## Results

- Team administrators can add and remove members in the portal. Permissions from vending apply directly to the members of the group.
- App registrations only come in a form without secrets. Authentication is done with federated credentials or a managed identity.
- When an app is removed from a definition and put back, its application ID (client ID) is new. The settings on the side that uses it need to be fixed.
- Deleting and recreating team groups and app registrations is stopped by the plan checks without a time-limited permission, like other protected targets.
- If the identity of the portal is recreated, the new identity is added by hand as an owner of the existing team groups ([OPS-004](../operations/OPS-004-vending.en.md)).
- Without a license, the creation of Microsoft 365 groups cannot be restricted, and users can create them. They are told apart from the platform's groups by the name prefix.
- `Group.Create` is a permission to create any group. The directory identity can be used only by the apply job on `main`,
  and what it creates is decided by the definitions and the plan checks (`resource_types` in `config/stacks.yaml`).

## Alternatives considered

| Option | Reason for not adopting it |
|:--|:--|
| The portal calls Graph to create them after approval | Only the apply job of `terraform.yaml` can use the identities that make changes (ADR-0034). Differences between the definitions and the actual objects could also no longer be detected in the same way as everything else |
| The `azuread` provider | It is not made by Microsoft. `msgraph`, which can write the Graph API directly, matches the way `azapi` is written |
| Writing group members in the definition | Every member change would need approval. Team administrators could not change them freely |
| Reading the IDs of team groups from the entra state | It breaks the rule of not reading the state of other stacks. It also adds the permission to read state |
| Restoring a deleted app when it is put back in a definition | A restored app cannot be put back into the Terraform state (it would be recreated) |
| Giving directory `Application.ReadWrite.All` or `Group.ReadWrite.All` | These can change all apps and groups in the tenant. Only what it created itself is enough |
