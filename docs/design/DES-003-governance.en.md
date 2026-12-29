---
id: DES-003
title: Detailed design (management groups and policies)
status: approved
updated: 2026-12-29
source_hash: "88fe1fe1329d"
---

# Detailed design (management groups and policies)

The management group hierarchy, the placement of the platform subscriptions, and the design of the policies. The
overall approach is in [DES-001](DES-001-architecture.en.md), and identities and permissions are in
[DES-002](DES-002-control-plane.en.md).

## 1. Structure

```mermaid
flowchart TB
  ROOT[Tenant root]
  ROOT --> ALZ[alz<br>Azure Landing Zones]
  ROOT --> CAN[alz-canary<br>For verification. Same structure, no subscriptions]
  ROOT -.outside the hierarchy.-> CP[Always-on part subscription]
  ALZ --> PLAT[alz-platform]
  ALZ --> LZ[alz-landingzones]
  ALZ --> SB[alz-sandbox]
  ALZ --> DEC[alz-decommissioned]
  PLAT --> MGMT[alz-management]
  PLAT --> CONN[alz-connectivity]
  PLAT --> IDEN[alz-identity]
  PLAT --> SEC[alz-security]
  LZ --> CORP[alz-corp]
  LZ --> ONL[alz-online]
  MGMT --- S1[(management)]
  CONN --- S2[(connectivity)]
  IDEN --- S3[(identity)]
  SEC --- S4[(security)]
```

| Stack | Content | Apply identity |
|:--|:--|:--|
| `management-groups-canary` | The canary hierarchy (management groups below the top level) | bootstrap |
| `policy-canary` | Applying policies to the canary hierarchy | governance |
| `management-groups` | The production hierarchy (management groups below the top level) and the placement of the platform subscriptions | bootstrap |
| `policy` | Applying policies to the production hierarchy. Role assignments for the remediation identities, scoped to platform resources | governance |

The two canary stacks are deployed first, and only after they pass their live specs does the run go on to the
production stacks (chapter 4).
The production policy stack is deployed after the stacks that create the platform resources the policies refer to
(`management` and others), and destroyed before them ([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).

The two at the top (`alz`, `alz-canary`) are created by seeding and remain when the platform is destroyed. Below them
is the platform.
Why the hierarchy is built with the bootstrap identity is in
[ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md).

## 2. Management groups

The hierarchy is written once, in `config/management-groups.yaml`. Production and canary are built from the same
definition.

| Rule | Content |
|:--|:--|
| ID | `<top-level ID>-<name>`. Examples: `alz-corp`, `alz-canary-corp` |
| Display name | In the canary hierarchy, ` (canary)` is added at the end |
| Depth | Up to 2 levels below the top level. Terraform splits the resources by depth and creates them in order |
| Parent | Write the parent first. `uv run alzkit validate` checks this |
| Groups of policies | Written in `archetypes`. Those of the ALZ library and those in `lib/archetype_definitions/` |
| Subscriptions | In `subscriptions`, write the platform subscriptions placed there. Each is placed in exactly one place |

- Of the current ALZ architecture, `local` (the extension for sovereign clouds) is not built.
- No management group dedicated to AI workloads is built ([ADR-0012](../adr/ADR-0012-ai-workloads.en.md)).
- No subscriptions are placed in the canary hierarchy. It is used to confirm, before production, that changes to the
  hierarchy and policy definitions and assignments are accepted by Azure.
- The content of the hierarchy is in `modules/management-groups`; `management-groups-canary` and `management-groups`
  are thin stacks that only pass the target hierarchy.

### Placement of subscriptions

| When | Where the platform subscriptions are |
|:--|:--|
| After seeding, before the platform is deployed | Directly under `alz` |
| After the platform is deployed | The management groups written in `config/management-groups.yaml` |
| After the platform is destroyed | Directly under `alz` (when the placement is removed, they go back to the default location) |

At no time do they go outside the hierarchy (directly under the tenant root). The always-on part subscription, on
the other hand, is outside the hierarchy at all times. This keeps the platform policies and the permissions of the
identities that build the platform from reaching the always-on part.

### Handling temporary failures

Right after a management group is created or deleted, other operations may not see it. The following failures are
retried.

| Failure | When it happens |
|:--|:--|
| Parent management group not found | Creating a child right after creating its parent |
| Children remain | Deleting a parent right after deleting its children |
| No permission | Permissions have not yet reached a management group that was just created |
| Owner assignment failed | Recreating with the same name right after deleting |

## 3. Policies

### 3.1 What is assigned where

```mermaid
flowchart LR
  Y[config/management-groups.yaml] -->|alzkit lib generate| A[lib/architecture_definitions/]
  L[ALZ library<br>pinned version] --> P[Data source of the<br>alz provider]
  A --> P
  C[Own definitions in lib/] --> P
  S[config/platform.yaml<br>config/settings.yaml<br>config/policy.yaml] --> M[modules/policy]
  P --> M
  M -->|azapi| AZ[Definitions, initiatives,<br>assignments, role assignments]
```

- The ALZ library and the AMBA (Azure Monitor Baseline Alerts) library are referenced with versions pinned in
  `lib/alz_library_metadata.json`.
  The AMBA archetypes (`amba_*`) are attached to the same management groups as the ALZ ones
  ([ADR-0044](../adr/ADR-0044-amba.en.md)).
- Which set (archetype) is applied to which management group is kept in `lib/architecture_definitions/`.
  It is generated from `config/management-groups.yaml`, so do not edit it by hand. If it is out of date, validation
  fails.
- The `alz` provider is used only to read and compute from the library (data source).
  Changes are applied to Azure with `azapi` ([ADR-0002](../adr/ADR-0002-azapi-only.en.md)).
- The content is in `modules/policy`; `policy-canary` and `policy` are thin stacks that only pass the target
  hierarchy.
  The same content is applied to the canary hierarchy first.

### 3.2 Assignments specific to this platform

| Archetype | Management group | Assignment | Purpose |
|:--|:--|:--|:--|
| `platform_custom` | `platform` | `Audit-Tag-DeployedBy`, `Audit-Tag-DeployedBy-Rg` | Detects resources and resource groups without the common tag `deployed_by` in the platform subscriptions, to find what Terraform does not manage. The resource detection is an own definition, and excludes resources with a tag that tells who created them (`_deployed_by_amba` on AMBA alert rules) ([ADR-0044](../adr/ADR-0044-amba.en.md)) |
| `root_custom` | Top level | `Deploy-Diag-LogsAudit` | Sends only the audit categories of resource diagnostic logs to the log destination (3.4) |
| `landing_zones_custom` | `landingzones` | `Deny-VNet-Without-Ipam` | Does not let users' VNets take addresses from anything other than the platform's IPAM pools ([DES-005](DES-005-network.en.md), chapter 2) |
| `landing_zones_custom` | `landingzones` | `Deny-AI-Unapproved-Model` | Lets Foundry in users' subscriptions have only the publishers and models allowed by the platform settings (`ai_models`) (3.10) |
| `landing_zones_custom` | `landingzones` | `Deny-Spoke-Dns-Zones` | Does not let users' subscriptions have Private DNS zones other than those created by services ([DES-005](DES-005-network.en.md), 6.1) |
| (outside the library) | `landingzones` | `Deploy-Hub-Dns-Link-<short name>` | Links Private DNS zones in users' subscriptions to the hub VNet of that region. One per hub ([DES-005](DES-005-network.en.md), 6.1) |

- The definition for detecting resource groups is the ALZ library's (`Audit-Tags-Mandatory-Rg`). The definition for
  detecting resources (`Audit-Tag-DeployedBy`) is ALZ's `Audit-Tags-Mandatory` with the exclusion of tags that tell
  who created the resource added.
  They are not assigned to users' subscriptions (users' resources are outside the management of this platform's
  Terraform).
