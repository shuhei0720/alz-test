---
id: DES-002
title: Detailed design (base of the always-on part)
status: approved
updated: 2026-12-31
source_hash: "de9f54cb3169"
---

# Detailed design (base of the always-on part)

The design of where the state is kept, the CI identities, and the pipeline. The overall approach is in
[DES-001](DES-001-architecture.en.md), and the reasons for keeping the always-on part outside the platform are in
[ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.en.md).

## 1. Structure

```mermaid
flowchart TB
  subgraph GH[GitHub Actions]
    E1[Environment plan]
    E2[Environment bootstrap]
    E3[Environment governance]
  end
  subgraph CP[Subscription of the always-on part / rg-alz-control-jpe]
    I1[id-alz-cicd-plan]
    I2[id-alz-cicd-bootstrap]
    I3[id-alz-cicd-governance]
    ST[(State storage<br>tfstate-stack name)]
  end
  subgraph AZ[Tenant]
    ROOT[Tenant root]
    ALZ[alz / alz-canary<br>Place for the platform]
    SUB[Platform subscriptions]
  end
  E1 -. OIDC .-> I1
  E2 -. OIDC .-> I2
  E3 -. OIDC .-> I3
  I1 -- Read --> ROOT
  I1 -- Read --> ST
  I2 -- Creates identities and the place for state<br>Assigns roles --> CP
  I2 -- Management group hierarchy --> ALZ
  I2 -- Placement --> SUB
  I3 -- Policies --> ALZ
```

There are two things that create resources.

| Creator | What it creates | Who runs it |
|:--|:--|:--|
| Seeding (in the [setup screens](../adr/ADR-0051-setup-from-the-introduction-page.en.md), or `uv run alzkit seed apply`) | The resource group, the state storage and the policy that prevents its deletion, the state container of `bootstrap`, the identities `plan`, `bootstrap`, `directory`, `management` and `vending` and their trust in GitHub, the portal identity, the top-level management groups, the management group settings, the registration of a resource provider (`Microsoft.Network`) at the top-level management groups, moving the platform subscriptions to the top-level management group, role assignments for `plan` and `bootstrap`, the permission to change the Entra ID diagnostic settings for `management`, the billing role for `vending` and a record of the billing scope (when new subscriptions are created; a tag of the resource group), the default user permissions of the tenant (users cannot create groups, app registrations and so on), the deletion of the automatically added assignment of the Microsoft cloud security benchmark, the complete deletion of the deleted app registrations left by an earlier platform, the place for the portal and the app registration for sign-in, the table that holds the portal's records and the policy that prevents the deletion of its storage, the key vault that holds the GitHub App key and a role that can only import and sign with that key, a role that can only send the emails of the scheduled notifications (chapter 12 of [DES-007](DES-007-portal.en.md)), the place for the agents (a Foundry resource) with the shared project and the project for platform administrators, the permissions of their identities, the service principal of the ARM MCP server, and two roles with which the vending stack and the portal stack create the parts of the agents ([ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)) | A person (Owner of the tenant root, and Global Administrator). The first time, and when the content of seeding changes |
| The `bootstrap` stack | The state containers of the remaining stacks, the remaining identities and their trust in GitHub, custom roles, role assignments for those identities and the portal identity, and the budget of the always-on part's subscription | The pipeline |

Seeding does not use Terraform, because it creates the very place where the Terraform state is kept.
It compares the desired state with the actual values, and creates, updates or deletes only what differs. Running it any number of times gives the same result.

## 2. Names

Names follow from the settings. The same rules exist in both Terraform (`modules/config`) and Python (`alzkit.naming`),
and tests check that they match. A stack builds IDs from names, without reading the state of other stacks.

| Thing | Name | Example |
|:--|:--|:--|
| Resource group | `rg-<root_id>-control-<short name of the primary region>` | `rg-alz-control-jpe` |
| State storage | `st<root_id>tf<first 8 characters of the SHA-256 of the subscription ID>` | `stalztf3303f939` |
| State container | `tfstate-<stack name>` | `tfstate-policy` |
| CI identity | `id-<root_id>-cicd-<name>` | `id-alz-cicd-governance` |
| GitHub environment | The same as `<name>` of the CI identity | `governance` |
| Top-level management groups | `<root_id>`, `<root_id>-canary` | `alz`, `alz-canary` |

