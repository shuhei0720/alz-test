---
id: DES-008
title: Detailed design (teams and app registrations)
status: approved
updated: 2026-12-29
source_hash: "5d87282629da"
---

# Detailed design (teams and app registrations)

The design of user teams (Entra ID security groups) and of the teams' app registrations.
The `entra` stack creates them from the definitions in `config/teams/`. The decisions and reasons are in
[ADR-0038](../adr/ADR-0038-teams-in-entra.en.md), vending permissions are in [DES-006](DES-006-vending.en.md), and
identities and permissions as a whole are in [DES-002](DES-002-control-plane.en.md).

This document covers the part that creates objects from the definitions (chapters 2 to 9), and the team screens and requests of the portal (chapter 10).
Guests are not invited (when needed, a platform administrator invites them in the Microsoft Entra admin center).

## 1. Structure

```mermaid
flowchart LR
  FILE[config/teams/<br>sales-portal.yaml] --> ENTRA[entra stack<br>identity: directory]
  ENTRA --> GROUP[Security group<br>alz-team-sales-portal]
  ENTRA --> APP[App registration<br>alz-app-sales-portal-web]
  APP --> SP[Service principal]
  APP --> FIC[Federated credential]
  PORTAL[Portal] -. Adds and removes members .-> GROUP
  LZ[config/landing-zones/<br>sales-portal.yaml<br>access: team, application] --> VEND[landing-zones stack]
  VEND -. Reads the ID by unique name .-> GROUP
  VEND -. Reads the ID by unique name .-> SP
  VEND --> RBAC[Subscription<br>role assignments]
  RBAC -. Principal .-> GROUP
  RBAC -. Principal .-> SP
```

## 2. Definitions

One file is one team. The file name is the team name (lowercase letters, digits, and hyphens; 3 to 20 characters).
The schema is `schemas/team.schema.json`.

```yaml
display_name: 営業ポータルの開発チーム
description: 営業ポータルを作り、運用する。
admins:                       # Team administrators (UPNs or object IDs). 1 to 10 people
  - sato@contoso.example
applications:                 # Optional. Up to 20
  - name: web                 # Unique within the team
    display_name: 営業ポータル
    web_redirect_uris:        # Apps that run on a server (https only)
      - https://sales-portal.contoso.example/.auth/login/aad/callback
    spa_redirect_uris: []     # Apps that run in the browser
    federated_credentials:    # Optional. Up to 10. Used instead of secrets
      - name: github-production
        github:
          repository: contoso/sales-portal
          environment: production
      - name: batch
        managed_identity: 00000000-0000-0000-0000-000000000000   # Object ID of the managed identity
```

Teams that use the sets shared by the company also have `ai`, `data` and `databricks` (10.5; what they contain is in [DES-006](DES-006-vending.en.md), 7.3 to 7.5).

Validation (`uv run alzkit validate`) checks the following in addition to the schema.

- App names and the names of credentials within an app do not overlap.
- The same principal (a repository and environment, or a managed identity) is not written twice for the same app.
- `team` in `access` of a landing zone definition points to a team that has a definition. `application` (`<team>/<app>`) points to
  an app in `applications` of a team that has a definition.

## 3. Names

| Object | Name | Example |
|:--|:--|:--|
| Group (display name, unique name, mail nickname) | `<root_id>-team-<team>` | `alz-team-sales-portal` |
| Group description | `display_name` of the definition | `営業ポータルの開発チーム` |
| Unique name of the app registration | `<root_id>-app-<team>-<app>` | `alz-app-sales-portal-web` |
| Display name of the app registration | `display_name` of the definition | `営業ポータル` |
| Tag of the app registration | `<root_id>-team-<team>` | Used to find the team's apps |

The name prefixes (`team_group_prefix`, `application_name_prefix`) are built with the same rules by the output `entra_names` of `modules/config` and
by `src/alzkit/naming.py` (`tests/unit/test_terraform_parity.py`).

## 4. What is created

