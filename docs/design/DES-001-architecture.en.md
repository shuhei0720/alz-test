---
id: DES-001
title: Architecture (overall design)
status: approved
updated: 2026-12-29
source_hash: "d1be0d3e95b8"
---

# Architecture (overall design)

This document sets the overall approach for meeting the [requirements](../requirements/REQ-001-requirements.en.md).
Details per stack are in the detailed design documents (DES-002 to DES-008). The reasons for decisions are in the [architecture decision records](../adr/).

## 1. Overview

```mermaid
flowchart TB
  subgraph repo["This repository"]
    config["config/ (YAML)"]
    stacks["stacks/ (Terraform)"]
    docs["docs/"]
  end

  subgraph control["Always-on part (remains when the platform is destroyed)"]
    portal["Portal / agents"]
    state["State / CI identities"]
  end

  subgraph platform["Platform (can be created and destroyed)"]
    mg["Management groups / policies"]
    mgmt["Management: log platform"]
    sec["Security: Defender for Cloud"]
    conn["Connectivity: AVNM / hub / DNS"]
  end

  subgraph lz["Vended subscriptions (one more for each request)"]
    lz1["Workload A"]
    lz2["Workload B"]
  end

  user["User"] -- "Requests, checking cost and compliance, advice" --> portal
  admin["Platform administrator"] -- "Starts deploying and destroying the platform" --> portal
  portal -- "Turns requests into pull requests / starts workflows" --> repo
  admin -- "Review and approval" --> repo
  repo -- "CI/CD (OIDC)" --> platform
  repo -- "CI/CD (OIDC)" --> lz
  portal -. "Read only" .-> platform
  portal -. "Read only" .-> lz
  conn -- "Connectivity, routes, DNS" --> lz
  mg -- "Policies" --> lz
```

The whole is divided into two parts ([ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.en.md)).

| Part | What it contains | Where it is | Lifetime |
|:--|:--|:--|:--|
| Always-on part | Portal, question agent, state, CI identities | The always-on part's subscription. Outside the management group hierarchy | Remains when the platform is destroyed |
| Platform | Management groups, policies, log platform, hub network, vending | The platform subscriptions and the vended subscriptions | Created all together and destroyed all together |

## 2. Repository layout

| Location | Content |
|:--|:--|
| `config/` | All input. `platform.yaml`, `settings.yaml`, `profiles/`, the list of stacks, the management group hierarchy, policy settings and the list of roles, log retention, the list of Private DNS zones, the models of the agents, the list of allowed deletions, landing zone definitions, team definitions |
| `schemas/` | JSON Schemas for the input and for document front matter. The portal forms are also built from them |
| `modules/config/` | Terraform module that reads the settings and builds resource names and IDs from the naming rules. Used by every stack |
| `modules/management-groups/` | A management group hierarchy. The production and canary stacks use the same module |
| `modules/policy/` | Policy definitions, assignments and role assignments. The production and canary stacks use the same module |
| `modules/subscription-settings/` | Settings per subscription (Defender for Cloud, sending the activity log, Service Health notifications, the place for AMBA alerts). Platform subscriptions and vended subscriptions use the same module |
| `modules/firewall-rules/` | Turns firewall rules into rule collection groups. The shared rules (connectivity stack) and the rules per vending (vending stack) use the same module |
| `modules/ai-service/`, `modules/data-service/`, `modules/databricks-service/` | The AI services, data services (Fabric) and Databricks created in a vending |
| `modules/encrypted-storage/`, `modules/private-endpoint/` | The storage encrypted with the organization's own key, and the private endpoints, that the services above use |
| `stacks/` | Terraform stacks. The list is in `config/stacks.yaml` |
| `lib/` | The library the `alz` provider reads. The ALZ library version, the hierarchy definition (generated from the settings), and policies specific to this platform |
| `src/alzkit/` | Python tooling. Validation of settings and documents, seeding, plan checks, pipeline helpers, clients for the live specs |
| `src/alzportal/` | The API of the self-service portal (Python). Uses `alzkit` |
| `src/alzsetup/` | The content of the initial setup started from the introduction page, and of the full cleanup (Python). Run by `setup.yaml` |
| `tests/unit/` | Unit tests that do not connect to Azure |
| `tests/plan/` | Plan checks |
| `tests/combinations/` | Tests that check combinations of landing zone definitions with Terraform plans |
| `tests/spec/` | Live specs |
| `tests/e2e/` | Browser end-to-end tests of the portal |
| `tests/agents/` | Evaluations of the agents (questions, and the conditions an answer must meet) |
| `portal/` | The screens of the self-service portal (TypeScript, React). The introduction page and the setup screens (`portal/site/`) are also here |
| `samples/` | Sample app used for the end-to-end check. Not part of the platform |
| `docs/` | Documents |
| `.github/workflows/` | Static check CI (`ci.yaml`), platform pipeline (`landing-zone.yaml`), vending pipeline (`vending.yaml`), portal pipeline (`portal.yaml`; in the template repository, it also publishes the introduction page), the initial setup and the full cleanup (`setup.yaml`), the shared part that handles one stack (`terraform.yaml`), weekly checks (`updates.yaml`), retries of failed jobs (`retry.yaml`), agent evaluations (`agents.yaml`), the sample app (`samples.yaml`) |
| `.github/actions/` | Steps shared by the workflows (setting up tools, live specs, turning results into issues) |