## 3. State storage

| Setting | Value | Reason |
|:--|:--|:--|
| Redundancy | GZRS | The state is not lost in either a zone outage or a region outage |
| Access keys | Disabled | Only Entra ID authentication is allowed. Removes the paths through which keys or SAS could leak |
| Anonymous access | Disabled | |
| TLS | 1.2 or later, HTTPS only | |
| Public endpoint | Enabled | Read and written from GitHub-hosted runners. Protection is Entra ID authentication and permissions |
| Versioning | Enabled | Overwritten state can be restored |
| Soft delete | 30 days for both blobs and containers | Deleted state can be restored |
| Deny of deletion | Policy (effect DenyAction) | Stops mistakes that delete the whole storage. Also denies operations that delete the whole resource group |

The state is kept in a separate container per stack. State locking is done with blob leases.

A delete lock (CanNotDelete) is not used to protect it from deletion. A lock also stops the deletion of what is under the storage account
(containers, role assignments on containers). Changes that remove stacks or identities
could then not be applied by the pipeline ([ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.en.md)).

| Thing | Name | Location |
|:--|:--|:--|
| Policy definition | `<root_id>-deny-storage-delete` | Subscription of the always-on part |
| Policy assignment | `deny-state-storage-delete` | Resource group of the always-on part. The target is specified by the name of the state storage |

Seeding creates both the definition and the assignment. The CI identities have no permission to change policies in the always-on part,
so this protection cannot be removed from the pipeline.

| Operation | Result |
|:--|:--|
| Deleting the state storage | Denied |
| Deleting the resource group of the always-on part | Denied |
| Deleting a container, deleting a role assignment on a container | Possible. A container can be restored within 30 days of deletion |

## 4. Identities and permissions

No identity holds a secret. Entra ID exchanges the OIDC token that GitHub Actions issues to a job
for a managed identity token. Each identity trusts only one party.

```text
issuer:   https://token.actions.githubusercontent.com
subject:  repo:<owner>@<owner ID>/<repository>@<repository ID>:environment:<environment name>
```

The subject includes the IDs of the owner and the repository, so another repository that takes over the name cannot claim the same subject.

The identities that make changes (all except `plan`) further trust only the apply job that runs the content of `main`
([ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md)). They cannot be used from code or workflows placed on a branch.
The condition is that all of the following three match exactly.

```text
sub:              the subject above
repository_id:    <repository ID>
job_workflow_ref: <owner>/<repository>/.github/workflows/terraform.yaml@refs/heads/main
```

| Identity | Trusted party | Where it can be used |
|:--|:--|:--|
| `plan` (read only) | Jobs of the environment `plan` | `main`, pull requests (except those from forks and Dependabot) |
| Others (for changes) | The apply job of `terraform.yaml` on `main`, whose environment has the same name as the identity | `main` only |
| `portal` (in addition to the above) | The evaluation job of `agents.yaml` on `main`, in the environment `portal` (credential `github-agents`) | `main` only |