| Object | Content | When it is changed |
|:--|:--|:--|
| Group | Security group (no mail). Owners are the directory identity and the portal identity | The display name and description are set back to the definition (`msgraph_update_resource`). Owners are set only at creation |
| App registration | Own tenant only (`AzureADMyOrg`). Redirect URIs. Implicit grant is not used. The only owner is the directory identity | Set back to the definition |
| Service principal | The instance of the app registration in the tenant (needed for sign-in) | Recreated only when the app registration is recreated |
| Federated credential | Trusts a GitHub Actions environment or a managed identity. The audience is `api://AzureADTokenExchange` | Set back to the definition |

What is not created:

- Secrets and certificates. The only owner of an app registration is the directory identity, so people in the team cannot add them.
- Group members. Team administrators add and remove them in the portal. Terraform does not look at them.
- API permissions (such as Microsoft Graph delegated permissions) and their consent. When needed, a platform administrator grants them in the Microsoft Entra admin center.
- Azure roles. When an app needs Azure permissions, write `application` in `access` of the landing zone definition (chapter 6).

The subject of a GitHub Actions credential is decided by the repository and the environment (`repo:<owner>/<repository>:environment:<environment>`).
Repositories created on or after 2026-07-15 use a form that includes the owner and repository IDs, so write `owner_id` and
`repository_id` in the definition (`repo:<owner>@<ID>/<repository>@<ID>:environment:<environment>`).

## 5. Identities and permissions

Graph permissions (application permissions) are granted by seeding (`src/alzkit/seed.py`). Other permissions are removed.
An added permission takes about 30 minutes to work for that identity (chapter 8 of
[REQ-001](../requirements/REQ-001-requirements.en.md)). For a change that adds a permission, run seeding, wait about
30 minutes, and then merge.

| Identity | Graph permissions | Where it is used |
|:--|:--|:--|
| directory | `Application.Read.All`, `Application.ReadWrite.OwnedBy`, `Group.Create`, `Group.ReadBasic.All`, `User.ReadBasic.All` | Apply of `entra`. It can create groups and app registrations. It can change only what it owns. It reads the names and descriptions of groups across the tenant (so that a group deleted by hand reads as gone and the next apply recreates it; without this the read returns 403 and the apply stops) |
| plan | `Application.Read.All`, `Group.ReadBasic.All`, `User.ReadBasic.All` | Plan of all stacks (read only) |
| vending | `Application.Read.All`, `Group.ReadBasic.All` | Apply of `landing-zones`. It only reads the IDs of team groups and of the service principals of team apps |
| Portal identity | `Application.Read.All`, `Group.Create`, `Group.ReadBasic.All`, `User.Create`, `User.ReadBasic.All` | Adding and removing members of team groups (only groups it owns). Creating accounts (it cannot change or delete the people it created) |

- directory is created by seeding, and trusts only the GitHub environment `directory` on `main`. In Azure, it has only Reader on itself and the portal identity,
  and its own state (`stacks/bootstrap/roles.tf`). To make the two identities owners of groups, it reads their
  object IDs from the resource IDs decided by the naming rules.
- Seeding also creates the vending and portal identities, so that it can grant their Graph permissions in the same run.

### Tenant defaults

Seeding changes the tenant's default user permissions (`authorizationPolicy`) as follows.

| Item | Value | Reason |
|:--|:--|:--|
| Creating security groups | Users cannot create them | Teams are created by request |
| Creating app registrations | Users cannot create them | App registrations are created by request. Users are not allowed to create apps with secrets |
| Creating tenants | Users cannot create them | |
| Creating agent identity blueprints | Users cannot create them | Agent identities are limited to what the platform decides (the managed identities of Foundry projects) |
| Inviting guests | Only administrators and people with the Guest Inviter role | The portal does not invite. When needed, a platform administrator invites them in the Microsoft Entra admin center |