### Rules for keeping it simple

The repository and code are kept as simple as possible (NFR-MNT-04).

- Before adding something, check whether what already exists is enough. This applies to stacks, configuration files, settings, modules and abstractions.
- Do not build mechanisms that have no use yet.
- Do not write the same thing in two places. The exception is the naming rules (in both Terraform and Python), whose agreement is checked by tests.
- Remove what is no longer used in the same change. Remove migration code once the migration is done.
- After each large change, review whether anything can be removed.

## 3. Settings and profiles

The only inputs are the platform-wide settings, and the landing zone and team definitions. The platform-wide settings are split into two files:
what is decided at seeding (`config/platform.yaml`: tenant, subscriptions, repository, whether new subscriptions can be created), and
what is changed in operation (`config/settings.yaml`: regions, address reservations, budgets, notification recipients, scheduled notifications,
common tags, platform configuration, common firewall rules, DNS forwarding rules, platform-wide exemptions, AI models, the limits of the agents and of reservation purchases, and so on).
Only the latter can be changed through a portal request ([DES-007](DES-007-portal.en.md) 10.6).
Costly parts and optional features are toggles, and sets of values are written in profiles (`config/profiles/<name>.yaml`).
`profile` in `settings.yaml` selects the profile to use. Only the items changed from the profile are written in
`toggles` in `settings.yaml` ([ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md)).
Both can be chosen in "Platform configuration" in the portal.

Only items that cost money may have different values in `free` and `production` (NFR-CST-07).
Settings that cost nothing are the same in `free` as in `production`. `free` is a configuration for trying the same rules as `production`
without the costly parts. What costs money is written in the item definitions (the rightmost column of the table below).

<!-- generated:toggles:start -->
| Item | Key | free | production | Description | What costs money |
|:--|:--|:--|:--|:--|:--|
| Azure Firewall | `firewall` | off | on | Places Azure Firewall in the hub. When disabled, corp spokes have no outbound path to the internet. | Hourly charge of Azure Firewall and the amount of data processed |
| Azure Firewall SKU | `firewall_sku` | Standard | Premium | SKU used when firewall is enabled. Premium also does intrusion detection and prevention (deny). Basic cannot be chosen because it has no DNS proxy (used for name resolution in the spokes). Changing the SKU recreates the firewall policy for that SKU. The same run also recreates the rules of each landing zone, so the traffic those rules allow stops in the meantime (up to about 35 minutes). | The hourly charge of Azure Firewall differs by SKU |
| Azure Bastion | `bastion` | off | on | Places Azure Bastion in the hub. | Hourly charge of Azure Bastion |
| Azure Bastion SKU | `bastion_sku` | Standard | Premium | SKU used when bastion is enabled. Developer cannot be chosen because it cannot reach peered networks. | The hourly charge of Azure Bastion differs by SKU |
| DNS Private Resolver | `dns_private_resolver` | off | on | Needed for name resolution with on-premises networks, and for landing zones that use Foundry Agent Service over private networks. Used together with firewall (without the firewall, the hub is not linked to the Private DNS zones, and the VNets of the landing zones cannot use the forwarding rules). | Monthly charge per endpoint |
| ExpressRoute gateway | `expressroute_gateway` | off | on | Places an ExpressRoute gateway in the hub. Used together with firewall (traffic with on-premises goes through the firewall). | Hourly charge of the gateway |
| VPN gateway | `vpn_gateway` | off | on | Places a VPN gateway in the hub. Used together with firewall (traffic with on-premises goes through the firewall). | Hourly charge of the gateway |
| DDoS protection | `ddos_protection` | none | network | none: none / ip: per public IP / network: DDoS Network Protection plan. | Monthly charge per protected public IP, or of the plan |
| Microsoft Sentinel | `sentinel` | off | on | Enables Sentinel on the workspace in the security subscription. Entra ID logs are sent to that workspace too. | Amount of logs ingested into the workspace |
| Paid Defender for Cloud plans | `defender_plans` | resource_manager, key_vault | resource_manager, key_vault, servers_p2, storage, app_service, sql, sql_on_vm, open_source_databases, cosmos_db, containers, cspm, ai | Plans enabled by default in the platform subscriptions and in vended subscriptions. Only the plans written are enabled. The cost is charged to each subscription. To change them for one landing zone, write them in its landing zone definition. | Per plan, the number of subscriptions or resources |
| Log replication to another region | `log_replication` | off | off | Replicates the Log Analytics workspace to the other region. Cannot be used together with VM Insights or Container Insights. | Amount of logs replicated |
| Log export to immutable storage | `log_immutable_export` | off | on | Exports audit logs (the tables kept long term) to storage where no one can delete them, in addition to the long-term retention of the tables. The retention setting of the export destination is locked when this is enabled (cannot be undone). | Amount of logs exported, and the storage charge |
| All resource diagnostic logs | `resource_logs_all` | off | on | Enabled: policies automatically collect diagnostic logs of all categories. Disabled: only the audit categories are collected. Log ingestion costs money. | Amount of logs ingested |
| Azure Monitor Baseline Alerts | `amba` | off | on | Policies automatically create the alerts that Microsoft recommends (AMBA) for resources in the platform subscriptions and in vended subscriptions. Notifications go to the same recipients as service health notifications (the platform contacts for platform subscriptions, the owner for landing zones). | Monthly charge of the alert rules (per monitored time series for metric alerts, by evaluation frequency for log search alerts) |
| Traffic Analytics | `traffic_analytics` | off | on | Analyzes VNet flow logs with Traffic Analytics. | Amount of flow logs analyzed |
| VM Insights | `vm_insights` | off | on | Policies automatically collect performance and dependency data of virtual machines. Log ingestion costs money. When disabled, the deployment deletes the data collection rule associations that the policies made (the virtual machine extensions are kept). | Amount of logs ingested |
| Change tracking and inventory | `change_tracking` | off | on | Policies automatically collect the configuration change history of virtual machines. Log ingestion costs money. When disabled, the deployment deletes the data collection rule associations that the policies made (the virtual machine extensions are kept). | Amount of logs ingested |
| Automatic backup of virtual machines | `vm_backup` | off | off | Policies automatically configure backup for virtual machines that have none. Backup costs money. When disabled, the Recovery Services vaults and backups that the policy made are not deleted (deleting them loses the data). While they remain, the notices of their subscription say so. It cannot be enabled for now. The guardrails of this platform (no access from public networks, and encryption with customer-managed keys) deny the backup vault (Recovery Services vault) that the policy creates. For virtual machines that need backup, the users create a vault that satisfies the guardrails and configure the backup. | Number of protected virtual machines, and the backup storage charge |
| Enforcement of service guardrails | `guardrails_enforced` | on | on | Changes the guardrails that the ALZ library assigns to only record violations (Enforce-GR-*, Enforce-Encrypt-CMK0, Enforce-Subnet-Private) so that they deny violations. When disabled, the library default (record only) is kept. This toggle lets you start with recording only when you bring the platform into an environment that already has resources. | none |
<!-- generated:toggles:end -->