| Identity | Permission | Scope | Condition |
|:--|:--|:--|:--|
| plan | Reader | Tenant root management group, Entra ID diagnostic settings (`/providers/Microsoft.aadiam`) | |
| plan | Storage Blob Data Reader | State storage | |
| bootstrap | Managed Identity Contributor | Resource group of the always-on part | |
| bootstrap | Storage Blob Data Contributor | State storage | |
| bootstrap | Role Based Access Control Administrator | `alz-canary`, subscription of the always-on part | Assignees are service principals only |
| bootstrap | Cost Management Contributor | Subscription of the always-on part | Creates the budget of the always-on part (kept even when the platform is destroyed) |
| bootstrap | Management Group Contributor | `alz`, `alz-canary` | |
| bootstrap | User Access Administrator | `alz` | None. Needed to move subscriptions between management groups |
| bootstrap | Owner | Management groups it created (under `alz` and `alz-canary`) | None. Azure assigns it automatically. Removed when the platform is destroyed |
| governance | Resource Policy Contributor | `alz`, `alz-canary` | |
| governance | Role Based Access Control Administrator | `alz`, `alz-canary` | Only assignments that meet all three conditions below |
| governance | Storage Blob Data Contributor | `tfstate-policy-canary`, `tfstate-policy` | |
| management | Owner | Management and security subscriptions | None. Enabling "sensitive data discovery" of Defender for Cloud needs permission to assign roles ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)) |
| management | Cost Management Contributor | Connectivity subscription (and the identity subscription, if there is one) | |
| management | Monitoring Contributor | `alz` | For the diagnostic settings of management groups |
| management | Contributor | Entra ID diagnostic settings (`/providers/Microsoft.aadiam`) | So that the `management` stack owns the setting that sends Entra ID logs. Seeding grants it. Monitoring Contributor is refused (live environment, 2026-12-23). This scope holds only the settings that send Entra ID logs; users and groups cannot be changed with it |
| vending | Subscription creator (a billing role) | The billing scope (invoice section or enrollment account) | Only when new subscriptions are created. Seeding grants it (chapter 4 of [DES-006](DES-006-vending.en.md)) |
| management | Storage Blob Data Contributor | `tfstate-log-archive`, `tfstate-management` | |
| connectivity | Owner | Connectivity subscription | None. For the same reason as management. Also used to pass permissions to vending at the place for custom Private DNS zones ([ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md)) |
| connectivity | Reader | The vending identity (`id-alz-cicd-vending`) | Reads its object ID for the assignment above |
| connectivity | `alz-network-manager-scope` (a role this stack creates) | `alz` | The only operation is "write virtual networks". See the explanation below |
| connectivity | `alz-log-destination` (a role this stack creates) | Management and security subscriptions | 2 operations. Specifies the operations log and Sentinel workspaces as the destination of the activity log. Cannot read logs |
| connectivity | `alz-flow-log-destination` (a role this stack creates) | Management subscription | 4 operations (10 when Traffic Analytics is enabled). Specifies the storage in the operations log resource group as the destination of VNet flow logs. The storage forbids shared keys, so it does not touch the data. When Traffic Analytics is enabled, it can also create and delete the data collection rule and endpoint that Azure creates in the resource group of the workspace ([ADR-0041](../adr/ADR-0041-flow-logs.en.md)) |
| connectivity | Storage Blob Data Contributor | `tfstate-connectivity` | |
| vending | Management Group Contributor | `alz` | To move subscriptions between management groups |
| vending | `alz-policy-exemption` (a role this stack creates) | `alz` | 3 operations. Reads policy assignments and initiatives, and specifies an assignment as the target of an exemption (3.8 of [DES-003](DES-003-governance.en.md)) |
| vending | `alz-vending-network` (a role this stack creates) | Connectivity subscription | 32 operations. Allocation from pools, membership in network groups, DNS links (Private DNS zones and forwarding rulesets), registering the names of private endpoints, making the hub VNet the other side of a link, syncing hub-side peerings, firewall routes and rules, joining the DDoS protection plan (chapter 10 of [DES-006](DES-006-vending.en.md)) |
| vending | `alz-vending-dns` (a role this stack creates) | The place for custom Private DNS zones (`rg-alz-dns-custom-jpe`) | 9 operations. Creating, changing and deleting zones and links. Granted by connectivity (6.2 of [DES-005](DES-005-network.en.md)) |
| vending | Role Based Access Control Administrator | Same as above | Can assign only `alz-dns-records` and Reader (condition). Lets the people who use it register records in their own zones. Granted by connectivity |
| vending | `alz-log-destination` (a role this stack creates) | Management and security subscriptions | Same as above |
| vending | `alz-flow-log-destination` (a role this stack creates) | Management subscription | Same as above |
| vending | `alz-agent-projects` (a role seeding creates) | The place for the agents (Foundry resource) | 7 operations. Creates and deletes the agent project of each vending and the connection to the ARM MCP server. There is no operation to call models, and none to assign roles. Granting Reader on the vended subscription to the project identity is done with Owner permissions ([ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)) |
| vending | Storage Blob Data Contributor | `tfstate-landing-zones` | |
| vending | Owner | Vended subscriptions | This stack does not grant it. For newly created subscriptions, it gets it as the creator. For existing ones, a person assigns it |
| vending | Reader | Resource group of the always-on part | Reads the object ID of the purchasing identity (`id-alz-cicd-purchasing`), to grant it a role on subscriptions with purchases. The billing scope of new subscriptions is also read from a tag here (seeding records it) |
| purchasing | Reservation Purchaser | Vended subscriptions with purchases | This stack does not grant it. The vending stack grants it directly, only on subscriptions with purchases (Azure does not allow purchases with a role inherited from a higher level; [ADR-0037](../adr/ADR-0037-reservation-purchases.en.md)) |
| purchasing | Storage Blob Data Contributor | `tfstate-purchases` | |
| directory | Reader | Itself (`id-alz-cicd-directory`) and the portal identity (`id-alz-portal`) | Reads the object IDs of the two identities, to make them owners of team groups. Seeding creates directory |
| directory | Storage Blob Data Contributor | `tfstate-entra` | |
| portal | Container Apps Contributor | Resource group of the portal | Creates and changes the Container App and its sign-in settings |
| portal | Container Apps Jobs Contributor | Resource group of the portal | Creates and changes the job of the scheduled notifications |
| portal | Communication and Email Service Owner | Resource group of the portal | When the scheduled notifications are also sent by email, creates, changes and deletes the email sender and the sending service (Communication Services) |
| portal | Managed Identity Operator | The portal identity (`id-alz-portal`) | To give this identity to the Container App |
| portal | Storage Blob Data Contributor | The container of the portal's release files (`releases`), `tfstate-portal` | |
| portal | `alz-agent-models` (a role seeding creates) | The place for the agents | 7 operations. Places, changes and deletes the agents' models and content filters. There is no operation to change the settings of the resource, and none to assign roles |
| portal | Foundry User | The place for the agents | Evaluates the agents before the portal is released (creates a version for evaluation and calls it). Not used in pull requests (only in jobs that run the content of `main`) |
| The portal identity (`id-alz-portal`) | Reader | `alz` | Reads the platform and vended subscriptions. Cannot be used from GitHub Actions (no trust is created) |
| The portal identity (`id-alz-portal`) | Cost Management Reader | Subscription of the always-on part | It is outside the hierarchy, so only its costs are made readable. To include it in the cost allocation of the platform ([ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md)) |
| The portal identity (`id-alz-portal`) | `alz-portal-addresses` (a role the `bootstrap` stack creates) | Connectivity subscription | 2 operations. Reads the usage of address pools and the resources tied to the pools (VNets and reservations). These operations are not in the Reader role. There is no operation to allocate addresses, and none to change pools (9.3 of [DES-007](DES-007-portal.en.md)) |
| The portal identity (`id-alz-portal`) | Storage Blob Data Reader | The container of the portal's release files (`releases`) | |
| The portal identity (`id-alz-portal`) | Storage Table Data Contributor | The table of the portal's records (`records`) | Writes requests and records of operations |
| The portal identity (`id-alz-portal`) | `alz-portal-signing` (a role seeding creates) | The key vault of the portal | 3 operations. Imports the GitHub App key, reads its public part and tags, and asks for signatures. There is no operation to take out the key, and none to delete it |
| The portal identity (`id-alz-portal`) | Container Apps Jobs Operator | Resource group of the portal | A platform administrator starts the job of the scheduled notifications from the screen. There is no operation to create, change or delete jobs |
| The portal identity (`id-alz-portal`) | Foundry User | The place for the agents | Creates versions of the agents to match the definitions in the repository, and calls them. The agents read Azure with the project identity, not this identity ([ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)) |
| The portal identity (`id-alz-portal`) | `alz-portal-mail` (a role seeding creates) | Resource group of the portal | 2 operations (read and write of the sending service). Azure decides the permission to send email by write on the service (confirmed in the live environment that Reader is rejected and these two can send). The settings of the service can be rewritten, but there is no operation to read keys, and none to delete (a rewrite is found by the daily check for differences, and the pipeline puts it back). The job and the service are created after this role, so the scope is the resource group (there is one of each inside) |