- The definitions `Audit-Tag-DeployedBy`, `Deny-VNet-Without-Ipam`, `Deny-Spoke-Private-DNS-Zones` and
  `Deploy-Private-DNS-Zone-Hub-Link` are specific to this platform
  (`lib/policy_definitions/`). Like the ALZ library definitions, they are placed at the top-level management group
  (`root_custom`).
- `Deploy-Hub-Dns-Link-<short name>` grows with the number of hubs (the region settings), so it is not a library
  assignment; `modules/policy/hub-links.tf` creates it. Its remediation identity is given Private DNS Zone
  Contributor (`landingzones`) and
  Network Contributor (the hub VNet, to make it the link target). The latter is not given in the canary hierarchy
  (remediation does not run there).
- The assignments that associate VNets with a DDoS protection plan (`Enable-DDoS-VNET` and the Modify policy in
  `Enforce-GR-Network0`) are turned on only when there is a plan (`ddos_protection: network`). Besides the role that
  writes to VNets (which the library provides), the remediation identity needs permission to join the plan
  (`Microsoft.Network/ddosProtectionPlans/join/action`). The library does not provide a role on the plan, so
  `modules/policy` gives Network Contributor scoped to the plan only. It is not given in the canary hierarchy.
  Before it was given, remediation of vended VNets was refused for lack of the join permission (`production`,
  2026-12-20).
  The VNet itself points to an IPAM pool, so writing it back (PUT) in remediation also needs permission to associate
  with the pool
  (even after the role was given, it was refused for lack of the association permission, on the same day). IPAM Pool
  User is given, scoped to network management (AVNM)
  (added to `config/policy-roles.yaml`).
  The identity that creates VNets (vending) also needs permission to join the plan
  ([DES-006](DES-006-vending.en.md), chapter 10).