This resolution is implemented in both Terraform (`modules/config`) and Python (`alzkit.config`).
Terraform is used for deployment, and Python for validation, tests and the portal.
The item definitions are kept only in `schemas/toggles.schema.json`, and both read from there.
`tests/unit/test_terraform_parity.py` confirms that the results agree.

## 4. Stacks and state

State is separated per stack, so that a failure or mistaken operation in one stack does not affect the other stacks.

| Stack | Part | Content | Apply identity |
|:--|:--|:--|:--|
| `bootstrap` | Always-on part | Where each stack's state is kept, CI identities and their federation, custom roles, role assignments, the budget of the always-on part | bootstrap |
| `portal` | Always-on part (portal) | The portal (the Container App and the sign-in settings), the job of the scheduled notifications, the email sending service, the models and content filters of the agents. Handled by the portal pipeline | portal |
| `management-groups-canary` | Platform (canary) | The canary hierarchy. Same structure as production, with no subscriptions placed in it | bootstrap |
| `policy-canary` | Platform (canary) | Applies the ALZ policies to the canary hierarchy | governance |
| `management-groups` | Platform | The hierarchy below the top management group, and the placement of the platform subscriptions | bootstrap |
| `log-archive` | Platform | The immutable destination (storage) for exporting audit logs. Audit logs cannot be created again later, so it normally stays when the platform is destroyed ([ADR-0042](../adr/ADR-0042-log-archive.en.md)) | management |
| `management` | Platform | The operations log workspace, data collection rules, the identity for the Azure Monitor agent, notifications to platform administrators, budgets, diagnostic settings of the management groups, Defender for Cloud settings of the management and security subscriptions | management |
| `connectivity` | Platform | AVNM (IPAM pools, connectivity and security admin configurations), hub VNets, Private DNS zones, Defender for Cloud settings of the connectivity subscription. In `production`, also Azure Firewall, the routing configuration, Bastion, gateways, DNS Private Resolver and the DDoS protection plan | connectivity |
| `policy` | Platform | Applies the policies verified in the canary hierarchy to the production hierarchy. Role assignments for the remediation identities. Running remediation tasks | governance |
| `entra` | Platform | Teams (Entra ID security groups) and app registrations. Destroying them would lose members and role assignments, so it normally stays when the platform is destroyed ([DES-008](DES-008-teams.en.md)) | directory |
| `landing-zones` | Platform | Vending. One state per vending. Also configures Defender for Cloud in the vended subscriptions | vending |
| `purchases` | Platform | Reservation purchases. One state per vending that has purchases. Reservations cannot be cancelled, so it is not destroyed when the platform is destroyed | purchasing |

The storage for state, the first identities, and the top management group (where the platform lives) are created not by a stack but by seeding
(a process a person runs once). The list of stacks is in `config/stacks.yaml`. They are deployed from the top and destroyed from the bottom
(`purchases`, which holds reservations that cannot be undone, is not destroyed. `log-archive`, which holds the audit logs, and `entra`, which holds the teams, are destroyed only when "Also delete what normally stays" is chosen).
For each stack, the resource types it may handle and the resource providers it registers are written in the same file.
If a plan contains anything else, the check fails. Details are in [DES-002](DES-002-control-plane.en.md).