Microsoft Graph permissions (application permissions) are granted per identity by seeding, and all others are removed.

| Identity | Graph permissions | Use |
|:--|:--|:--|
| plan | `Application.Read.All`, `Group.ReadBasic.All`, `User.ReadBasic.All` | The plan of teams and app registrations (read only) |
| directory | `Application.Read.All`, `Application.ReadWrite.OwnedBy`, `Group.Create`, `Group.ReadBasic.All`, `User.ReadBasic.All` | Creates team groups and app registrations. It can change only those it owns. It reads the names and descriptions of groups across the tenant (to tell when a group was deleted by hand; [DES-008](DES-008-teams.en.md)) |
| vending | `Application.Read.All`, `Group.ReadBasic.All` | Reads the group IDs of the teams written as the people who use a vending, and the service principal IDs of team apps |
| The portal identity | `Application.Read.All`, `Group.Create`, `Group.ReadBasic.All`, `User.Create`, `User.ReadBasic.All` | Adding and removing team members (only in groups it owns), creating accounts |

The other CI identities have no Graph permissions. Seeding creates the identities that need Graph permissions or permission to write tenant settings,
and grants them in the same run. The bootstrap stack creates the others.

governance can assign and delete roles only when all of the following are met.

1. The assignee is a service principal (the managed identity of a policy). It cannot assign to people or groups.
2. The role is in `config/policy-roles.yaml`, the list of roles that ALZ policies use for remediation.
3. The assignee is neither a CI identity nor the portal identity. It cannot widen its own permissions or those of other identities.