The blueprint item (`allowedToCreateAgentIdentityBlueprints`) exists only in the Microsoft Graph beta (2026-12-19, live environment).
Seeding reads and writes only this setting through beta. When it is added to v1.0, it goes back to v1.0.

Creation of Microsoft 365 groups cannot be restricted without Entra ID P1. Users can create them, but they can be told apart from the platform groups by the name prefix.

## 6. Link to vending

In `access` of a landing zone definition, write a team, a team app, or an object ID.

```yaml
access:
  - team: sales-portal
    role: contributor
  - application: sales-portal/web   # <team>/<app>. Assigned to the app's service principal
    role: contributor
  - principal_id: 00000000-0000-0000-0000-000000000000
    principal_type: User
    role: reader
```

- The vending stack reads the ID of the team group from Graph by unique name (`uniqueName eq '<root_id>-team-<team>'`).
  It does not read the entra state (chapter 4 of [DES-001](DES-001-architecture.en.md)).
- This `application` is the only way to give an app Azure permissions. When a GitHub Actions environment or a managed identity acts as
  the app through a federated credential, it can operate the subscription with the roles assigned to the app's service principal.
  The vending stack reads the app registration by unique name (`uniqueName eq '<root_id>-app-<team>-<app>'`), and
  reads the ID of the service principal with its application ID (`appId eq '<ID>'`). There is no need to look up and write object IDs.
- The name of a role assignment is decided by the team (`team:<team>`) or app (`app:<team>/<app>`) and the role.
  Even if the group or app is recreated, the name does not change; only the principal changes.
- When a team or app is added in the same request, the group or app does not exist at the time of the PR plan, so that assignment does not appear in the plan.
  After the merge, `entra` is applied before `landing-zones`, so the group and app exist.

## 7. Change and delete

| What you do | What happens |
|:--|:--|
| Change the display name or description of a team | The group description changes. The group name does not change |
| Change the team administrators | The permission to change members in the portal changes. If someone who is not in the tenant is written, the plan fails |
| Change the team name (file name) | It is recreated as a different team. Members and role assignments are not carried over. Deleting the old group needs the permission below |
| Delete a team | The group is deleted. Members and the role assignments to that group are lost. Remove it from the landing zone definitions first (validation does not pass an `access` that points to a team that does not exist). The permission below is needed |
| Add or change an app | The app registration is created, or changed to match the definition |
| Delete an app | The app registration, service principal, and credentials are deleted. The app registration stays in "Deleted items" for 30 days. Remove it from `access` of the landing zone definitions first (validation does not pass an `access` that points to an app that does not exist). The permission below is needed |
| Put a deleted app back in the definition | The app with the same name left in the deleted items is permanently deleted first, and then it is created (it is not restored). The application ID is new |
| Destroy the platform | Normally this stack is not destroyed, and teams and apps remain. Choosing "Also delete what normally stays" deletes them together with their members (`destroy: on_request` in `config/stacks.yaml`) |

For team groups (deleting one loses its members) and app registrations (recreating one changes its application ID),
the plan check stops deletion and recreation (NFR-OPS-03, the same as other protected resources). An accident in which a code change
recreates every team is also stopped here. To delete one on purpose, write a permission with an expiry date in `config/destroy-allowlist.yaml` in the same PR.

```yaml
allow:
  - address: msgraph_resource.team["sales"]
    until: 2027-01-31
    reason: 営業チームをやめる
  - address: msgraph_resource.application["sales/web"]
    until: 2027-01-31
    reason: アプリの登録をやめる
```

Changing the group description (`msgraph_update_resource`) and cleaning up deleted items (`msgraph_resource_action`)
do not delete anything in Entra even when they leave the state, so no permission is needed.

Cleaning up deleted items is done with one operation per app (`msgraph_resource_action`). It runs only once, when the app is created:
if an app with the same name is in the deleted items, it permanently deletes it; if not, it only reads the deleted items and finishes. After that it does nothing
(it stays in the state, but does not show as a difference).

To match the propagation delay of Graph, the following are retried.