There are two stages. The canary hierarchy (management groups → policies) goes first, and only after its live specs pass does the change
move on to production (management groups → platform resources → policies → vending). A change that fails in the canary does not reach production
([ADR-0027](../adr/ADR-0027-canary-first.en.md)).

Within production, policies come after the platform resources. Policies refer to platform resources
(the log destination, Private DNS zones) and protect them from deletion. The order is such that the resources exist first and the policies are removed first
([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).

Values are passed between stacks in the following two ways. The state of other stacks is not read.

- Resource IDs built from the naming rules
- Reading the live environment (values decided at run time, such as the ranges of the hub VNets and the addresses IPAM allocated)

## 5. Identities and permissions

| Identity | Where it is used | Summary of permissions |
|:--|:--|:--|
| plan | Plans of all stacks (pull requests), live specs | Reader on the tenant root management group and on the Entra ID diagnostic settings, and reading state. Does not take state locks |
| bootstrap | Apply of `bootstrap`, `management-groups-canary` and `management-groups` | Creating identities and the places for state in the always-on part, creating role assignments, creating the management group hierarchy and placing subscriptions. Equivalent to Owner on the top management group of the platform |
| portal | Apply of `portal` | Managing Container Apps, jobs and the email sending service in the portal resource group of the always-on part's subscription, placing and evaluating the models of the agents, and writing to the place for releases |
| governance | Apply of `policy-canary` and `policy` | Policy definitions and assignments, role assignments to policy managed identities (assignees and roles restricted by conditions). Cannot create management groups |
| management | Apply of `management` | Owner of the management and security subscriptions, budgets of the platform subscriptions, diagnostic settings of the management groups and Entra ID |
| connectivity | Apply of `connectivity` | Owner of the connectivity subscription |
| vending | Apply of `landing-zones` | Creating subscriptions and placing them in management groups, initial configuration of vended subscriptions (Owner inside them), connecting vended VNets to the shared network |
| purchasing | Apply of `purchases` | Purchasing reservations. Only Reservation Purchaser on the subscriptions of vendings that have purchases (assigned by the vending stack) |
| directory | Apply of `entra` | Creating team groups and app registrations (Microsoft Graph). It can change only what it created. In Azure, it only reads, apart from its own state |

- No identity holds a secret. They authenticate with GitHub Actions OIDC.
- The identity the running portal uses to read Azure (`id-<root_id>-portal`) is kept separate from the CI identities.
  It cannot be used from GitHub Actions. It is Reader on the top management group of the platform and cannot change anything in the platform or the vendings.
  In Entra ID, it can only create accounts, and add and remove members of the groups it owns (teams)
  ([DES-007](DES-007-portal.en.md) chapter 3, [DES-008](DES-008-teams.en.md)).
- The federation of each apply identity is tied to a GitHub environment dedicated to that identity. Apply runs only from `main`.
  If approvers are set on the environment, it stops for approval before apply ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
- The only thing people do is seeding (in the setup screens started from the public introduction page, or with a command; [ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)).
  It creates, once, the storage for state, the identities that need permissions only a tenant administrator can grant (plan, bootstrap, directory, management, vending)
  and their federation, the portal identity, role assignments, and Microsoft Graph permissions. After that, the pipeline applies the `bootstrap` stack.
- The workflows read the client IDs of the identities other than plan from Azure on every run. They are not written in configuration files.
- Identities that can create role assignments are a path for privilege escalation. Besides bootstrap and governance, management, connectivity and
  vending can also create them, because they are Owner of the subscriptions they handle (only inside those subscriptions).
  For governance, assignees and roles are narrowed with conditions. Bootstrap needs unconditioned permissions to move subscriptions,
  so its scope is limited to the top management group of the platform, and the stacks it handles are kept small
  ([ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md), "Remaining risks" in [DES-002](DES-002-control-plane.en.md)).

## 6. Network

| Item | Approach |
|:--|:--|
| Topology | Hub and spoke, with a hub VNet per region. Azure Virtual WAN is not used |
| Address management | AVNM IPAM. The pools are a two-level hierarchy of region and purpose. Only the range per region is written in the settings; VNets are allocated automatically by size |
| Hub-spoke connectivity | AVNM connectivity configuration. Vending puts spokes into network groups |
| Routes | When there is a firewall, the AVNM routing configuration points the default route of the spokes to the firewall. The IP of the firewall is derived from the range of the hub with a fixed formula |
| GatewaySubnet routes | `connectivity` attaches a route table to the GatewaySubnet, and vending adds routes with the exact prefix of each spoke, from the IPAM allocation results |
| Organization-wide denies | AVNM security admin rules |
| Firewall | Zone-redundant, management NIC, DNS proxy. The policy is per region, created from the same definition. Rules only allow. Common rules are written in the platform settings, and rules per vending in the landing zone definition (a request to open access) |
| Name resolution | One set of zones for Private Link. If there is a firewall, the zones are linked to the hub, and the DNS of the spokes points to the DNS proxy of the firewall. If not, the zones are linked to the spokes. VNets for AI workloads keep the Azure default DNS and have the zones linked to them, even if there is a firewall. Fallback to the internet is enabled on the links |
| Spoke boundary | The platform owns the VNet itself, DNS, connectivity, routes and admin rules. Whether subnets are managed by the platform or by the user is chosen per vending |
| Flow logs | VNet flow logs are collected for every VNet (regardless of profile). They are written to storage per region, in the operations log resource group. In `production` they are analyzed with Traffic Analytics ([ADR-0041](../adr/ADR-0041-flow-logs.en.md)) |

In Japan East, new deployments of Azure Firewall that name zones are refused. This platform does not write zones and lets Azure choose them, so the firewall can be created
([DES-005](DES-005-network.en.md) 8.2). In configurations without a firewall, `corp` spokes are a closed network
with no exit to the internet. Details are in [DES-005](DES-005-network.en.md).

## 7. Management, monitoring and security

| Item | Approach |
|:--|:--|
| Workspaces | One for operations logs (management subscription). One for Sentinel (security subscription; when `sentinel` is on. [ADR-0040](../adr/ADR-0040-sentinel.en.md)) |
| Logs collected | The activity log is collected from every subscription (ingestion is free; Terraform places the setting that sends it). For resource diagnostic logs, only the audit category is the default |
| Log volume | Analytics retention is 30 days. No daily ingestion cap is set (when reached, logs are lost). Cost increases are noticed through budget notifications ([DES-004](DES-004-management.en.md)) |
| Long-term retention | Total retention period of the tables. Export to immutable storage is a toggle |
| Alerts | Service Health notifications (Terraform places them in each subscription; those for vended subscriptions reach their owner. [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)) and budget notifications. Recipients are `contacts` in `settings.yaml`. In `production` (toggle `amba`), AMBA (Microsoft's recommended alerts) also reach the same recipients as the Service Health notifications ([ADR-0044](../adr/ADR-0044-amba.en.md)) |
| Logs of management groups and Entra ID | The records of operations on management groups are sent to the operations log workspace with diagnostic settings. Entra ID audit logs and sign-in logs are sent with the tenant-wide diagnostic setting and kept for 365 days. The `management` stack places that setting; seeding grants the permission for it ([DES-004](DES-004-management.en.md)) |
| Defender for Cloud | The free foundational features (assessment against the benchmark, recommendations, secure score) are used in every subscription. The paid plans and notification recipients are set by Terraform, not by policy. The plans enabled by default are a toggle (`free` has only what is needed, `production` has all). Changes per vending and exemptions are managed with requests and pull requests ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)) |
| Budgets | Budgets are set on the platform subscriptions and the always-on part's subscription, with notifications of expected overruns ([DES-004](DES-004-management.en.md)) |
| Platform PaaS | Storage has public access closed. The log workspaces receive on public endpoints and are protected with Entra ID authentication and permissions ([DES-004](DES-004-management.en.md)) |
| Always-on part PaaS | Not connected to the platform network, so used with public endpoints. Shared keys are disabled, and only Entra ID authentication and managed identities are allowed |