That these conditions actually take effect was confirmed in the live environment with the governance identity
(the table in [ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).
Assignments that do not state the type of the assignee (`principalType`) are also denied, so the policy stacks always state it.

Design decisions:

- plan is read only, so it cannot take the state lock. Plans on pull requests run without taking the lock.
- For a stack that has no state yet, `terraform init` tries to write an empty state, which fails with the read-only identity.
  The plan job first checks whether the state exists, and if not, creates the plan from a local empty state.
  The state is first created by the apply job (with the identity of the stack).
- At management group scope, bootstrap is the only CI identity with a role equivalent to Owner. At subscription scope,
  only management (management and security), connectivity (connectivity) and vending (vended subscriptions) are Owners.
  The `bootstrap` stack does not make other identities Owner outside the three decided platform subscriptions, and
  does not give User Access Administrator anywhere. The plan checks and the live specs confirm this.
- The identity that creates management groups and the identity that moves subscriptions is bootstrap. governance is not allowed to create them.
  The identity that creates a management group becomes the Owner of that management group. Moving subscriptions
  needs permission for role assignments without conditions. Either would make the conditions on governance meaningless
  ([ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md)).
- No identity is given permission to assign roles at the tenant root. The scope of permissions is limited to
  the top-level management groups created by seeding (`alz`, `alz-canary`) and the subscription of the always-on part.
  The platform subscriptions are placed under `alz`, and their permissions are inherited from the hierarchy.
- For each stack, the kinds of resources it may handle are written in `config/stacks.yaml`.
  This keeps unrelated resources from slipping into a stack that is applied with a powerful identity.
- management creates the resources of the platform (log destinations and so on). On subscriptions where only budgets are placed,
  it is given only a role that handles budgets ([DES-004](DES-004-management.en.md)).
- management and connectivity were Contributor at first. Contributor is safer because it cannot widen its own permissions, but
  "sensitive data discovery" of Defender for Cloud did not turn on ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).
  Even as Owner, they cannot change the policies assigned to management groups or create exemptions from them
  (Azure refuses an identity that only has Owner of the subscription. [ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md)).
- To specify a management group as the scope of network management (AVNM), you must be allowed
  "write virtual networks" (`Microsoft.Network/virtualNetworks/write`) on that management group
  (without it, creation fails with `LinkedAuthorizationFailed`; confirmed in the live environment).
  The only built-in roles that meet this are broad ones such as Network Contributor, so
  the `bootstrap` stack creates a role with only this operation, and grants it to connectivity at `alz`.
  The roles it creates list their operations one by one. Roles that include wildcards or permission management (`Microsoft.Authorization`)
  are stopped by the plan checks.
- The identity for vending (vending) is separate from the other identities of the platform. It becomes Owner on vended subscriptions, but
  on the platform subscriptions and the subscription of the always-on part, it has no permissions other than those in the table above
  (connecting to the network, specifying the destination of logs, creating agent projects, reading and so on)
  ([ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md), [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md)).