- The remediation identities of the assignments that roll out monitoring and change tracking to virtual machines
  (`vm_insights` and `change_tracking`) need permission to attach the platform's monitoring agent identity to virtual
  machines (`Microsoft.ManagedIdentity/userAssignedIdentities/assign/action`) and permission to associate virtual
  machines with the data collection rule for change tracking. The library only provides roles on the VM Insights rule,
  so `modules/policy` gives Managed Identity Operator on the monitoring agent identity only, and Monitoring Contributor
  on the change tracking rule only. They are not given in the canary hierarchy. Before they were given, remediation of
  a virtual machine in a vended subscription was refused for lack of permission (`production`, 2026-12-20).
- The remediation identity of the assignment that registers the names of private endpoints (`Deploy-Private-DNS-Zones`)
  needs permission to join the zones it registers into (`Microsoft.Network/privateDnsZones/join/action`). The library
  provides roles for only 38 of the 70 zones, so `modules/policy` gives Private DNS Zone Contributor, scoped to the
  place of the zones (the resource group). It is not given in the canary hierarchy. Before it was given, registration for
  Cosmos DB and AI Search was refused for lack of permission (`production`, 2026-12-27).
- The plan checks confirm that the remediation identities hold a role on every platform resource that the values of
  their assignments point to. If a library update adds an assignment with a missing role, it is found before
  remediation runs.
- Mistakes in the rules of own definitions are not found until they are placed in Azure. Placing them in the canary
  hierarchy first finds them before going on to production. A common mistake (counting a different array inside
  `count`) is also found by unit tests.

What `Deny-VNet-Without-Ipam` denies, and how it is checked:

| How the VNet address space is written | Result | Every pipeline run (read permission) | `--preflight` (permission to deploy) |
|:--|:--|:--|:--|
| Taken from a platform pool | Can be created | Checked | Checked |
| A VNet taken from a pool, updated with its content as read | Can be created | Checked | Checked |
| Hand-written addresses added to addresses taken from a pool | Denied | Checked | Checked |
| Hand-written addresses only | Denied | Cannot be checked | Checked |
| Taken from a pool that is not the platform's | Denied | Cannot be checked | Checked |
| Both a pool and hand-written addresses written at creation | Denied | Cannot be checked | Checked |

- Every pipeline run checks with a query to Azure (checkPolicyRestrictions). This query only answers when the denial
  is decided by the content passed alone. When a field that was not written is what decides it, it does not answer.
- All the ways of writing are checked with the deployment's pre-validation (validate). It gets the same evaluation
  as a real deployment, and creates nothing.
  It needs permission to deploy, so it is not run in the pipeline (read-only identity). When the rules change, a
  platform administrator runs it.

  ```bash
  uv run pytest tests/spec/test_landing_zones.py --live --preflight -k denied_at_deployment
  ```
The definition for diagnostic logs is Azure's built-in initiative (the one that sends only the audit categories).

### 3.3 How platform values are passed

The ALZ assignments hold placeholder values for things such as the log destination. `modules/policy/settings.tf`
passes this platform's values.
The IDs of the referenced resources are built from the naming rules. The state of other stacks is not read.

| Value | What is passed |
|:--|:--|
| Log destination | `law-<root_id>-<region>` (created by the `management` stack) |
| Monitoring agent identity, data collection rules | `id-<root_id>-ama-<region>`, `dcr-<root_id>-<purpose>-<region>` |
| Location of the Private DNS zones | `rg-<root_id>-dns-<region>` in the connectivity subscription. IDs per zone are not passed (the policy builds them from the location) |
| DDoS protection plan | Passed only when there is a plan (`ddos_protection: network`). Without one, the policy that associates VNets is turned off |

Both the plan checks and the live specs confirm that no placeholder values remain.

### 3.4 Assigning costly policies selectively

Assignments that automatically turn on costly features for their target resources are assigned only when the toggle
is on.
The mapping is written in `gated_assignments` in `config/policy.yaml`.

| Toggle | Assignment | `free` | `production` |
|:--|:--|:--|:--|
| `ddos_protection` (when `network`) | `Enable-DDoS-VNET` | Not assigned | Assigned |
| `vm_insights` | `Deploy-VM-Monitoring`, `Deploy-VMSS-Monitoring`, `Deploy-vmHybr-Monitoring` | Not assigned | Assigned |
| `change_tracking` | `Deploy-VM-ChangeTrack`, `Deploy-VMSS-ChangeTrack`, `Deploy-vmArc-ChangeTrack` | Not assigned | Assigned |
| `vm_backup` (cannot be enabled for now) | `Deploy-VM-Backup` | Not assigned | Not assigned |
| `amba` | The assignments that create AMBA alerts (13 of `Deploy-AMBA-*`, excluding notifications and service health) | Not assigned | Assigned |
| `resource_logs_all` | `Deploy-Diag-LogsCat` (sends diagnostic logs of all categories) | Not assigned | Assigned |
| `resource_logs_all` (when off) | `Deploy-Diag-LogsAudit` (sends only the audit categories) | Assigned | Not assigned |

Diagnostic logs cost money according to the volume ingested. `free` collects only the audit categories.