| Situation | How it is refused |
|:--|:--|
| Concurrent writes | `concurrent requests` |
| Changing the description of a group right after it is created | 403 (`Authorization_RequestDenied`). About 30 seconds |
| The service principal right after the app registration is created | The app is not visible yet |
| Adding credentials to the same app at the same time | "A property with the same value exists". Real duplicates are stopped earlier by validation |

Do not delete groups and app registrations that the platform created in the Microsoft Entra admin center. A group deleted by hand is recreated in the next run
(its members do not come back). An app registration cannot be created with the same name while it remains in the deleted items, and apply fails.
If it is permanently deleted in "App registrations" → "Deleted applications" in the Microsoft Entra admin center, the next run creates it anew
([OPS-004](../operations/OPS-004-vending.en.md)). Do not restore it. A restored app cannot be put back in the state, and apply keeps failing.

Only its owner can permanently delete a deleted item, and the owner is the directory identity that created it.
When the platform is removed completely and built again, this identity is new, and it cannot permanently delete
the app registrations that the earlier platform deleted (apply stops with 403; confirmed in the live environment).
So the two steps that run with a person's rights clean up. Removing the permanent part (`alzkit seed remove`) also
removes the platform's team groups and app registrations from the deleted items. Seeding permanently deletes the
platform's app registrations left in the deleted items. It does not tell apart who deleted them (the owner of a
deleted item cannot be read; confirmed in the live environment). All that is lost is the 30 days in which they
could be restored, and the platform never restores.

## 8. Pipelines

| Pipeline | When it runs | Order |
|:--|:--|:--|
| Platform (`landing-zone.yaml`) | Same as the other stacks | After `policy`, before `landing-zones` |
| Vending (`vending.yaml`) | Only when `config/teams/` changes | Before `landing-zones`. Skipped if there are no team changes |

- Changes to `config/teams/` are submitted by a portal request (10.5) or by a PR from a platform administrator.
- The plan check confirms that this stack handles only the types in `resource_types` of `config/stacks.yaml`
  (`Microsoft.Graph/applications`, `.../federatedIdentityCredentials`, `Microsoft.Graph/directory/deletedItems`,
  `Microsoft.Graph/groups`, `Microsoft.Graph/servicePrincipals`).
  A Graph type is decided by removing IDs and keys from the URL (`graph_type` in `src/alzkit/plan.py`).

## 9. Tests

| Test | What it checks |
|:--|:--|
| `tests/unit/test_validate.py` | The definition schema, overlapping names, and the teams and apps that `access` of vending points to |
| `tests/unit/test_seed.py` | Graph permissions per identity (others are removed), the tenant defaults, the trust of the directory identity |
| `tests/unit/test_plan.py` | How the type of a Graph resource is decided |
| `tests/unit/test_ci.py` | The order of the pipelines, and that it runs only when teams change |
| `tests/spec/test_entra.py` | That groups and app registrations match the definitions and that nothing outside the definitions exists. Owners, no secrets, Graph permissions |
| `tests/spec/test_bootstrap.py` | The Azure roles of the directory identity |
| `tests/spec/test_landing_zones.py` | That roles are assigned to the teams in `access` of vending and to the service principals of the team apps |
| `tests/unit/portal/test_teams.py` | In the portal: what is visible, adding and removing members and their history, permissions, handling of propagation delay |
| `tests/unit/portal/test_team_requests.py` | Team requests (new files, overlapping names, administrators not in the tenant, that app registrations cannot be deleted) |
| `tests/unit/portal/test_account_requests.py` | Account requests (nothing appears in the repository, receiving and the password, overlapping names, the delay until joining the team, when there is no domain) |
| `tests/e2e/test_teams.py` | Team screens (adding and removing, what is visible, choosing a team when granting permissions, team, app registration, and account requests, smartphones) |
| `tests/e2e/test_deployed.py` | That the real portal reads teams through Graph, and does not show them to or let them be changed by identities outside the team |

## 10. Team screens of the portal