## 8. Governance

- The management group hierarchy and policies are read with the data sources of the `alz` provider, with the ALZ library version pinned, and applied with `azapi`.
- The hierarchy is written in `config/management-groups.yaml`. The canary hierarchy is created from the same definition.
- Changes to the hierarchy and policies are deployed to the canary hierarchy first, and to production only after the live specs pass.
- Assignments that automatically enable costly features are assigned only when the toggle is on (`config/policy.yaml`).
- Resources in the platform subscriptions without the common tag `deployed_by` are detected.
- Details are in [DES-003](DES-003-governance.en.md).
- An expiry date on an exemption is optional. For those with one, CI warns 30 days before the expiry and removes them after it.
- AI workloads are placed in the existing hierarchy. Guardrails for AI services are enabled, and the allowed models are decided in the settings.
  The location of resources is not restricted.

## 9. Vending

Each vending is defined in one YAML file in `config/landing-zones/`, and state is also separated per vending.
There is one stack, run once per vending ([ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md)).

What it configures: the subscription (newly created or existing), placement in a management group, role assignments to the people who use it,
the budget, resource provider registration, and the VNet (allocated from IPAM, membership in network groups, links to Private DNS zones).
After creation, the user may change what is inside the VNet.

- Decommissioning adds one line to the definition and moves the subscription to the decommissioned management group. Resources are not deleted.
- Cancelling writes `removed: true` in the definition. What was created is deleted, and the subscription remains.
- Reservation (reserved instance) purchases are also written in the definition. The `purchases` stack buys them after approval. What was bought cannot be changed,
  and the total of new purchases has a limit ([ADR-0037](../adr/ADR-0037-reservation-purchases.en.md)).
- Firewall rules (IP groups and the rule collection per vending), VNets for AI workloads, and projects for agents
  (an identity with only Reader on the subscription), the AI services, data services and Databricks, custom Private DNS zones, and policy exemptions
  are also created from the same definition (chapters 5 and 7 of [DES-006](DES-006-vending.en.md)).
- The people who use it are written as teams or Entra ID object IDs. Teams are created as security groups by the `entra` stack from the definitions in `config/teams/`,
  and their members are changed by the team administrators. Team app registrations are also created from the same definitions
  ([ADR-0038](../adr/ADR-0038-teams-in-entra.en.md), [DES-008](DES-008-teams.en.md)).

Details are in [DES-006](DES-006-vending.en.md), and the procedure in [OPS-004](../operations/OPS-004-vending.en.md).

## 10. Portal and agents