`vm_backup` cannot be enabled for now. Validation of the settings refuses it, and it cannot be selected in the portal
(`x-unavailable` in `schemas/toggles.schema.json`). The vault (Recovery Services vault) that `Deploy-VM-Backup` creates
allows access from public networks and does not use customer-managed keys, so `Deny-Public-Endpoints`
(`AsrVaultDenyPublicIP`) and `Enforce-Encrypt-CMK0` (`Deny-Backup-Cmk`) deny it, and remediation fails every time
(`production`, 2026-12-20). The policy has no parameters that change the settings of the vault it creates.
For virtual machines that need backup, the users create a vault that satisfies the guardrails and configure the backup.

When a toggle is disabled, the assignments are removed, but what the policies already created remains. What remains
is handled as follows.

| Toggle | When disabled |
|:--|:--|
| `vm_insights`, `change_tracking` | The apply job of the `management` stack searches for and deletes, every time, the associations to the platform's data collection rules that the policies created on virtual machines (`uv run alzkit vm-monitoring cleanup`; the plan job shows what will be deleted, and if there is any, the apply job runs even without differences). While the associations exist, logs keep being collected. The extensions that the policies installed (such as the Azure Monitor agent) are kept. Without associations they collect nothing, and users may use them with their own data collection rules |
| `vm_backup` | The Recovery Services vaults (`RSVault-<region>-<GUID>`) and backups that the policy created are not deleted. Deleting them loses the backup data. While they remain, the portal notices say so (sent to the person responsible for the subscription; platform administrators see all of them). If they are not needed, stop the backup and then delete them in the Azure portal |
| `amba` | The apply job of the `management` stack searches for and deletes the AMBA rules ([ADR-0044](../adr/ADR-0044-amba.en.md)) |

Assignments that are in the ALZ library but not assigned on this platform are written in `removed_assignments` in
`config/policy.yaml`.
They are not assigned, regardless of the profile.

| Assignment | Why it is not assigned |
|:--|:--|
| `Deploy-MDFC-Config-H224` | It automatically sets the Defender for Cloud plans, contacts and export to the log destination on subscriptions |
| `Deploy-MDEndpoints`, `Deploy-MDEndpointsAMA`, `Deploy-MDFC-DefSQL-AMA`, `Deploy-MDFC-OssDb`, `Deploy-MDFC-SqlAtp`, `Deploy-SQL-Threat` | They automatically set Defender for Cloud protection and agents on resources. They also apply to subscriptions where the plans are not turned on |
| `Deploy-AzActivity-Log`, `Deploy-SvcHealth-BuiltIn` | They automatically set up sending the activity log and service health notifications on subscriptions. Terraform puts both in place ([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)) |
| `Deploy-AMBA-Notification` | It creates the notification target for AMBA alerts as a single destination for the whole platform. Terraform puts notification targets in place per subscription ([DES-004](DES-004-management.en.md), chapter 6) |
| `Deploy-AMBA-Res-SvcHlth` | It creates service health alerts. These overlap with the service health notifications that Terraform puts in place |