"Teams" in the menu shows the list of teams and a screen for each team (FR-PRT-29).
Adding and removing members is not a request; the portal changes the group directly through Graph (FR-IAM-07; the only exception to FR-PRT-04).
The reason is in [ADR-0038](../adr/ADR-0038-teams-in-entra.en.md).

### 10.1 What is read

| Shown | Read from |
|:--|:--|
| Teams, team administrators, apps | The definitions (`config/teams/`). What is included in the portal's release |
| Group | `groups(uniqueName='<root_id>-team-<name>')` |
| Members | `groups/{id}/members` (display name and sign-in name. Members that are not users (such as nested groups) are shown with their kind, and are not removed from the portal) |
| Team administrators | `users/{UPN or object ID}`. Gets the object ID and compares it with the person who signed in |
| Client ID of an app | `applications(uniqueName='<root_id>-app-<team>-<app>')` |
| Vendings that the team has roles on | `team` in `access` of the landing zone definitions (cancelled ones are not shown) |
| History of additions and removals | The portal's records (category `team-<name>`; the 20 newest) |

What is read is remembered for 1 minute. Additions and removals that the portal made itself are shown on the screen right away (10.4).

### 10.2 What is visible, and who can change it

| Person | Teams visible | Can change members |
|:--|:--|:--|
| Platform administrator | All | All |
| Team administrator | Teams they administer | Teams they administer |
| Member | Teams they are a member of | No |
| Others | None (team screens are 404) | No |

- The API checks again whether a change is allowed. It does not just hide the buttons on the screen.
- A person to add is searched for among the tenant users by at least the first 2 characters of their name, sign-in name or email address (up to 10 people).
  A `'` in the input becomes `''` inside the Graph filter.

### 10.3 Add and remove

| Operation | Graph | When it is refused |
|:--|:--|:--|
| Add | `POST groups/{id}/members/$ref` | If the person is already a member, nothing is done (a 400 "already exists" is also treated as success) |
| Remove | `DELETE groups/{id}/members/{人}/$ref` | A 404 means the person was just added and cannot be removed yet (about 1 minute). The user is told to wait (409) |
| Add, remove | | A 403 or 404 means the portal is not an owner of the group. The user is told that it cannot be changed (409) |

- The portal identity can change only team groups it owns (it owns the groups it created with `Group.Create`;
  [DES-002](DES-002-control-plane.en.md)). It cannot add or remove members of groups made by hand.
- For a team whose group does not exist yet (right after the definition is merged), the screen shows "Waiting for the group to be created", and adding and removing are stopped.
- Additions and removals are recorded in the portal's records (when, who, whether added or removed, and the person). They are shown in the history on the team screen.

### 10.4 Propagation delay

Graph delays checked in the live environment:

| Situation | What happens | How the portal handles it |
|:--|:--|:--|
| Removing right after adding | Refused with 404 for about 1 minute | Tells the user "Wait about a minute" |
| Reading the list right after adding or removing | An old list is returned | Overlays the additions and removals the portal made itself on the list for 3 minutes |
| Azure permissions of a person who was added | It takes a few minutes until the role assignment to the group takes effect for that person | Not shown on the screen (an Azure delay) |
| Adding an account to a group right after it is created | Refused with 400 (the person does not exist) for about 10 seconds | Tries up to 5 times, every 5 seconds (10.6) |
| Searching by sign-in name for an account right after it is created | Not found | Overlapping names are also checked with the Graph 400 (10.6) |

With sample data (`--demo`), Graph is replaced with a sample that refuses in the same ways (`src/alzportal/demo_teams.py`).
With sample data, groups and app registrations come into existence after the request is applied (right after the merge, they do not exist yet).

### 10.5 Team and app registration requests

Like other definitions, team definitions are changed through request → PR → checks → approval (merge) by a platform administrator → apply by the pipeline
(FR-IAM-10, chapter 10 of [DES-007](DES-007-portal.en.md)).