- A stack registers the resource providers it uses by itself. What it may register is written in
  `resource_providers` in `config/stacks.yaml`
  ([ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md)).

### Remaining risks

- bootstrap is equivalent to Owner under `alz`. It can also create identities and assign roles to them.
  Changes to the stacks applied with bootstrap (`stacks/bootstrap`, `stacks/management-groups-canary`,
  `stacks/management-groups`) and to `modules/management-groups` are
  reviewed more carefully than other changes.
- connectivity can create and change virtual networks in all subscriptions under `alz`
  (it cannot delete them). This is an Azure requirement for specifying a management group as the AVNM scope, and it cannot be removed as long as AVNM is used.
- management and connectivity can assign any role to anyone inside the platform subscriptions they are responsible for.
  They can be used only by the apply jobs that run the contents of `main` ([ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md)).
  Changes to `.tf` files that assign roles (such as `stacks/connectivity/dns.tf`) are reviewed carefully. The roles that the connectivity stack
  passes to vending, and their conditions, are confirmed by the plan checks.
- vending is Owner of all vended subscriptions, and can also change users' resources.
  As Management Group Contributor, it can also create, change and delete management groups under `alz`
  (it can move only the subscriptions it owns). Changes to `stacks/landing-zones` are reviewed carefully.
- `config/policy-roles.yaml` includes User Access Administrator (used by the ALZ policies that monitor the security baseline and
  that deploy monitoring agents). Owner is not included (this platform removes the assignments that use it).
  governance can rewrite policy definitions and assignments, so
  through the managed identities of policies, what it can do under `alz` is broad. This comes with the ALZ approach and cannot be removed.
- `Group.Create` of directory and the portal identity, and `User.Create` of the portal identity, are tenant-wide permissions.
  They can create any number of groups and accounts. directory can be used only by the apply job on `main`, and what it creates is decided by the definitions.
  The portal identity creates accounts only after an approved request ([DES-008](DES-008-teams.en.md)).
- The read-only `plan` can also be used from a workflow on a branch by people who can write to the repository. What can be read is the Azure configuration and the state
  (no secrets are kept there). The identities that make changes can be used only with the content of `main`. To have a person look at a change before it goes into `main`,
  set the protection of `main` and approvers on the environments ([OPS-001](../operations/OPS-001-initial-setup.en.md)).

## 5. Tenant-wide management group settings

Set by seeding. Kept even when the platform is destroyed.

| Setting | Value | Reason |
|:--|:--|:--|
| Default management group for new subscriptions | `alz` | Subscriptions created without specifying a management group are not placed outside the hierarchy |
| Require permissions for creating management groups | Enabled | By default, anyone in the tenant can create management groups |

## 6. Pipeline

The list of stacks is in `config/stacks.yaml`. Stacks are deployed from the top and destroyed from the bottom.

| Workflow | Content |
|:--|:--|
| `terraform.yaml` | Plan, apply and live specs of one stack. Called from other workflows |
| `landing-zone.yaml` | The platform pipeline. In the order: always-on part, canary hierarchy, production platform, all vendings. Plan on pull requests. On merge to `main`, apply to the always-on part, and also to the platform if it is deployed. Manual deploy and destroy of the whole (chapter 4 of [DES-003](DES-003-governance.en.md)). The always-on part is not destroyed |
| `vending.yaml` | The vending pipeline. Applies a user's request (a change to a landing zone definition or a team definition), that one only (chapter 3 of [DES-006](DES-006-vending.en.md)) |
| `portal.yaml` | The portal pipeline. Screen tests and plan on pull requests. On a merge to `main`, it builds and deploys a release and checks the deployed portal ([DES-007](DES-007-portal.en.md)) |
| `ci.yaml` | Static checks and unit tests. Runs on every pull request. Also checks what a pull request from the portal may change |
| `updates.yaml` | Weekly checks (versions, agent models, English versions of the documents). Opens an issue when something differs |
| `agents.yaml` | Agent evaluations. Runs weekly, and on merges that change the agents (before they are deployed) |
| `retry.yaml` | When one of the pipelines above (`landing-zone.yaml`, `vending.yaml`, `portal.yaml`) fails on `main`, runs only the failed jobs again (up to twice) |
| `setup.yaml` | The initial setup started from the introduction page (seeding and the first settings), and the full cleanup. Runs after the person who runs it signs in to Azure with the code shown on the screen |
| `samples.yaml` | Deploys and checks the sample app as a user (team). Started by hand |