Terraform sets the Defender for Cloud plans and contacts. What is turned on in which subscription is decided by the
configuration (`defender_plans` in the profile, and the landing zone definitions), and shown in the plan
([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).
The free basic features (secure score, recommendations) are evaluated by a policy assignment
(`Deploy-MCSB2-Monitoring`).
What overlaps with the ALZ assignments and what has no meaning on this platform is exempted for the whole platform
(section 3.9).

### 3.5 Remediation identities and roles

Policy assignments that remediate (DeployIfNotExists, Modify) have a managed identity.
The roles that the policy declares as "needed for remediation" are assigned to that identity.

| Scope of the role | Stack that assigns it | Condition |
|:--|:--|:--|
| Management group | `policy-canary`, `policy` | |
| A specific resource (the log destination) | `policy` | The stack that creates the target comes before the policy stack |
| A specific resource (Private DNS zones) | `policy` | Same as above |

- Roles scoped to a specific resource are assigned only in the production hierarchy. The canary hierarchy has no
  subscriptions, and remediation does not run there. Identities in the canary hierarchy are not given permissions on
  production resources.
- Which resource groups "already exist" is written in `resource_groups_ready` in `modules/policy/settings.tf`.

- Only the roles in `config/policy-roles.yaml` can be assigned. The governance identity cannot assign any other.
  If a library update starts to need a new role, the plan checks fail. Confirm it is needed and add it to the list.
- Always write the type of the assignee (`principalType`). Without it, Azure denies the assignment (because of the
  conditions on governance).
- ALZ's own custom role definitions (Application Owners, Network Management and so on) are not created. People who
  use a vending get the built-in Owner, Contributor and Reader roles ([DES-006](DES-006-vending.en.md), chapter 5),
  and network operations in vending use a dedicated role created by bootstrap (same document, chapter 10). governance
  cannot create role definitions.

### 3.6 Enforcing the guardrails

Of the 80 assignments in the ALZ library, 28 are set to only record violations instead of denying them
(DoNotEnforce).
These are the service guardrails (the 26 `Enforce-GR-*` assignments, `Enforce-Encrypt-CMK0` and
`Enforce-Subnet-Private`), assigned to `platform` and `landingzones`. They contain about 140 deny policies and about
60 automatic remediation policies.
The remaining 52 are in effect with the library defaults.

These 28 are also enforced in both profiles ([ADR-0030](../adr/ADR-0030-service-guardrails.en.md)).
Policies themselves cost nothing, so `free` and `production` are the same (NFR-CST-07).

| | `free` | `production` |
|:--|:--|:--|
| Service guardrails (28) | Deny. For something that must be allowed, request an exemption | Same |
| Basic denials (exposed management ports, subnets without an NSG, IP forwarding, unencrypted traffic, classic resources, Key Vault basics and so on) | Deny | Same |

- When the toggle `guardrails_enforced` is set to `false`, the library defaults (record only) stay as they are.
  This toggle is for starting with recording only when introducing this into an environment that already has
  resources; it is `true` in both `free` and `production`.
- With enforcement, users have to use customer-managed keys for storage and virtual machine disks, private endpoints
  for PaaS, and higher SKUs for App Service. The cost increase is on the side of users' resources; the platform cost
  does not change.
- The messages users read when they violate a policy use the library's text. The library's text has a marker
  (`{enforcementMode}`) where the wording goes, so at assignment it is replaced with `must` for enforced assignments
  and `should` for record-only ones.
  Both the plan checks and the live specs confirm that no markers remain.
- Network guardrails that cannot be met without a platform part are turned on only when that part exists.
  "Associate VNets with a DDoS protection plan" is turned on when there is a plan.
  "Attach a route table to subnets" always denies. Vending creates a route table and attaches it to subnets even
  without a firewall, so it can be met on `free` too. When users add subnets themselves, the steps are also the same
  on `free` and `production`.
- The policy in the storage guardrails that turns on classic Defender for Storage per storage account
  (`Dine-Storage-Threat-Protection`, deprecated in Azure) is stopped. The Defender for Cloud plans are decided per
  subscription by the platform in Terraform ([ADR-0041](../adr/ADR-0041-flow-logs.en.md)).
- The resources the platform creates, and the VNets, subnets and NSGs created by vending, violate none of the 28.
  The live specs check this every time (a resource in violation would be denied the next time it is updated).
- Enforcement in a configuration with a firewall and a DDoS protection plan was also verified live on 2026-12-20.
  Vended subnets are attached to the platform's route table from the start, so they are not caught by the denial
  that requires a route table. The hub subnets are excluded with exemptions
  (`modules/policy/hub-exemptions.tf`). The sample app (virtual machines, storage and private endpoints) could also
  be created with users' permissions while enforced ([OPS-005](../operations/OPS-005-end-to-end-check.en.md)).

### 3.7 Remediation

Automatic remediation policies (DeployIfNotExists, Modify) fix only resources that are created or changed after the
assignment.
Resources that existed before the assignment (including the subscriptions themselves) are fixed by creating
remediation tasks.

`alzkit policy remediate` runs in the same job right after the apply of the `policy` stack.
It also runs on the daily scheduled run, even when there are no differences
([OPS-003](../operations/OPS-003-operations.en.md)).
Vended subscriptions are also under the production hierarchy (`corp`, `online`), so they are covered by the daily
remediation.
It does not run right after vending. Resources created by the vending stack are created after the assignments, so
automatic remediation takes effect when they are created. Anything created before the management group's
assignments reach a new subscription (up to about 30 minutes after it is moved) is fixed by the next day's
remediation.

1. Re-evaluate policies in the subscriptions under the production hierarchy
2. Count the resources that are non-compliant with automatic remediation policies, per subscription and assignment.
   Only records written by the evaluation in step 1 are counted
3. Create a remediation task for each pair, and wait until it finishes. Pairs that fix the same definition in the same
   subscription are not run at the same time; they are fixed one after the other (the definition that associates a VNet with
   the DDoS protection plan is used by two assignments. When two tasks write the same VNet at the same time, the one that
   arrives later is refused). A task that left resources unfixed is run once more, one at a time, after all the others have
   finished (a remediation task ends as "Succeeded" even when it fails for some resources, so the number of unfixed
   resources is checked as well as the state). If it still cannot fix them, the job fails for the platform subscriptions;
   for vended subscriptions it gives a warning and goes on. Something can be unfixable because of the way a team made its
   resource (another policy denies the change, there is a lock and so on), and that must not stop the platform run of the
   whole company. What stays non-compliant is shown on the policy screen of the portal.
   AMBA assignments, however, are not remediated in subscriptions that do not have the AMBA location
   (`rg-<root_id>-amba-<region>`) yet; they are left to the next run ([ADR-0044](../adr/ADR-0044-amba.en.md))

Old records are not counted in step 2 because, even after an assignment is removed or its effect is turned off, the
previous "non-compliant" records remain for about a day. Creating a remediation task for those records fails.
Re-evaluation rewrites the records of everything still being evaluated with a new time (confirmed live).

- The resource provider needed for evaluation and remediation (`Microsoft.PolicyInsights`) is registered by the
  `policy` stack in all platform subscriptions
  ([ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md)).
- It can also be run locally with the same command (`uv run alzkit policy remediate`).
- What remediation creates does not go into the Terraform state. It remains even after the platform is destroyed.
  For this reason, settings placed on the subscriptions themselves (sending the activity log, service health
  notifications, Defender for Cloud) are not left to remediation; Terraform puts them in place
  ([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)).
  Remediation creates only settings attached to users' resources (diagnostic settings, registration in Private DNS
  zones and so on).