| Kind | Items changed | Who can submit |
|:--|:--|:--|
| Team creation | A new file (name, display name, description, team administrators, app registrations) | Anyone who has signed in. The team administrator field starts with the person making the request (by the sign-in name in the tenant; for a person with a personal Microsoft account, it differs from the address they sign in with) |
| Team change | `display_name`, `description`, `admins` | The administrators of that team and platform administrators |
| App registration | `applications` | Same as above |
| Use AI | `ai` (the monthly cost limit, the apps that call models, the apps that store images) | Same as above |
| Use data | `data` | Same as above |
| Use Databricks | `databricks` | Same as above |

- When started from a team screen, it opens with that team selected. The list of teams has an entry point for creating a team.
- "Use AI", "Use data" and "Use Databricks" cannot be chosen, with the reason shown, while the company has no shared services yet. After
  approval, the vending pipeline applies the landing zone that has the shared services and creates the place of the team
  ([DES-006](DES-006-vending.en.md), 7.3 to 7.5).
  The team screen shows where to connect, the name of the place, and whether it is running now.
- On submission, in addition to the same validation as CI, the following is checked.
  - Whether newly written team administrators are in the tenant (`users/{UPN}`). If not, the plan would fail, so it is refused first.
    If Graph cannot be read, it proceeds without checking (the plan checks it).
  - Whether an existing app registration has been deleted (renaming also counts as deleting). If it is deleted, the application ID
    does not come back, and the plan check also asks for a permission (chapter 7). Such requests are not accepted; the user is asked to send a question instead.
- If the name of a new team overlaps with an existing team, it is refused. If a request to create a team with the same name is in progress, the one submitted later is refused.
- `config/teams/` was added to the places that portal PRs may change (the first step of `.github/workflows/ci.yaml`).
  What can be changed if the portal is taken over is in 10.5 of [DES-007](DES-007-portal.en.md).
- After the merge, the vending pipeline creates the groups and app registrations with the `entra` stack (chapter 8).
  When that run finishes, the request screen shows "Applying finished".

### 10.6 Account creation requests

This creates tenant accounts (members) for people who join a team (FR-IAM-11). It does not become a PR. Names (display name and sign-in name) are
kept only in the portal's records (Table Storage), not in the public repository.

| Stage | What is done | Who |
|:--|:--|:--|
| Submit | Write the display name and the sign-in name (`<name>@<user_domain>`) | The administrators of that team and platform administrators |
| Approve | Look at the content, and approve or reject | Platform administrators |
| Receive | The portal creates the account, adds it to the team group, and shows the initial password only once | Only the requester |

- The domain is `user_domain` in the platform configuration (`config/platform.yaml`). If it is not written, the request kind is not shown and submission is refused.
- On submission, if the sign-in name is already in use, it is refused. If a request with the same sign-in name is in progress, the one submitted later is refused.
- The account is created not on approval but when the requester receives it. This is so that the password is shown only to the person receiving it.
  - The portal generates the password (16 characters; it always includes uppercase letters, lowercase letters, and digits, and leaves out confusable characters). It is included only in the response, and
    kept in neither the records nor the logs. The browser is not allowed to keep it either (`Cache-Control: no-store`). A second receipt is refused.
  - The created account changes its password at the first sign-in (`forceChangePasswordNextSignIn`).
  - Even if it is received from two places at the same time, it is created only once (a marker that it is being created is kept in the records for 60 seconds).
  - If the same sign-in name is used through another route before it is received, it cannot be created. The request becomes "Apply failed", and
    the requester is asked to contact a platform administrator.
- Right after creation, the account cannot be added to the group (10.4). If it could not be added after several tries, the screen says so, and the team administrator
  adds it from the team screen. The team history records that the requester added it.
- Resetting the password when it could not be received (for example, the screen was closed) and deleting accounts are done by a platform administrator in the Microsoft Entra admin center.
  The portal identity has only `User.Create`, and can neither change nor delete the people it created (403 in the live environment).