The flow of one stack:

```mermaid
flowchart LR
  P[plan<br>Identity: plan<br>No lock] --> C1[Plan checks]
  C1 -->|Differences and main| A[Recreate the plan<br>Identity: for the stack]
  A --> C2[Plan checks]
  C2 --> AP[apply]
  AP --> S[Live specs<br>Identity: plan]
```

- The plan job reads the client ID of the apply identity from Azure and passes it to the apply job.
  Client IDs are not secrets. Only the one of the plan identity is written in a settings file (`config/seed.yaml`).
- The apply job creates the plan again. Even if the live environment changed after the plan job,
  only what passed the checks is applied. Plan files are not saved as artifacts (because the repository is public).
- For a landing zone that creates a new subscription, the apply job first applies only the creation, before it
  re-creates the plan, and waits until the role of the creating identity has taken effect
  (chapter 4 of [DES-006](DES-006-vending.en.md)). This apply alone does not go through the plan checks (its targets
  are only the operation that creates the alias and the record of the creation time; it deletes and changes nothing).
  When Databricks is created for the first time, only the workspace and the assignment of its network rules are applied first too
  (7.5 of [DES-006](DES-006-vending.en.md)). This does not go through the plan checks either.
- When an apply fails, in a deployment or a deletion, the apply job goes on from where it stopped by itself (the plan, the checks and
  the apply; `uv run alzkit ci reapply`). It does inside the job what a person does with "Re-run failed jobs".
  - Any failure is retried up to twice, after 2 and 5 minutes (within an hour and a half from the start). Azure has many ways to say
    "another change is in progress" or "not propagated yet", and they cannot all be written in the `retry` of the resources. A mistake in
    the settings, a missing quota or a denial by policy does not pass however often it is tried, so it stops after two and shows the reason.
  - The following two always pass after a while, so they are retried every minute, for up to an hour from the first failure.
    - The read right after Azure accepted a write answers "not found" (404) or "not visible" (403). The resource exists, but `azapi` does not
      wait on the reads that check whether a creation has finished, and reports a failure. What was created may then be missing from the state,
      and every later deployment would be refused with "already exists", so it is put in the state before going on.
      It happened to 1 of more than 1,000 policy definitions when deploying to a new tenant (2026-12-27). It can happen to any kind of resource.
    - A newly created Databricks refuses a call (chapter 7 of [DES-006](DES-006-vending.en.md)).
  - Only purchases of reservations are never repeated automatically. A person checks whether the purchase went through before trying again.
- Failures outside the apply (downloads, the runner, the live specs and so on) are handled by `retry.yaml`. It waits 2 minutes and runs only
  the failed jobs and the jobs after them again (up to twice). It does nothing when there is a later run, so that old content does not undo
  newer changes (vendings are always applied from the latest content, so they are run again), nor when Azure refused to create a subscription
  (chapter 4 of [DES-006](DES-006-vending.en.md)). It does not read the repository, and its only
  permission is `actions: write`.
- Only `main` is applied. Running manually from another branch produces a plan.
- On pull requests from forks and Dependabot, jobs that connect to Azure are not run.
- In the connectivity stack, before apply, the sides that use costly parts detach from them (`uv run alzkit detach`;
  [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)). It stops the effect of policies (governance), the vendings detach
  (vending), and it applies the connection that stops spokes from using the hub gateway and removes the hub VNet from the DDoS protection plan (connectivity). The plan job shows what is detached, and
  if there is nothing (the usual case), the detach job does not run. The identities that make changes trust only `terraform.yaml`, so this is placed here.
  Before the management stack too, assignments removed by toggles (AMBA and so on) are made not to enforce (governance).
- In the management stack, after AMBA is disabled, if alert rules created by AMBA policies remain,
  the plan job shows them, and the apply job deletes them even when there are no differences (`uv run alzkit amba cleanup`;
  [ADR-0044](../adr/ADR-0044-amba.en.md)).