### 3.8 Exemptions

The way to exclude part of a vended subscription from an enforced policy. They are written in the landing zone
definition (`exemptions`) and created by the vending stack. How to write them is in
[DES-006](DES-006-vending.en.md), chapter 2, and the explanation for users is in
[GUIDE-002](../guide/GUIDE-002-guardrails.en.md). There is no difference by profile.

| Item | Content |
|:--|:--|
| Request | A pull request that changes the definition. When a platform administrator approves and merges it, the vending pipeline applies only that one |
| Expiry | Optional. If written, it is in effect until the end of the expiry day (UTC). If not written, it is in effect until it is removed from the definition |
| When the expiry approaches | For those with an expiry, from 30 days before, the daily run reports them in an Issue (label `exemptions`). The person responsible for the vending (`owner`) is also told through the portal's scheduled notifications (notices, and email if turned on in the settings) ([DES-007](DES-007-portal.en.md), 9.4) |
| When the expiry has passed | It stops taking effect, and on the next run the exemption itself is also removed. The item in the definition keeps appearing in the Issue until it is extended or removed |
| Scope | The whole subscription, a resource group, or one resource |
| Target | The whole assignment, or some of the policies in it (specified by reference ID). Writing a reference ID that is not in the assignment makes the plan fail |
| Category | `waiver` (accepted knowingly), `mitigated` (met in another way) |
| Assignments that can be targeted | Those of the management group the vending is placed in and the management groups above it. Writing an assignment that does not exist makes the plan fail |

- Only the vending identity (vending) can create them. To make a management group's assignment the target of an
  exemption, permission on that assignment (`Microsoft.Authorization/policyAssignments/exempt/action`) is needed.
  vending is given, at the top-level management group, a role (`alz-policy-exemption`) that has only this operation
  and read access to assignments and initiatives.
  It cannot change the assignments or definitions themselves. Exemptions can be placed only inside vended
  subscriptions, of which vending is Owner.
- Users (owners of the subscription) cannot create exemptions from platform policies themselves
  ([ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md)). For each vending, the live specs confirm that the
  people who use it have no role on the management groups other than Reader.
- If there is an exemption that was created without going through a definition, the live specs fail
  (the exemptions from platform policies must match exactly those that are in definitions and in effect (within their
  expiry, or without one), and `ai-gateway-standard-v2`, which the platform adds when it creates the AI gateway).
  Exemptions that users create for assignments they placed in their own subscriptions belong to the users and are
  not counted.
- None are created for decommissioned vendings (`decommissioned`). The original assignments do not apply to the
  management group for decommissioned subscriptions.
- The platform subscriptions have no exemption mechanism like the landing zone definitions. The resources the
  platform creates do not violate the enforced policies (the live specs check this every time). Only exceptions with
  a reason are held by the `policy` stack, at resource group scope. Only the route table exception for the hub
  subnets is placed on the whole connectivity subscription (the table below).

| Exemption | Scope | Policy excluded | Reason |
|:--|:--|:--|:--|
| `hub-subnets-without-route-table` | The whole connectivity subscription | `Deny-Subnet-Without-Udr` in `Enforce-GR-Network0` | The hub subnets are for Azure services, and their routes are decided by the services and the platform ([DES-005](DES-005-network.en.md)). When a region is added, the `connectivity` stack creates the hub subnets before the `policy` stack runs. At resource group scope the exemption would not exist yet at that point, and the subnets would be denied. Only the `connectivity` stack and the platform administrators can create subnets in this subscription |
| `log-storage-trusted-services` | The operations log resource group | `Deny-Storage-NetworkAclsBypass` in `Enforce-GR-Storage0` | VNet flow logs cannot write without the trusted Azure services exception. Public access stays disabled and shared keys stay prohibited ([ADR-0041](../adr/ADR-0041-flow-logs.en.md)) |
| `log-archive-trusted-services` | The resource group of the log export destination | `Deny-Storage-NetworkAclsBypass` in `Enforce-GR-Storage0` | Workspace export cannot write without the trusted Azure services exception ([ADR-0042](../adr/ADR-0042-log-archive.en.md)) |

What was verified live (2026-12-18):