Details are in [DES-007](DES-007-portal.en.md). Only how it relates to the platform is written here.

### 10.1 Request flow

```mermaid
sequenceDiagram
  actor U as User
  participant P as Portal
  participant G as GitHub
  actor A as Platform administrator
  participant Z as Azure

  U->>P: Request (the form is generated from JSON Schema)
  P->>P: Validates as CI does, and saves
  P->>G: Turns the change of configuration files into a pull request
  G->>G: Checks, plan
  A->>P: Approve (or reject)
  P->>G: Merges the pull request (closes it when rejected)
  G->>Z: Apply, live specs
  P->>U: Shows progress (decided from the state in GitHub)
```

- The portal has no permission to change the Azure resources of the platform and the vendings. Requests that change them always become a pull request and go through
  the path of checks, approval and apply ([ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md)). Only requests to create an account
  are not made into a pull request, so that names do not appear in the repository; the portal creates the account after approval ([DES-008](DES-008-teams.en.md)).
- The portal (a GitHub App) both creates the pull requests and merges approved ones. Pull requests from the portal can change only `config/landing-zones/`,
  `config/teams/` and `config/settings.yaml`, and CI checks this.
- The requester's name, the reason, and the text of questions are kept in the portal database. A pull request shows only the request number and the technical difference.

### 10.2 Authentication

| Path | Method |
|:--|:--|
| User → portal | Entra ID sign-in. One app registration, no secret |
| Portal → reading Azure, database, Foundry | The portal's managed identity |
| Agent → ARM MCP server | The managed identity of the Foundry project |
| GitHub Actions → Azure | OIDC (only `setup.yaml`, for the initial setup and the cleanup, uses the sign-in of the person who runs it) |
| Portal → GitHub | GitHub App. The key is kept in Key Vault, and the portal asks for signatures with its managed identity |

Whether someone is a platform administrator is decided by an app role of the app registration. Which subscriptions they can see and submit requests for is decided by
Azure role assignments ([ADR-0031](../adr/ADR-0031-portal-on-container-apps.en.md)).

### 10.3 What agents can read

| Target | User | Platform administrator | How it is enforced |
|:--|:--|:--|:--|
| Documents of this repository | Can read | Can read | Tools that the portal runs |
| Platform configuration | Can read | Can read | Tools that the portal runs (built from the settings; only what everyone may read) |
| Contents of the platform logs | Cannot read | Can read | Tools that the portal runs (given only to platform administrators) |
| Resources in the platform subscriptions (including the security subscription) | Cannot read | Can read | Roles given to the managed identity of the Foundry project (not given to identities for users) |
| Resources in vended subscriptions | Only the ones the user has permissions on | All | Same as above (a separate project per subscription) |
| History of requests and questions | Only the user's own | All | The portal filters with the user's permissions before returning |
| Information on the portal screens (state, cost, landing zone definitions, ledgers, notices, IP address allocations) | Only for the subscriptions the user has permissions on | All (also the platform settings and platform-wide recommendations) | Same as above (the code that builds the screens is used as it is) |

The ARM MCP server can authenticate only with the managed identity of a Foundry project,
so the only way to change what can be read per user is to separate identities.
Each vending creates a Foundry project for its subscription,
and its managed identity is given only Reader on that subscription. The platform configuration is given by the portal's tools.
The portal connects only to the projects of subscriptions the user has permissions on.

The built-in Reader role can also search the logs of workspaces. The logs inside a subscription belong to its team, so they may be read.
So that the platform logs cannot be read, identities for users are given no role on the platform subscriptions
([ADR-0011](../adr/ADR-0011-agent-read-scope.en.md)).

### 10.4 Administrator screens

Only platform administrators can use them. They start deploying and destroying the whole platform, and show the progress and result per stack.

```mermaid
sequenceDiagram
  actor A as Platform administrator
  participant P as Portal
  participant G as GitHub Actions
  participant Z as Azure

  A->>P: Deploy (or destroy; destroy requires typing a confirmation)
  P->>G: Starts the workflow
  G->>G: Plan per stack
  G-->>P: Progress (the portal goes to read it)
  A->>G: Environment approval (when approvers are set)
  G->>Z: Apply in dependency order (reverse order for destroy)
  G->>Z: Live specs
  G-->>P: Result
```

- The portal only starts workflows and reads their run status. GitHub Actions changes Azure.
- If approvers are set on the GitHub environment, apply and destroy stop for their approval (this setting is optional; [OPS-001](../operations/OPS-001-initial-setup.en.md)).
  What can be done if the portal is taken over is collected in 10.5 of [DES-007](DES-007-portal.en.md).
- While there is no platform, the portal shows "Not deployed" and stops accepting requests. Reading documents and past records still works (10.8).
- Destroying does not delete vended subscriptions, or the resources that users created in other resource groups. It removes only what the platform created.
  The network resource groups of the vended subscriptions are created by the platform, so they are deleted with what users placed in them (the destroy confirmation lists those).
- The platform settings (what is in `config/settings.yaml`: regions, which parts are present and their SKUs, notification recipients,
  budgets and so on) are also chosen on these screens.
  The forms are generated from `schemas/`, and the choices become a pull request as a change to `config/settings.yaml` (the same path as requests).