- Jobs that connect to Azure do not use caches created by other runs.

### Plan checks (`tests/plan`)

| Check | Target stacks |
|:--|:--|
| Kinds of resources whose recreation has a large impact are not deleted or recreated without permission. Permissions for the vending stack are written with the name of the vending. Deletion of parts that disappear when a toggle is disabled (`TOGGLED_RESOURCES`) passes without permission (recreation is stopped) | All |
| Only resources of the declared kinds (`resource_types` in `config/stacks.yaml`) are handled | All |
| No resource providers other than those declared (`resource_providers` in the same file) are registered. No operations other than registration are called | All |
| CI identities are made Owner only of the three decided platform subscriptions. User Access Administrator is not given | `bootstrap`, `connectivity` |
| Permissions to assign roles are always granted with conditions | `bootstrap`, `connectivity` |
| Roles it creates list their operations one by one (no wildcards and no permission management. The only permission management operations allowed are reading policy assignments and specifying the target of an exemption) | `bootstrap` |
| The operations of the roles it creates and the role assignments of each identity follow the same design as the live specs (`tests/spec/role_designs.py`) | `bootstrap` |
| There is only one exemption for the hub subnets, on the whole connectivity subscription, and it excludes only the one route table policy | `policy-canary`, `policy` |
| The roles the connectivity stack passes to vending are only the two for custom Private DNS zones, and the one that assigns roles has conditions | `connectivity` |
| The roles given on custom Private DNS zones to the people who use them are only registering records and Reader | `landing-zones` |
| A region is removed, and the AVNM connectivity configuration deleted, only when the platform is destroyed | `connectivity` |
| Reservations already bought are not changed or deleted. The total of new purchases stays within the limit | `purchases` |
| The descriptions of the AMBA alerts match the condition of the notifications | `policy-canary`, `policy` |
| Roles assigned to the managed identities of policies are in `config/policy-roles.yaml` | `policy-canary`, `policy` |
| The managed identities of policies hold a role on every platform resource that the values of their assignments point to | `policy` |
| Role assignments state the type of the assignee | `policy-canary`, `policy` |
| No placeholder values of the library remain in policy assignments | All |

What the live specs (`tests/spec/test_bootstrap.py`) check, and how it maps to the requirements, is in
[chapter 9 of the requirements document](../requirements/REQ-001-requirements.en.md) (generated).

The role design (the operations of the roles it creates, and the role assignments of each identity) is written in one place,
`tests/spec/role_designs.py`, and both the live specs and the `bootstrap` plan check (`tests/plan/test_bootstrap_roles.py`)
use it. The live specs run only after apply, so changing only `stacks/bootstrap/roles.tf` and forgetting the design would fail
after the merge and stop every later stage (this happened on 2026-12-21). The plan check uses the same design, so it fails
in the pull request.

## 7. Adding a stack

1. Add it to `config/stacks.yaml` (name, apply identity, category, kinds of resources it may handle, resource providers to register).
   The position is decided by the order of dependencies. A stack that creates resources that policies refer to is placed above the policies
   ([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).
2. If it uses a new identity, write the permissions of that identity in `stacks/bootstrap/roles.tf`, and
   write the roles the identity should have in `tests/spec/role_designs.py` (the plan check and the live specs use it).
3. Create `stacks/<name>/`. Declare the backend `azurerm` as empty (the pipeline passes the location).
   Register the resource providers written in `config/stacks.yaml` with `azapi_resource_action`.
4. Write the specification after deployment in `tests/spec/test_<name>.py` (replace `-` in the name with `_`).
5. For a platform stack, add a deploy job and a destroy job (in reverse order) to `landing-zone.yaml`, at the same position as in the list.
   Unit tests check that the order and identities match the list.
   Portal stacks (category `portal`) are handled by `portal.yaml`. They are not added to the platform pipeline.
6. Add what must not remain after destroy to `tests/spec/test_destroyed.py`.
7. If the identity for policy remediation needs a role targeting the resources of this stack,
   add the resource group to `resource_groups_ready` in `modules/policy/settings.tf`.