| What was verified | Result |
|:--|:--|
| An identity that has only Owner of the subscription creates an exemption from a management group's assignment | Refused (`LinkedAuthorizationFailed`) |
| Creating a disk without a customer-managed key (deployment pre-validation): before the exemption, right after creating it, right after deleting it | Denied, passed, denied. It takes effect immediately and reverts immediately |
| Targeting an assignment that does not exist, a reference ID that does not exist, or an assignment that does not apply to this subscription | Azure refuses (nothing is created) |
| Writing an assignment that does not exist, or a reference ID not in the assignment, in a definition and running plan | The plan fails. For a reference ID, the list of names that can be written is shown. This is found before the merge |
| Running plan again after creation | No differences |

### 3.9 Benchmark exemptions

Microsoft Cloud Security Benchmark v1 (`Deploy-ASC-Monitoring`) and v2 (`Deploy-MCSB2-Monitoring`) are assigned to
the top-level management group and become Defender for Cloud recommendations. As they are, the same violations as
the ALZ assignments show up in two places: recommendations and non-compliance. Recommendations that cannot be fixed
on this platform also keep showing.
So the following three kinds are exempted for the whole platform. The policy stack creates them
(`modules/policy/benchmark.tf`).

| Kind | Exemption name | Policies excluded | Where it is placed | Maintenance |
|:--|:--|:--|:--|:--|
| Overlaps with ALZ | `alz-overlap-v1`, `alz-overlap-v2` | The same policy definitions as the ALZ assignments. Those whose effect is set to `Disabled` in the ALZ assignment are not excluded | The management groups that have those assignments | None needed. When the library or the benchmark changes, it is recalculated at plan time |
| Excluded by platform decision | The definition name with `-v1` or `-v2` added | Written with the reason in `benchmark_exemptions` in `config/policy.yaml` | The management group written. If none is written, the top level | A pull request that changes the definition |
| Added by platform administrators | Same as above | `benchmark_exemptions` in `config/settings.yaml`. Added with the "Platform-wide exemptions" request in the portal | Same as above | Request, approval, apply |

- Policies are specified by reference ID, not the whole assignment. Excluding the whole assignment would remove all
  recommendations, so the plan checks stop it.
- Policies that are in both v1 and v2 are excluded in both. Those in only one are excluded only where they are.
  Writing a policy that is not in the new version (v2) makes the plan fail.
- The category of the overlaps with ALZ is `mitigated`. The violations appear on the portal's compliance screen as
  non-compliance with the ALZ assignments.
- Those with a toggle written are placed only when the toggle has that value. Only the exclusions by platform
  decision can have a toggle.
- The exclusions by platform decision and those added by platform administrators do not overlap in names or
  policies. Validation (`alzkit validate`) stops it.
- Platform administrators see the recommendations of all subscriptions together on the portal's
  "Recommendations (whole platform)" screen, and request platform-wide exemptions from there. The same screen shows
  the three kinds of exemptions in place, with v1 and v2 combined
  ([DES-007](DES-007-portal.en.md) 9.2). To exempt per vending, use the exemptions in the landing zone definition
  (section 3.8).

Exclusions by platform decision:

| Name | Category | Where it is placed | Reason |
|:--|:--|:--|:--|
| `defender-plans` | `waiver` | Top level | The Defender for Cloud plans are decided by the platform in Terraform (section 3.4). Plans that are not turned on are not shown as recommendations |
| `service-health-alert` | `mitigated` | Top level | Service health alerts are created by the platform in Terraform, per subscription |
| `activity-log-profile` | `mitigated` | Top level | Log profiles are a retired mechanism. The platform sends the activity log with diagnostic settings |
| `custom-roles` | `waiver` | Top level | The platform uses its own custom roles (`alz-*`) to keep permissions to a minimum |
| `legacy-solution` | `mitigated` | Top level | Security and Audit is an old Log Analytics solution. Defender for Cloud does the same work |
| `nsg-flow-logs` | `waiver` | Top level | NSG flow logs can no longer be created. VNet flow logs replace them |
| `retired-databases` | `waiver` | Top level | MySQL single server and MariaDB are retired services |
| `specified-gateway` | `waiver` | Top level | Unless the gateway to use is specified, every VNet is non-compliant. Routes are decided by AVNM |
| `classic-resources` | `mitigated` | Top level | An ALZ policy (`Deny-Classic-Resources`) does not let classic resources be created |
| `ddos-plan` | `waiver` | Top level | Only when `ddos_protection` is `none`. A DDoS Network Protection plan is not used because of its high cost |
| `service-endpoints` | `mitigated` | `platform`, `landingzones` | A guardrail (`Enforce-GR-Network0`) prohibits service endpoints |
| `vm-nsg` | `mitigated` | `identity`, `landingzones` | An ALZ policy (`Deny-Subnet-Without-Nsg`) does not let subnets without an NSG be created |
| `management-ports` | `mitigated` | `identity`, `landingzones` | An ALZ policy (`Deny-MgmtPorts-Internet`) does not let management ports be opened to the internet |
| `redis-tls` | `mitigated` | `landingzones` | An ALZ policy (`Enforce-TLS-SSL-Q225`) closes unencrypted connections to Redis |