- Platform administrators complete their everyday operations on these screens (FR-PRT-26). Only the very first initial setup
  ([ADR-0025](../adr/ADR-0025-one-repository-per-platform.en.md)) and what is written in [OPS-003](../operations/OPS-003-operations.en.md) remain outside the portal.

### 10.5 Cost and compliance dashboards

Users can see the following about their own subscriptions in one place
([ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md)).

| Screen | Content | Read from |
|:--|:--|:--|
| Cost | Trend over a period, breakdown by service, resource group, resource and tag, comparison with the previous month, comparison with the budget, forecast for the end of the month, allocated platform cost | Cost Management |
| Security | Secure score, recommendations (severity, affected resources, remediation steps, contribution to the score) | Azure Resource Graph |
| Compliance | Policy non-compliance (assignment, affected resources, reason, how to fix), status and expiry of exemptions | Azure Resource Graph |
| Recommendations | Azure Advisor recommendations (cost, reliability, performance, operations, security) and remediation steps | Azure Resource Graph |

- The portal's managed identity reads them. Its permissions are Reader on the top management group and reading costs of the always-on part's subscription
  ([DES-002](DES-002-control-plane.en.md) chapter 4).
- Costs are read in the background and reused for 6 hours. Recommendations and non-compliance are kept for 10 minutes. How they are read is in [DES-007](DES-007-portal.en.md) 9.2.
- The score trend is drawn from the scores written by the scheduled notification runs (Azure does not return past scores).
- Users are shown only the subscriptions they have a role on. Platform administrators can see everything.
- From a compliance item, the user can go on to an exemption request. Agents are asked on the advice screen ([DES-007](DES-007-portal.en.md) 9.5).

Platform costs are allocated in proportion to the users' costs ([ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md)).

### 10.6 Scheduled notifications

At the configured frequency (weekly or daily), high-risk items are grouped per subscription and shown in "Notices" in the portal
([ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md)).
The targets are unresolved Defender for Cloud recommendations with "High" severity, and non-compliance with policies marked "important" in the settings.
Items that increased since the last time are marked. If turned on in the settings, the same content is also sent by email to the people responsible for the subscription.
Sending uses Azure Communication Services (an Azure managed domain), authenticated with the portal's managed identity.
It is run by a scheduled job in the same environment as the portal. How it is built is in [DES-007](DES-007-portal.en.md) 9.4.

### 10.7 Architecture diagram

The portal shows the actual configuration in Azure as a diagram ([ADR-0020](../adr/ADR-0020-live-architecture-diagram.en.md)).
The diagram is drawn every time from the live environment. It is not a diagram drawn by a person.
How the screens and the API are built is in [DES-007](DES-007-portal.en.md) 9.1.

| View | What is drawn |
|:--|:--|
| Hierarchy | Management groups, subscriptions, the number of assigned policies, vended subscriptions |
| Network | Hubs per region, spokes, connections to the hub, DNS, address spaces |
| Stacks | Stacks and their deployment order, and the elements each creates |

Each element shows its state. When several apply, the one higher in the table is shown.

| State | How it is decided |
|:--|:--|
| Destroying | A destroy of the platform is running in the stack that creates the element |
| Deploying | An apply is running in the stack that creates the element |
| Failed | The last run of the stack that creates the element failed, or the provisioning state of the resource is failed |
| Drifted | The last drift check of the stack that creates the element found a mismatch with the settings, and it has not been applied yet |
| Healthy | It exists in the live environment and none of the above apply |
| Not deployed | It is in the settings but not in the live environment |

```mermaid
flowchart LR
  ARG[Azure Resource Graph<br>actual configuration] --> P[Portal]
  GH[GitHub Actions<br>run status and drift check results] --> P
  CFG[Repository settings<br>intended configuration] --> P
  P --> D[Architecture diagram<br>elements and states]
  D --> I[Element information<br>addresses, connections, owner, requests]
```

- The configuration is read by the portal's managed identity with Azure Resource Graph. There is no extra cost.
- While the screen is open, the portal asks GitHub for the run status and updates it. The user does not have to refresh.
- Run status and drift are read at the granularity of stacks. The drift check job records only that it found drift in a deployed environment.
  Which resources drifted is checked in the run log.
- Which stack an element belongs to is decided by rules per type. Names and IDs follow from the settings and the naming rules.
- Selecting an element shows its state and the reason, address space and connections, owner, budget, and the number of assigned policies. The user can go on to a request.
  For subscriptions, it also shows cost, secure score, and the numbers of non-compliance items and recommendations, and the user can go on to the detailed screens.
- Zooming, searching and filtering by state are possible. States are shown with color, symbol and text.
  The same content is also shown as a table (so that it can be used with a keyboard and a screen reader).
- What is shown is the shared part of the platform and the subscriptions the user has a role on. Platform administrators can see everything.
- When there is no platform, what is in the settings is drawn as "Not deployed". When a deployment starts, the states change in order.

### 10.8 Behavior without the platform, and cost

The portal is in the always-on part and works even when the platform is not deployed (FR-PRT-11).

| Feature | While there is no platform |
|:--|:--|
| Sign-in, reading documents, records of past requests | Available |
| Administrator screens (deploying the platform, showing progress) | Available |
| Architecture diagram | Draws what is in the settings as "Not deployed" |
| Requests | Stops accepting them and shows that there is no platform. Questions and requests that change the platform settings (including address reservations) can still be submitted (decide first, then deploy) |
| Cost and compliance views, IP address management, scheduled notifications, questions to agents | Shows that there is no platform. The agents still answer questions about documents |