What still needs fixing is shown, not excluded. For example: removing guest accounts, having two or more owners,
activity log alerts for specific operations (AMBA creates them only for some delete operations), VNet flow logs,
diagnostic logs of all categories (`free`), and public access to Log Analytics. The guest account recommendation is
not evaluated on `free`, but in an environment where it is evaluated it is a real finding, so it is not excluded.

Exclusions only inside a vended subscription are written in the landing zone definition by the user's request
(section 3.8).
For benchmark policies, write the policy's ID (`mcsb`), not an assignment name. They are created for both v1 and v2
together.

### 3.10 AI models

The models allowed in Foundry (Azure AI Services) in users' subscriptions are decided by the platform settings
(`ai_models` in `config/settings.yaml`) (FR-GOV-08, [ADR-0012](../adr/ADR-0012-ai-workloads.en.md)). Platform
administrators change them, with a request from "Platform settings" in the portal.

```yaml
ai_models:
  publishers: [OpenAI, Microsoft]   # All models from these publishers can be deployed
  assets:                           # Models allowed one by one, apart from the publishers (prefix match)
    - azureml://registries/azure-openai/models/gpt-5/   # Example. Not needed if OpenAI is among the publishers
```

| Item | Rule |
|:--|:--|
| Policy | The built-in "Foundry model deployments should only use approved models" (`aafe3651-…`, mode `Microsoft.CognitiveServices.Data`). The assignment is `Deny-AI-Unapproved-Model` (`landingzones`) |
| Effect | Denies deploying a model that matches neither a publisher nor a model ID. If both are empty, the assignment stays in place with its effect set to `Disabled` (so that nothing ends up denying everything) |
| Model ID | Compared by prefix match. Ending with `/` matches all versions of that model. Writing up to the version (`.../versions/<version>`) matches only that version. Without the trailing `/`, it would also match other models whose names start with the same characters, so the schema does not allow it |
| Default | `OpenAI` and `Microsoft`. Other publishers (Anthropic, Meta, Mistral AI and so on) are added after confirming the reason to use them |
| Where it does not apply | The platform (`platform`) and the portal's models (the always-on part, outside the management group hierarchy). The portal's models are pinned to a version and replaced only after evaluation ([DES-007](DES-007-portal.en.md), 9.5) |
| Location | The location of AI resources is not restricted. Some models are not available in Japanese regions. Where data is processed is decided not by the resource's location but by the deployment type (Global, DataZone, Standard). Vendings that want to keep processing inside Japan use Standard (regional) deployments |

## 4. Deploy and destroy

`landing-zone.yaml` handles the stacks in the order of `config/stacks.yaml`. The behavior for each trigger is in
[DES-001](DES-001-architecture.en.md), chapter 11, and the procedure is in
[OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md).

```mermaid
flowchart LR
  B[bootstrap<br>always-on part] --> C1
  subgraph Canary hierarchy
    C1[management-groups-canary] --> C2[policy-canary]
  end
  subgraph Production
    P1[management-groups] --> P2[log-archive] --> P3[management] --> P4[connectivity] --> P5[policy] --> P6[entra] --> P7[landing-zones<br>all vendings] --> P8[purchases]
  end
  C2 -->|passed live specs| P1
```

- For each stack, plan, plan checks, apply and live specs run. If any of them fails, the later stacks do not run.
  A change that fails in the canary hierarchy does not reach production
  ([ADR-0027](../adr/ADR-0027-canary-first.en.md)).
- What is confirmed first in the canary hierarchy is what targets management groups (the hierarchy, policies). What
  is created inside subscriptions (the log platform, the network, vending) has no canary copy. It is protected by
  the plan checks and by each stack's live specs.
- Destroy runs in reverse order. Production is destroyed, then the canary hierarchy. The always-on part and `purchases` remain. `log-archive` and `entra`
  normally remain too, and are destroyed only when "Also delete what normally stays" is chosen.
- User requests (changes to landing zone definitions) do not start this pipeline. The vending pipeline applies only
  that one ([ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md)).

- Deploy and destroy can run only from `main`.
- Destroy runs only when the confirmation input (the top-level management group ID) matches.
- Normal changes (pull requests and merges) never newly create or remove the platform.
- The administrator screens of the portal start this workflow.

## 5. Tests

The live specs are `tests/spec/test_management_groups_canary.py`, `test_policy_canary.py`,
`test_management_groups.py` and `test_policy.py`,
and the after-destroy checks are `test_destroyed.py`. What they check, and the mapping to the requirements, is in
[chapter 9 of the requirements](../requirements/REQ-001-requirements.en.md) (generated).

## 6. Still to be decided

| Item | When |
|:--|:--|
| The exemption API (2026-01-01-preview) has a field for the management mode (`exemptionManagementMode`, `Admin` or `UserSelfServe`). If nothing is specified, it becomes `Admin` (verified live). `UserSelfServe` is not used because no official explanation has been found yet. When one is published, review the scope users can create themselves | When an explanation is published |