Whether the platform exists is decided by reading Azure (whether there is a hierarchy below the top management group). Whether it is being deployed or destroyed is read
from the pipeline runs.
The portal depends neither on the platform network nor on platform resources (such as the log destination).

The portal does not use parts with fixed costs (NFR-CST-05, [ADR-0018](../adr/ADR-0018-cost-efficiency.en.md)).
It is built from consumption-billed parts that scale down to 0 when there is no access, and from free tiers.
The parts used and the cost while there is no use are in [DES-007](DES-007-portal.en.md).

### 10.9 IP address management

The only address ledger is AVNM IPAM. The portal has no ledger of its own, and reads IPAM every time it shows addresses (FR-PRT-28).

- What is shown: the pool hierarchy (region, purpose), the usage and free space per pool,
  allocated VNets (subscription, address range), and reserved ranges.
- The request forms for vending a VNet and enlarging it show, for the target pool, the size that can be vended now (the largest free block).
  Sizes that do not fit are refused at submission. Users do not choose the address range itself. IPAM allocates it at apply.
- Reserving and releasing ranges used outside Azure (on-premises and so on) is done through requests.
  Reservations are written in a configuration file (`reservations` in `config/settings.yaml`), and the platform pipeline creates them as static IPAM allocations.
- The portal only reads IPAM and does not change it (FR-PRT-13). The portal identity has only the operations to read usage and allocations
  ([DES-007](DES-007-portal.en.md) 9.3).
- Users are shown the overall usage and the allocations of their own subscriptions; platform administrators are shown everything.

## 11. CI/CD and tests

Pipelines are split into two by whose change it is ([ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md)).

| | Platform pipeline (`landing-zone.yaml`) | Vending pipeline (`vending.yaml`) |
|:--|:--|:--|
| Whose change | Platform administrators | User requests |
| What starts it | Changes to the code and settings of the platform (except landing zone and team definitions, the portal, and documents), daily, manual (deploy, destroy) | Changes to landing zone definitions (`config/landing-zones/`) and team definitions (`config/teams/`) |
| What it runs | Always-on part → canary hierarchy → production platform → all vendings → reservation purchases | Only the vendings whose definitions changed (preceded by the team stack if team definitions changed, and followed by reservation purchases, if any) |
| State | Per stack | Per vending |

A request does not start the platform pipeline. The vending pipeline waits for neither the platform pipeline nor other requests.

| Stage | Content | Trigger |
|:--|:--|:--|
| Static checks | Formatting, syntax, lint, validation of settings and documents, checks on workflows | Pull requests, push to `main` |
| Unit tests | `tests/unit` (pytest) | Same as above |
| Plan and checks | Creates a plan and checks it with `tests/plan` (pytest). Stops deletion or recreation of protected resources. On request pull requests, only the vendings whose definitions changed | Pull requests |
| Apply (platform) | Applies to the always-on part. If the platform is deployed, also applies to all platform stacks (after approval, if approvers are set on the environment). Newly added stacks are also deployed here. If the platform is not deployed, it only plans. The canary hierarchy goes first, and if it fails there, production does not change | After a merge to `main` (other than landing zone definitions) |
| Apply (vending) | If the platform is deployed, applies only to the vendings whose definitions changed. For cancelled vendings, deletes what was created | After a merge to `main` (landing zone definitions) |
| Live specs | `tests/spec` (pytest). Reads Azure Resource Manager directly | After apply, daily |
| Drift detection | Creates a plan per stack. If there is drift, puts it back to the settings with apply and reports it in an issue | Daily |
| Remediation | Fixes non-compliance of auto-remediating policies with remediation tasks | After the apply of `policy`, daily |
| Update check | Compares the versions of tools, libraries and Azure APIs with the latest. Also looks at the planned retirement of the agents' models and at English documents that are out of date. If there is a difference, reports it in a pull request (Dependabot) or an issue | Weekly |
| Deploying the whole platform | Plan, apply and live specs in the order: always-on part, canary hierarchy, production, all vendings | Manual (GitHub, the administrator screens of the portal) |
| Destroying the whole platform | Destroys all vendings and then the platform stacks (the reverse of the deployment order), and checks that nothing remains. Requires typing a confirmation. The always-on part is kept | Manual (same as above) |

A change to the platform is complete when its live specs have been written first, it has been implemented, and the tests have been confirmed to pass in the live environment.
What runs regularly, and the work left to people, is collected in [OPS-003](../operations/OPS-003-operations.en.md).

Pull request plans are created with the plan identity. The apply job recreates the plan with the apply identity,
puts it through the same checks, and then applies that plan. Changes that have not passed the checks are not applied (only the creation of a new subscription
and the preparation of Databricks are applied first; chapter 6 of [DES-002](DES-002-control-plane.en.md)).
Plan files are not saved as artifacts (in a public repository, anyone could download them).

## 12. Documents

The kinds of documents, where they are kept, and the rules for managing them are in [docs/README.en.md](../README.en.md).

## 13. Current state

What was verified in the live environment is in "Status" in the [README](../../README.md).
