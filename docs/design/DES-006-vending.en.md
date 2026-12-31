---
id: DES-006
title: Detailed design (vending)
status: approved
updated: 2026-12-31
source_hash: "40634ed5337d"
---

# Detailed design (vending)

The design of the subscriptions handed to users and their initial configuration (placement, people who use them,
budget, network).
The `landing-zones` stack creates them, running once per vending. The overall approach is in
[DES-001](DES-001-architecture.en.md),
identities and permissions are in [DES-002](DES-002-control-plane.en.md), and the shared parts of the network are in
[DES-005](DES-005-network.en.md).

What is added in a configuration with a firewall (`production`) is in 7.1, and VNets for AI workloads (FR-VND-06)
are in 7.2.

## 1. Structure

```mermaid
flowchart LR
  FILE[config/landing-zones/<br>sales-portal.yaml] --> RUN[landing-zones stack<br>once per vending]
  RUN --> STATE[(state<br>sales-portal.tfstate)]
  RUN --> SUB
  subgraph SUB[Vended subscription]
    direction TB
    MG[Placement in a management group]
    RBAC[Role assignments for the people who use it]
    BUDGET[Budget and notifications]
    RP[Resource provider registration]
    DFC[Defender for Cloud<br>plans and contacts]
    LOG[Sending the activity log,<br>service health notifications]
    VNET[VNet, subnets, NSG]
  end
  VNET -. assigns addresses .-> POOL[Pool for vending]
  VNET -. member of .-> NG[Network group<br>corp / online]
  VNET -. link .-> DNS[Private DNS zones]
  subgraph CONN[Connectivity subscription]
    POOL
    NG
    DNS
  end
```

| Item | Name | Where it is |
|:--|:--|:--|
| Definition | `config/landing-zones/<name>.yaml` | Repository |
| State | `<name>.tfstate` | `tfstate-landing-zones` in the state storage |
| Subscription (when newly created) | `<root_id>-<name>` | Billing scope (chosen in the initial setup and kept in Azure; chapter 4) |
| Budget | `budget-<name>` | The vended subscription |
| Resource group (network) | `rg-<name>-network-<region short name>` | Same as above |
| VNet | `vnet-<name>-<short name>` | The resource group above |
| Network security group | `nsg-<name>-<short name>` | Same as above. One is created per VNet (chapter 7) |
| Route table | `rt-<name>-<short name>` | Same as above. Created regardless of the profile (chapter 7) |
| Network group membership | `<name>-<short name>` | `ng-<root_id>-corp-<short name>` or `ng-<root_id>-online-<short name>` |
| Link to Private DNS zones | `<name>-<short name>` | Per zone. For `corp` in a configuration without a firewall, and for VNets for AI workloads |

The names follow from the name of the vending (the file name): 3 to 30 characters (lowercase letters, digits,
hyphens), starting with a lowercase letter.

## 2. Definition

One file is one vending. The schema is `schemas/landing-zone.schema.json`.

```yaml
display_name: 営業ポータル
owner: owner@example.com # Person responsible. Receives budget notifications
management_group: corp # corp, online, sandbox
subscription_id: 00000000-0000-0000-0000-000000000000 # Only when using an existing one. If omitted, a new one is created
workload: Production # Only when creating a new one. Production or DevTest (dev/test pricing)
budget: 3000 # Monthly budget (billing currency)
defender_plans: [resource_manager, key_vault, storage] # Optional. If omitted, the same as the overall default
access:
  - team: sales-portal # A team (config/teams/). The team administrators change its members
    role: owner # owner, contributor, reader
  - application: sales-portal/web # Or a team's app (<team>/<app>). Used for deployments from GitHub Actions and so on
    role: contributor
  - principal_id: 00000000-0000-0000-0000-000000000000 # Or an Entra ID object ID
    principal_type: User # Group, User, ServicePrincipal
    role: reader
networks: # Optional
  japaneast:
    size: 24 # VNet size (prefix length)
    subnets: # Optional
      - name: snet-app
        size: 26
  japanwest:
    size: 21 # /21 or larger for AI workloads
    ai: true # false if omitted. corp only. A VNet for AI workloads (7.2)
services: # Optional. The sets of AI services, data services and Databricks that the platform creates (7.3 to 7.5)
  data: # The fields are in each section and in the schema
    shared: true # Shared by the company (only one in the company). If omitted, dedicated to this vending
    capacity: F2 # Size of the Fabric capacity
private_dns_zones: [sales-portal.internal] # Optional. A zone for names used only inside the organization (chapter 7). Not for sandbox
firewall_rules: # Optional. corp only. Firewall openings (7.1)
  - name: payment-api
    description: Calls the payment API
    type: application # application (destinations written as names; HTTP, HTTPS) or network
    fqdns: [api.pay.example.com]
  - name: from-office
    description: HTTPS from the office
    type: network
    direction: inbound # outbound if omitted
    sources: [192.168.0.0/16]
    protocols: [TCP]
    ports: ["443"]
exemptions: # Optional. Policy exemptions
  - name: disks-without-customer-key
    assignment: landingzones/Enforce-Encrypt-CMK0 # <management group>/<assignment name>
    policies: [Deny-OsAndDataDisk-Cmk] # Optional. To limit it to some of the policies in the assignment
    resource_group: rg-app # Optional. If omitted, the whole subscription
    category: waiver # waiver, mitigated
    reason: For verification only; no data that needs protecting is stored.
    expires: 2027-06-30 # Optional. If written, in effect until the end of this day (UTC). If omitted, in effect until removed
  - name: storage-shared-key
    mcsb: [8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54] # Instead of assignment. Names of benchmark policy definitions. Created for both v1 and v2
    category: waiver
    reason: An old tool that has not been migrated yet connects with a shared key.
purchases: # Optional. Reservation purchases (chapter 9)
  - name: web-vm
    resource_type: VirtualMachines
    sku: Standard_D2s_v5
    location: japaneast
    quantity: 2
    term: P1Y
    billing: monthly
    reason: To keep the web VMs running for at least a year.
```

| Field | Required | If changed after creation |
|:--|:--|:--|
| `display_name` | Yes | Used for display in the portal. No effect on Azure resources |
| `owner` | Yes | The contact for budget, Defender for Cloud and service health notifications changes |
| `management_group` | Yes | The subscription is moved to the other management group, and the network group membership and DNS links are switched (chapter 6) |
| `subscription_id` | | Not changed. To use a different subscription, create it as a different vending |
| `workload` | | Used only when creating a new one (`Production` or `DevTest`). Not applied after creation |
| `budget` | Yes | The budget amount changes |
| `defender_plans` | | The Defender for Cloud plans that are on change. Removed plans go back to the free tier (chapter 5) |
| `access` | Yes | Role assignments are added or removed |
| `networks.<region>.size` | | Can be widened (make the number smaller). Narrowing is not possible (the portal's request stops it). How it is widened is in chapter 7 ([ADR-0046](../adr/ADR-0046-vnet-growth.en.md)) |
| `networks.<region>.ai` | | Cannot be changed (the portal's request stops it). Can be chosen for a VNet in a newly added region (7.2) |
| `networks.<region>.subnets` | | Added subnets are created (they can be added anywhere in the list). A size change is not applied (after creation, the content belongs to the user). Removing one deletes that subnet |
| `firewall_rules` | | The rule collection of this vending in the firewall policy is rewritten (7.1). In a configuration without a firewall, they are only written down and have no effect |
| `services` | | The sets of AI services, data services and Databricks are created or changed (7.3 to 7.5). Removing one deletes it together with the data inside, so it cannot be done with a request |
| `private_dns_zones` | | Added zones are created in the connectivity subscription, with links and roles for the people who use them (chapter 7). Only platform administrators can remove them (`config/destroy-allowlist.yaml` is needed) |
| `exemptions` | | Exemptions are added or removed. Those with an expiry are removed on the next run after the expiry ([DES-003](DES-003-governance.en.md), 3.8) |
| `purchases` | | Added items are bought (chapter 9). Items once written cannot be changed or removed (the plan checks refuse it) |
| `decommissioned` | | `true` moves the subscription to the management group for decommissioned subscriptions (chapter 6). Exemptions are removed |
| `removed` | | `true` removes what was created for this vending (chapter 8) |

What the configuration check (`uv run alzkit validate`) confirms:

- The file name has a form that can be used as the name of a vending
- If there are vendings that create new subscriptions, `config/platform.yaml` allows creating them (`new_subscriptions`)
- It does not point to a platform or always-on part subscription, or to the same subscription as another vending
- The same role is not written twice for the same principal
- The teams (`team`) and apps (`application`) in `access` point to ones in the team definitions (`config/teams/`)
- For Defender for Cloud plans, two tiers of the same plan (`servers_p1` and `servers_p2`) are not both written
- `sandbox` has no VNet, and the regions are in `config/settings.yaml`
- Subnet names do not overlap, and the subnets fit in the VNet size
- VNets for AI workloads are only in `corp`, are /21 or larger, and do not use the names of the subnets and rules the
  platform creates.
  Including the platform's subnets, they fit in the VNet (7.2)
- For the sets of AI services, data services and Databricks, there is only one shared set of each in the company, what
  they need (such as a VNet for AI workloads) is there, and the teams that use them have a definition
  (`src/alzkit/services.py`)
- The names of custom Private DNS zones are under the suffixes in the platform settings (`custom_dns_suffixes`),
  and do not overlap with other zones
  (the platform's zones for Private Link, other vendings' custom zones). They are not in `sandbox`
- Firewall rules are only in vendings that have a `corp` VNet connected to the hub, the combination of type and
  fields and the way addresses and ports are written are
  correct, and names do not overlap. In one region, no more than 89 vendings have rules
  ([DES-005](DES-005-network.en.md) 8.2)
- Exemption names do not overlap (those with `mcsb`, by the names with `-v1` and `-v2` added); if an expiry is
  written, it is a real date;
  the target assignment belongs to the management group the vending is placed in or a management group above it;
  and exactly one of `assignment` and `mcsb` is written

## 3. Runs and state per vending

There is one stack (`stacks/landing-zones`). It runs once per vending, with the vending's name passed to it
([ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md)).

- The state is split per vending. A failure or mistake in one vending does not reach other vendings (FR-VND-07).
- When cancellation is specified in the definition and applied, what was created for that vending is removed
  (chapter 8).

There are two pipelines that run it ([ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md)).

| | Vending pipeline (`vending.yaml`) | End of the platform pipeline (`landing-zone.yaml`) |
|:--|:--|:--|
| Started by | Changes to landing zone definitions (`config/landing-zones/`) and team definitions (`config/teams/`). User requests are these | Platform administrators' changes, daily, deployment of the whole platform |
| Targets | Only the vendings whose definitions changed | All vendings |
| Purpose | Apply a request right away, only that one | Apply changes to the vending mechanism or common settings to all of them. Revert what was changed by hand |

- A request does not start the platform pipeline. It does not touch other vendings either. Requests proceed in
  parallel without waiting for each other,
  and only applies to the same vending run one after another.
- The vendings whose definitions changed are decided by the difference from the target branch for a pull request,
  and by the difference from the previous commit for a merge
  (`uv run alzkit ci landing-zones --changed-from <commit>`).
- "All vendings" means "those that have a definition" and "those whose definition was deleted but whose created
  resources remain in the state".
  This is decided from the definition files and the list of states (`uv run alzkit ci landing-zones`).
- In both, the jobs for each vending run in parallel, and one failure does not stop the others.
- Both run with the latest content of the branch (for a pull request, the pull request's content). Requests merged
  while the platform pipeline is running
  are not rolled back by the final "all vendings" step with the old definitions from when the pipeline started.
  The same holds for the stacks of teams (`entra`) and purchases of reservations (`purchases`)
  ([ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md)).
- While the platform is not deployed (including in the middle of a deployment, and after the policies have been
  removed during a destroy), the vending pipeline only plans.
  When the platform is deployed, they are all applied together at the end of the platform pipeline.
- When the whole platform is destroyed (`destroy`), all vendings are destroyed first.

## 4. Subscriptions

| How it is used | Definition | Prerequisite |
|:--|:--|:--|
| Use an existing one | Write `subscription_id` | The subscription is under the top-level management group (`alz`), and the vending identity (vending) is its Owner |
| Create a new one | Do not write `subscription_id` | `new_subscriptions` in `config/platform.yaml` is `true`, and a billing scope was chosen in the initial setup (seeding) |

When creating a new one:

- A subscription alias (`Microsoft.Subscription/aliases`) is created with the name `<root_id>-<vending name>`.
  Recreating it with the same name returns the same subscription.
- Only the create operation is done; it is never deleted. Even if the platform is destroyed and recreated, the same
  subscription continues to be used.
  This is because an Azure subscription remains for 90 days after it is cancelled, and the same one cannot be
  recreated.
- The billing scope is an invoice section for a Microsoft Customer Agreement, and an enrollment account for an
  Enterprise Agreement. The ID is not written in the public repository. Seeding keeps it in the tag `billing_scope`
  of the state resource group, and the vending stack reads it from there.
- vending needs the "subscription creator" role on the billing scope. Billing roles are separate from Azure roles,
  so seeding assigns it with the billing API (the person who runs it must be an owner of the billing scope;
  [OPS-004](../operations/OPS-004-vending.en.md)).
- Right after it is created, Azure has not finished preparing the subscription. Three things are waited for.
  - **The owner role of the creator (vending), and the synchronization with the management group hierarchy.**
    Operations inside the subscription right after creation are refused (403 `AuthorizationFailed`; placing it in a
    management group gets 409 "still being synchronized with Management Groups"). The Terraform run that created
    the subscription kept being refused for 30 minutes of retries, and rerunning the failed job passed at once
    (2026-12-25, live). So the apply job goes in two phases ("Create the subscription first" and
    "Wait for the new subscription" in `.github/workflows/terraform.yaml`).
    1. Apply only the creation (the alias, and the record of the creation time).
    2. Wait (`uv run alzkit ci new-subscription <name> --wait --settle`). It waits for the subscription to appear
       directly under the top management group (up to 5 minutes; it goes on even if it does not appear), leaves
       2 minutes, and then checks, signing in again each time, whether the creating identity passes as owner
       (with growing intervals, up to 91 minutes). Until then nothing touches the inside of the subscription.
       How long it takes differs from run to run (within 35 minutes of creation on 2026-12-25, within 3 minutes
       on 2026-12-26). The wait is more than twice the longer one.
       It checks two things: that the list of permissions has the owner, and that the inside can really be read
       (the list of resource groups). The list of permissions alone is not enough: the owner assignment existed
       from the second of creation, and operations on the inside were still refused. The vending identity
       inherits no role from the management groups that reads the inside, so a read that passes has passed
       through the owner assignment. One pass is not enough: it signs in again and waits for three passes in a
       row.
    3. Plan the rest, check it, and apply it. From here Terraform runs with a sign-in made after the wait.

    When the subscription already exists (a rerun, the daily scheduled run, the next request), step 1 is skipped
    and step 2 only checks, without waiting. If the role still has not taken effect when the time runs out, the
    job stops with the reason. A rerun uses the subscription that was created and continues from there. The stack
    itself also waits and retries on 403, and on the 409 of the placement.

    Azure may also refuse to create the subscription. On 2026-12-31, live, the fourth one was refused by the billing
    review (403 `PurchaseNeedsReview`) after three had been created in 6 days. Asking again and again turns into "too many requests"
    (429), and every request makes the wait longer. So the creation gives up after 5 minutes, is not run again
    automatically (`retry.yaml`), and the job shows the reason and how to switch to a subscription prepared in advance
    (`refused_subscription` in `src/alzkit/ci.py`).
  - **A budget** cannot be created for up to 48 hours after creation (until Cost Management becomes available;
    [Microsoft's documentation](https://learn.microsoft.com/azure/cost-management-billing/costs/tutorial-acm-create-budgets)).
    The first apply does not create it. The stack keeps the creation time in the state, and the first apply after
    48 hours (the daily scheduled run, or the next request for that landing zone) creates it. If the landing zone
    is withdrawn and defined again, or the platform is rebuilt, the count starts over from there.
  - **The cost data** does not include it for one to two days either (Cost Management refuses with 404; the
    wording of the refusal changes over time; 2026-12-25, live). Until then the portal shows its costs as 0, and
    says on the cost page of that subscription that they are not there yet. For about 30 minutes, until the
    permissions take effect, reading the costs is itself refused. Cost allocation for everyone else does not
    stop during that time either (`src/alzportal/costs.py`, [DES-007](DES-007-portal.en.md)).

When using an existing one:

- A person assigns the Owner role beforehand ([OPS-004](../operations/OPS-004-vending.en.md)).
  The platform identities have no permissions outside the hierarchy or on subscriptions that have not been vended
  yet.

The flow that creates a new subscription was verified live (Microsoft Customer Agreement). On 2026-12-26 it went
from the merge to the live tests in 14 minutes, with no failure and no rerun (creating the subscription took
19 seconds). The day before (2026-12-25) the apply was a single phase, and it failed because the operations right
after creation were refused as described above. That is why it now has two phases.
The flow that uses an existing one was verified from creation through change, decommissioning and cancellation.

## 5. People who use it, budget, resource providers, per-subscription settings

- **People who use it**: The principals in `access` are assigned roles at subscription scope. The roles are Owner,
  Contributor and Reader.
  A principal is written as a team (`team`), a team's app (`application`), or an object ID and type (group, user,
  service principal).
  Assigning to teams rather than people is recommended. The team responsible gets Owner.
  When a pipeline such as GitHub Actions operates Azure as an app, write the team's app as `<team>/<app>`.
  The role goes to the app's service principal. The IDs of the team's group and the app's service principal are
  read from Microsoft Graph by unique names decided by the naming rules
  ([DES-008](DES-008-teams.en.md), chapter 6). Resources that users create and role assignments that users add
  themselves are
  not put in the state, and the platform does not touch them. The limits users cannot go beyond are set by the
  management group policies
  ([ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md)).
- **Budget**: One monthly budget is placed. When the forecast for the end of the month exceeds 100%, and when the
  actual cost exceeds 80% and 100%,
  the person responsible (`owner`) is notified by email. Billing is not stopped. A newly created subscription
  gets it once 48 hours have passed since its creation (section 4).
- **Resource providers**: The ones in `resource_providers` of `landing-zones` in `config/stacks.yaml` are registered
  (those needed by the platform policies and the resources created here). Users register other resource providers
  themselves
  (Owner and Contributor can register them).
- **Encryption at host**: The feature `Microsoft.Compute/EncryptionAtHost` is registered, and `Microsoft.Compute` is
  registered again
  to propagate it. An enforced guardrail (`Deny-VmAndVmss-Encryption-Host` in `Enforce-GR-Compute0`) requires
  encryption at host for virtual machines, so without it not a single virtual machine can be created (confirmed with
  the live sample on 2026-12-20).
- **Agent project**: A project (`lz-<vending name>`) through which the configuration advice and questions agents read
  this subscription is created in the place for agents (the Foundry resource that seeding creates). The project's
  managed identity gets only Reader on this subscription ([ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)).
  When the vending is decommissioned, the project is deleted (users no longer use it for advice).
- **Defender for Cloud**: The paid plans that detect threats, and the contacts, are set
  ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).
  - The plans that are turned on are `defender_plans` in the definition. If not written, they are the same as the
    overall default (`defender_plans` in the profile:
    Resource Manager and Key Vault for `free`, all for `production`).
    If written, its content is used instead of the default (remove, add, or move to a higher tier). If empty (`[]`),
    none are turned on.
  - The names that can be written and their meanings are in `defender_plan` in `schemas/toggles.schema.json`.
  - The cost goes to the vended subscription.
  - The platform does not touch plans not written in the definition. Plans that users turned on themselves stay as
    they are.
  - Notifications are sent by email to the platform's security contact and the person responsible (`owner`). They
    also go to the subscription's owners.
- **Sending the activity log**: The records of operations in the subscription are sent to the operations log
  workspace (no cost).
- **Service health notifications**: Azure-side outages, planned maintenance, health advisories and retirement notices
  are sent by email to the person responsible (`owner`).
  The notification target and the alert rules are placed in the resource group
  `rg-<root_id>-service-health-<region>` (no cost).

These three (Defender for Cloud, sending the activity log, service health notifications) are also placed, the same
way, in the platform subscriptions
(`modules/subscription-settings`, [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)).
Users are Owners and can change them. When they change the service health notifications, the daily run puts them back to
the configured values. For the other two, the plan shows no differences; the daily live specs find the change and report it
in an issue (how to place them again is in [OPS-003](../operations/OPS-003-operations.en.md), chapter 4).

## 6. Placement and decommissioning

| `management_group` | Management group it is placed in | Network |
|:--|:--|:--|
| `corp` | `<root_id>-corp` | Connected to the hub. No direct traffic to or from the internet |
| `online` | `<root_id>-online` | Not connected to the hub |
| `sandbox` | `<root_id>-sandbox` | No VNet is vended |

- When the placement changes, the subscription is first moved back to the top-level management group, then placed
  in the new management group.
  Placing it in the new one first does not work (removing the original placement fails with "not under that
  management group", verified live).
  During the few seconds it is back at the top level, the policies of the top-level management group are still in
  effect.
- Changing from `corp` to `online` switches the network group membership and removes the DNS links.
  AVNM removes the peering with the hub.
- To **decommission**, write `decommissioned: true`. It only moves the subscription to the management group for
  decommissioned subscriptions and does not delete resources (FR-VND-08).
  The agent project (chapter 5) is deleted.
  The management group for decommissioned subscriptions has a policy that denies creating resources (ALZ standard).
  Network group membership and the like remain as in the definition.

## 7. Network

There is one VNet per region.

- Addresses are assigned from that region's pool for vending (`ipam-<root_id>-<short name>-landingzones`), with only
  the size specified.
  IPAM decides which addresses are used. Addresses are written neither in the definition nor in the state.
- `corp` and `online` VNets are added to their network groups. Once added, AVNM applies the configurations within
  1–2 minutes
  (for `corp`, peering with the hub; for both, the organization-wide deny rules).
- In a configuration without a firewall (`free`), `corp` VNets are linked directly to all Private DNS zones.
  Names not in the zones are queried from internet DNS (`NxDomainRedirect`).
  In a configuration with a firewall, they are not linked, and the VNet's DNS points to the firewall (7.1).
- In `corp` and `online`, a policy denies VNets that take addresses from anything other than a pool
  ([DES-005](DES-005-network.en.md), chapter 2). Users cannot create VNets themselves. To add one, they make a
  request.
  Permission to use the pools is not given to users. With it, they could create VNets without peering with the hub,
  DNS, firewall routes and rules, or flow logs.
- The membership is added after the inside of the VNet (subnets, DNS links) has been created. If it is added at the
  same time as the subnets are created,
  AVNM cannot change the VNet, and the membership ends up in a failed state (verified live).

For subnets, you can choose whether the platform creates them up front or users create them themselves (FR-VND-04).

- When `subnets` is written, they are created as allocations from the same pool as the VNet, with only the size
  specified. Azure chooses the range from the free space in the VNet
  (it does not overlap with subnets users created by hand either, verified live). Whether they fit is checked by the
  total of the sizes.
- Subnets the platform creates get an empty network security group and the platform's route table
  `rt-<vending>-<short name>`,
  and default outbound access is turned off (the same state as the policy `Enforce-Subnet-Private`).
- The route table is created regardless of the profile (route tables are free). In a configuration with a firewall,
  AVNM adds the default route (7.1).
  If it were created only on `production`, then when switching back to `free`, the route table in use by subnets
  could not be deleted (`InUseRouteTableCannotBeDeleted`),
  and apply would stop. If subnets created on `free` had no route table, then when switching to `production`, AVNM
  would create its own route table and attach it,
  and the platform's route table would not be used (verified live).
- The platform keeps owning the route table of the platform's subnets after creation
  (`azapi_update_resource.subnet_route_table`). It also attaches the route table to subnets created before route
  tables were attached.
- Subnets created when ranges were calculated (before [ADR-0046](../adr/ADR-0046-vnet-growth.en.md)) remain as they
  are.

VNets can be widened by request (make the `size` number smaller, [ADR-0046](../adr/ADR-0046-vnet-growth.en.md)).

- The update of the VNet itself (`azapi_update_resource.network`) rewrites the number of addresses in the IPAM
  allocation. Azure either widens it in place or
  adds a separate range (there are then two or more ranges). The same update also holds the DNS servers.
- The platform's subnets are created after the VNet is widened. Trying to create a subnet that falls in the widened
  part first is refused by IPAM as having no free space
  (`CannotCompletePrefixAssignmentForSubnet`, verified live).
- What uses the ranges (IP groups, GatewaySubnet routes) uses all the ranges after widening, in the same apply (7.1).
- For a widened `corp` VNet, the hub-side peering is synced after widening (`azapi_update_resource.hub_peering_sync`).
  AVNM does not sync hub-and-spoke peerings, so without the sync, the hub cannot reach the added part (verified in the live environment).
  When there is no peering yet (right after moving a widened `online` VNet to `corp`, for example), the sync is skipped. The
  peering AVNM creates later is created with the widened range. If the next run finds it, it syncs there. The live spec checks
  that the peering is in sync.
- The portal's request stops requests that narrow and requests without enough free space before the pull request
  (when the total free space is less than the number of addresses to add, or
  there is not a single free block of the original size).

Custom Private DNS zones (`private_dns_zones`) are created in
`rg-<root_id>-dns-custom-<short name>` in the connectivity subscription ([DES-005](DES-005-network.en.md), 6.2).

- They are linked to all hub VNets (link name `hub-<short name>`) and to this vending's VNets
  (`<vending>-<short name>`).
- Of the people who use it, Owners and Contributors are assigned `alz-dns-records` (registering, changing and
  deleting records), and Readers are assigned Reader, per zone.
- The zones get the tag `landing_zone` (the vending's name).

For each VNet, a VNet flow log (`fl-vnet-<vending>-<short name>`) is created in `NetworkWatcher_<region>` in
`NetworkWatcherRG` of the vended subscription (which Azure creates automatically). It writes to the storage in the
operations log resource group of the same region. In `production`, it is also analyzed with Traffic Analytics
([DES-005](DES-005-network.en.md), chapter 7, [ADR-0041](../adr/ADR-0041-flow-logs.en.md)).

**What is left to users.** VNets, subnets, network security groups and route tables are not tracked for
differences after creation
(`ignore_changes`). Users may change subnet additions, delegations, service endpoints, NSG rules and added routes
themselves.
What the platform keeps managing is the network group membership, the DNS links, the VNet size, the DNS servers of
the VNets, the route table of the platform's subnets (which route table is attached; users may add routes inside it),
the flow logs, and the tags of the VNet, the NSG and the route table.

- The NSG (`nsg-<vending>-<short name>`) is placed for every VNet, even without platform subnets (it is free). If it depended on
  the number of platform subnets, removing the last subnet would delete it together with the rules users added. Users can also
  use it for the subnets they create.
- The platform writes the DNS servers of every VNet. For `corp` with a firewall, the firewall's DNS proxy. Otherwise (`online`,
  `sandbox`, AI workloads, setups without a firewall), empty (the Azure default). This keeps a VNet moved from `corp` to
  `online` from pointing at a firewall it can no longer reach. If users change it, the next run sets it back.
- The tags are written with the API that writes only tags (`Microsoft.Resources/tags`, `azapi_update_resource.tags`), without
  rewriting the body, so the platform tags (`tags` in the settings) are kept. Rewriting the body would delete the users' subnets
  and rules and the routes AVNM added. The platform tags are written on top of the current tags, so tags users added stay. A tag
  name removed from the settings stays on these resources.
- The subscription gets the tag `landing_zone` with the vending name (written on top of the current tags). The purchases stack
  and the portal recognize a newly created subscription by this tag. They do not use the display name, which owners can change.

### 7.1 Configuration with a firewall (`production`)

`stacks/landing-zones/firewall.tf` creates these. In a configuration without a firewall, none of them are created
(only the DNS servers are set back to the default).
The route table is created regardless of the profile (chapter 7). This section describes its content when there is
a firewall.

| Item | Target | Content |
|:--|:--|:--|
| Routes in the route table `rt-<vending>-<short name>` | `corp` VNets | AVNM's routing configuration adds the default route (`0.0.0.0/0` → firewall). The guardrail denies creating subnets without a route table ([DES-005](DES-005-network.en.md) 8.1). BGP routes are not propagated |
| DNS servers | `corp` VNets | The DNS proxy of the firewall in that region (a private IP, taken from the hub's range, [DES-005](DES-005-network.en.md) 8.2). Empty (Azure default) when there is no firewall, and for VNets that are not `corp`. The platform always writes it |
| GatewaySubnet routes `<vending>-<short name>` | `corp` VNets (when there is a gateway) | A route from the VNet's range (the range IPAM assigned) → firewall is added to the connectivity stack's route table `rt-<root_id>-gateway-<short name>`. Traffic from on-premises also goes through the firewall. For a widened VNet, the range is split by the size at vending time and one route is written per block (from the second on, `-1`, `-2` … are added to the name, [ADR-0046](../adr/ADR-0046-vnet-growth.en.md)) |
| IP group `ipg-<vending>-<short name>` | `corp` vendings that have rules | Created in the network resource group of that region in the connectivity subscription. Its content is the VNet's ranges (all of them, if widening added ranges). Tag `landing_zone` |
| Rule collection group `rcg-lz-<vending>` | Same as above | Created in the firewall policy of that region (priority 20000). The source of outbound rules and the destination of inbound rules is the IP group |

- Subnets that users add themselves also need a route table (without one, the guardrail denies them). They can use
  the platform's route table `rt-<vending>-<short name>`.
- Do not write a route with the destination `0.0.0.0/0` in the route table. If one is written, AVNM does not add the
  default route to that route table, and traffic no longer goes through the firewall
  (an AVNM rule, [ADR-0005](../adr/ADR-0005-network-manager.en.md)). This is in the user guide, and the live specs
  check it.
- Subnets without a route table are denied by the guardrail even on `free`
  ([DES-003](DES-003-governance.en.md), 3.6). For subnets without a route table that existed before the denial,
  switching to `production` makes AVNM create and attach its own route table (the `UseExisting` rule), so
  traffic goes through the firewall. The platform's subnets always use the platform's route table.
- The form of the rules and their checks are in [DES-005](DES-005-network.en.md), 8.2. Rules are added with a
  firewall opening request ([DES-007](DES-007-portal.en.md), 10.9). Platform administrators change the common rules
  with the "Common firewall rules" request. Both can be checked in the portal's firewall rule ledger.

### 7.2 VNets for AI workloads (FR-VND-06)

A container for placing the Microsoft Foundry Agent Service in the user's VNet
([ADR-0045](../adr/ADR-0045-ai-workload-network.en.md)).
It is chosen with `networks.<region>.ai: true`. It can be placed only in `corp`, and its size is /21 or larger.
The Foundry resources, AI Search, Cosmos DB, storage and private endpoints
inside are created by the users, or by the platform on request (7.3).

In addition to the user's subnets (`subnets`), the platform creates the following subnets
(`alzkit.naming.AI_NETWORK`; the same values as Terraform's
`modules/config`, and unit tests confirm they match). Like other subnets, each gets an NSG and (on `production`) a
route table.

| Subnet | Size | Delegation | Use |
|:--|:--|:--|:--|
| `snet-agents` | /24 | `Microsoft.App/environments` | Agent Service agents. Dedicated to one Foundry resource (a Microsoft rule) |
| `snet-mcp` | /26 | `Microsoft.App/environments` | The Container Apps environment that hosts MCP servers (workload profiles) |
| `snet-pe` | /26 | None | Private endpoints of Foundry, AI Search, Cosmos DB, storage and so on |
| `snet-gateway` | /27 | `Microsoft.Web/serverFarms` | The way out from the AI gateway (API Management) to the private Foundry |

Differences from other `corp` VNets:

| Item | Other `corp` | For AI workloads |
|:--|:--|:--|
| DNS servers | The firewall's DNS proxy, if there is a firewall | Always the Azure default (because agents may not be able to resolve through a DNS server in `10.0.0.0/8`) |
| Links to Private DNS zones | Only when there is no firewall | Always linked directly to all zones |
| Forwarding ruleset link `<vending>-<short name>` | None (the DNS proxy forwards to the DNS Private Resolver) | When there is a DNS Private Resolver, linked to `dnsfrs-<root_id>-<short name>` of that region. On-premises names can also be resolved |
| Firewall rules | Only those the user wrote | The platform adds `ai-entra-id` (TCP 443 to `AzureActiveDirectory`), `ai-identity` (`login.microsoftonline.com`, `<region>.login.microsoft.com`, `control-<region>.identity.azure.net`) and `ai-code` (`mcr.microsoft.com`, `*.data.mcr.microsoft.com`, `*.login.microsoft.com`; for agents built from source code). The rule collection group and the IP group are created even if the user writes no rules |

- After creation, a VNet cannot be changed to or from one for AI workloads. The DNS direction and the subnets the
  platform creates would change, and name resolution of running workloads would change.
  Add it as a new VNet in another region.
- The vending identity has permission to create and delete links to the ruleset (`alz-vending-network`,
  [DES-002](DES-002-control-plane.en.md)).
- In the portal's firewall ledger, the rules the platform added are shown as rows of that vending (they cannot be
  changed by request).

### 7.3 AI services (FR-VND-11, FR-VND-12)

When `services.ai` is written, the platform creates a ready-to-use set of AI services in the VNet of 7.2
([ADR-0053](../adr/ADR-0053-ai-service.en.md)). The resource group is `rg-<name>-ai` and the implementation is `modules/ai-service`.
Unlike other resources of the users, the platform keeps its configuration after creation.

| Part | Use | How it is closed |
|:--|:--|:--|
| Microsoft Foundry | Models, and the place where agents run. Agents run in `snet-agents` | Private endpoints only. It can go out only to the names that are allowed |
| Cosmos DB, Storage, AI Search | Conversations, files and search indexes of the agents | Same. Access with keys is off. The storage account is surrounded by a network security perimeter that lets only the writes from Foundry through |
| Key Vault | The key that encrypts the stored data of this set. Renewed automatically 120 days before it expires | Same. Only trusted services use it |
| API Management (`gateway`) | The entry point for apps that call models. It decides the team from the Entra ID identity of the caller | Same. No keys are handed out |
| Container Registry (`registry`) | Containers of agents and apps. Each team has its own name prefix. Images built on GitHub are imported (`az acr import`) | Same |
| Log Analytics, Application Insights | Records of what agents do. They contain the conversations, so each team has its own, and only that team can see it | No keys are used |

- The teams that use it are written in `ai` of the team definition for the shared set, and in `services.ai.users` for a dedicated set.
  In both cases, each team gets one Foundry project with the roles of the members, a monthly cost limit (US dollars) and the
  permissions of the apps.
- The company has only one shared set (`shared: true`), and it can be placed only in a configuration with a firewall. Other landing zones
  reach it through the firewall (the platform adds a rule that allows HTTPS to the AI endpoints). It can be used from landing zones in the
  same region that are connected to the hub, and from on-premises.
- The cost limit counts calls from apps and agents built on the Foundry screens together, per project.
- API Management is Standard v2. Two policies of the assignment `Enforce-GR-APIM0` are exempted, only for `rg-<name>-ai`. The policy that
  allows only the SKUs that can join a VNet does not know this SKU. The automatic remediation that closes the old management endpoint
  always fails, because this SKU does not have that endpoint.
- A request can neither remove the set nor switch it between shared and dedicated, because conversations and files would be lost. To remove
  it, a platform administrator writes it in `config/destroy-allowlist.yaml`.
- Azure decides the quota of the models (tokens per minute) for each subscription. In a new subscription, the quota of many models can be 0.
  When it is not enough, the run stops before creating anything and lists the models that have quota now.
- Agents can connect only to the external tools (MCP servers and so on) whose names are written in `services.ai.tool_hosts`.

### 7.4 Data services (FR-VND-14, FR-VND-15)

When `services.data` is written, the platform creates a ready-to-use set of data services (Microsoft Fabric)
([ADR-0054](../adr/ADR-0054-data-service.en.md)). The resource group is `rg-<name>-data` and the implementation is `modules/data-service`.
It needs no VNet, so it can go into both `corp` and `online`.

```yaml
services:
  data:
    shared: true # Shared by the company (only one). Dedicated to this landing zone when omitted
    capacity: F2 # Amount of compute, from F2 to F128
    hours: { start: 9, stop: 18 } # Optional. Runs only in these hours on weekdays (Japan time)
```

- The teams that use it are written as `data: true` in the team definition for the shared set, and in `services.data.users` for a dedicated
  set. In both cases, each team gets one workspace, "`<display name of the team> (<name of the landing zone>)`", with the group of the team
  as its administrator. What is made inside belongs to the team. Two workspaces cannot have the same name, so a request is refused when two
  teams that use the same set have the same display name.
- When hours are written, Logic Apps start the capacity at the start time on weekdays and stop it at the stop time every day. The capacity
  is not charged while it is stopped.
- While the capacity is stopped, creating workspaces and changing the size are refused. The vending pipeline reads the plan it is going to
  apply, starts the capacity only when it is needed, and puts it back afterwards, even after a failure (`src/alzkit/capacity.py`).
- The identity used for the plan of a pull request cannot read inside Fabric. For landing zones that already have the data services, the plan
  compares the state with the definition. Differences from the real resources are checked before applying and by the daily run.
- Fabric workspaces are created with the `microsoft/fabric` provider. In a new tenant, a Fabric administrator allows service principals to
  create workspaces once (the page of the first request shows the command).
- A request can neither remove the set, switch it between shared and dedicated, nor stop a team from using it, because the data inside would
  be lost.

### 7.5 Databricks (FR-VND-16, FR-VND-17)

When `services.databricks` is written, the platform creates a ready-to-use set for Databricks
([ADR-0055](../adr/ADR-0055-databricks-service.en.md)). The resource group is `rg-<name>-databricks` and the implementation is
`modules/databricks-service`. It needs no VNet, so it can go into both `corp` and `online`.

```yaml
services:
  databricks:
    shared: true # Shared by the company (only one). Dedicated to this landing zone when omitted
    sql_size: 2X-Small # Size of the SQL compute of each team, from 2X-Small to Large
    hosts: [pypi.org, files.pythonhosted.org] # Optional. External hosts the compute may connect to
    client_ranges: [203.0.113.0/24] # Optional. Addresses of the company's internet exit, for tools on users' computers
```

| Created | Contents |
|:--|:--|
| Workspace | Serverless. Neither virtual machines nor a VNet are created in the subscription |
| Storage | One container for each team. Access with keys is turned off, the data is encrypted with the company's own key, and a network security perimeter closes it |
| Catalog of the team | The place for data. `<team>` in the shared set, `<landing zone>_<team>` in a dedicated one (`-` becomes `_`). A request whose name is already used in the company is refused. Only the group of the team can use it |
| SQL compute of the team | Named after the team. One cluster only; it stops after 5 minutes without use |
| Network rules | From the compute to the outside, only `hosts`. From tools on users' computers, only `client_ranges`. The screens open from anywhere (sign-in is needed) |

- The teams that use it are written as `databricks: true` in the team definition for the shared set, and in `services.databricks.users` for a
  dedicated set.
- The settings inside are created by the `databricks` provider with the vending identity. This identity becomes an administrator of the
  Databricks account of the company.
- The first time in the company, a person makes it an administrator. In the step "Set up Databricks first", the vending pipeline creates the
  workspace and waits up to an hour for that work (`src/alzkit/databricks.py`). When this step has been running for more than 3 minutes, the
  portal shows the steps with the values filled in on the request page (only to platform administrators). If it is not done in time, applying
  stops with the reason, and "Retry what failed" goes on from there.
- Until the network rules have taken effect everywhere (usually within an hour, according to the Databricks documentation), the same call is
  refused at one time and accepted at another. When it is refused, the pipeline waits a minute and repeats the plan, the checks and the
  apply from where it stopped (`uv run alzkit ci reapply`, for up to an hour). Failures for other reasons are retried up to twice, with a wait
  in between ([DES-002](DES-002-control-plane.en.md), chapter 6).
- The identity used for the plan of a pull request cannot read inside Databricks. For landing zones that already have the set, the plan
  compares the state with the definition. Differences from the real resources are checked before applying and by the daily run.
- The network rules cannot be deleted for a while after the workspace is deleted. Terraform leaves them, and the pipeline deletes them at the
  end of a cancellation, or of an apply that removes the set.
- A request can neither remove the set, switch it between shared and dedicated, nor stop a team from using it, because the data inside would
  be lost.

## 8. Cancellation

When `removed: true` is written in the definition and merged into `main`, what was created for that vending is
removed.
Like other requests, the request is a change to a single definition file. The vending pipeline cleans up only that
one.

| Removed | Remains |
|:--|:--|
| Role assignments, budget, Defender for Cloud contacts, the setting that sends the activity log, service health notifications, the agent project, the AI services, data services and Databricks (with the data inside) | The subscription itself (it goes back directly under the top-level management group) |
| The network resource group (VNet, subnets, NSG, route table, and what users placed in it) | Resources that users created in other resource groups |
| Network group membership, DNS links | Resource provider registrations |
| Defender for Cloud plans that the platform turned on (they go back to the free tier) | Defender for Cloud plans that users turned on themselves |
| What Defender for Cloud placed by itself (when no paid plan is left), and the tag with the vending's name | The name tag of a vending that bought reservations (it is how the reservations are found) |
| — | The identities in Entra ID of the agents created inside the AI services (unused; they are deleted when everything is removed to stop using the platform) |

- What the second row from the bottom lists as removed was not created by Terraform, so the pipeline looks for it and deletes it after destroying the stack (`alzkit leftovers`).
- A cancelled vending is treated as having no definition (by Terraform, validation and tests).
  Once everything is removed, it drops out of the pipeline's targets. After that, the definition file may be
  deleted.
  Removing `removed` creates it again.
- If a definition file is deleted without writing `removed: true` and there is a VNet, a set of services or a newly
  created subscription, the deletion guard (the plan checks in [DES-002](DES-002-control-plane.en.md)) stops it. This is
  so that renaming a file by mistake does not delete and recreate them.
- Removing only the VNet (removing a region) while keeping the vending cannot be done by a user request.
  A platform administrator writes a permission with the vending's name in `config/destroy-allowlist.yaml`, together
  with the change to the definition.
- If resources remain in the VNet, the deletion fails. Clean up the users' resources first.
- Normally, decommissioning (chapter 6) is used instead of cancellation. Cancel only when the subscription is to be
  used for something else.

## 9. Reservation purchases

Reservations (reserved instances) written in `purchases` in the landing zone definition are bought after approval
(merge)
([ADR-0037](../adr/ADR-0037-reservation-purchases.en.md)). Users add them with the "Reservation purchase" request
in the portal.
The candidate SKUs and an estimate before submitting are shown ([DES-007](DES-007-portal.en.md) 10.7).

```yaml
purchases:
  - name: web-vm                 # Item name. The reservation order name is alz-<vending>-<item>
    resource_type: VirtualMachines
    sku: Standard_D2s_v5         # Name in the reservation catalog
    location: japaneast          # Platform regions only. Not written for types without a region
    quantity: 2                  # The unit depends on the type (instances, vCores, CUs, PTUs and so on)
    term: P1Y                    # P1M (provisioned throughput only), P1Y, P3Y
    billing: monthly             # monthly (monthly payments) or upfront (paid in advance)
    reason: To keep the web VMs running for at least a year.
  - name: chat-ptu
    resource_type: OpenAIPTU
    sku: openai_provisioned_managed_global
    location: japaneast
    quantity: 15
    term: P1M
    billing: upfront
    reason: To secure the model for the help desk only during next month's busy season.
```

| Type | `resource_type` | Region |
|:--|:--|:--|
| Virtual machines, App Service, SQL Database, PostgreSQL, MySQL, Redis, managed disks, dedicated hosts | `VirtualMachines`, `AppService`, `SqlDatabases`, `PostgreSql`, `MySql`, `RedisCache`, `ManagedDisk`, `DedicatedHost` | Written |
| Microsoft Fabric capacity, provisioned throughput of Foundry models | `FabricCapacity`, `OpenAIPTU` | Written |
| Synapse dedicated SQL pools, Data Factory, Blob Storage, Azure Files, Azure NetApp Files | `SqlDataWarehouse`, `DataFactory`, `BlockBlob`, `AzureFiles`, `NetAppStorage` | Written |
| Cosmos DB, Azure Databricks, Data Explorer, Defender for Cloud pre-purchase | `CosmosDb`, `Databricks`, `AzureDataExplorer`, `MDC` | Not written |

| Item | Content |
|:--|:--|
| Stack that buys | `purchases`. Runs once for each vending that has purchases, after the vending stack. The state is also per vending |
| Identity that buys | `purchasing`. The vending stack assigns the Reservation Purchaser role directly, only on subscriptions that have purchases |
| Billing subscription and scope | Only that vending's subscription. No automatic renewal |
| Virtual machines | The reservation also applies to other sizes in the same series (instance size flexibility, the same as the Azure default) |
| Changes and removal | Not possible. The plan checks refuse them. To buy more, add a new item. Returns and exchanges are done by a platform administrator in the Azure portal |
| Limit | The total of new purchases is compared with `purchases.limit` in the platform settings. The plan of a pull request uses an estimate from the retail price; the plan just before apply uses Azure's quote. If it is over the limit, the run stops without buying |
| Estimate | Retail price, in the billing currency, of the meter listed in the reservation catalog item × quantity. SKUs not in the catalog, and terms and billing plans that cannot be chosen for that SKU, are refused in the plan of the pull request |
| Platform destroy | The `purchases` stack is not destroyed (`destroy: never` in `config/stacks.yaml`). Its state is also kept |

- In a request that creates a new subscription, the subscription does not exist at the time of the pull request's
  plan, so the purchase does not show in the plan.
  After the merge, the vending stack creates the subscription and assigns the role, and then the purchases stack
  checks the limit with the quote and buys.
- The quoted amount is the total for the whole term (even with monthly payments, the total for 12 or 36 months).
- A purchase stopped for exceeding the limit stays in the definition and keeps failing on the daily run. The platform
  administrator either changes the limit or
  removes the items not yet bought from the definition (items not bought are not in the state, so they can be
  removed).
- The SQL Database catalog can only be read with an old API version (2019-04-01), and `Microsoft.Sql` must be
  registered. The vending stack registers it for every vending.
- Savings plans and Sentinel pre-purchase are not handled yet (chapters 7 and 8 of the
  [requirements](../requirements/REQ-001-requirements.en.md)).

## 10. Permissions

The permissions held by the vending identity (vending). The `bootstrap` stack gives them (except Owner).

| Scope | Role | Use |
|:--|:--|:--|
| Top-level management group (`alz`) | Management Group Contributor | Moves subscriptions between management groups |
| Top-level management group (`alz`) | `alz-policy-exemption` (a role the `bootstrap` stack creates) | Reads policy assignments and initiatives, and makes assignments the target of exemptions. 3 operations. Cannot change the assignments or definitions themselves |
| Connectivity subscription | `alz-vending-network` (a role the `bootstrap` stack creates) | Allocations from the pools, network group membership, DNS links (Private DNS zones and forwarding rulesets), using hub VNets as link targets, firewall routes and rules |
| Location of the custom Private DNS zones (`rg-alz-dns-custom-jpe`) | `alz-vending-dns` (a role the `bootstrap` stack creates) | Creating, changing and deleting custom zones and links. The `connectivity` stack gives it ([DES-005](DES-005-network.en.md), 6.2) |
| Same as above | Role Based Access Control Administrator | Assigns the zone record role (`alz-dns-records`) and Reader to the people who use the vending. Cannot assign other roles (condition). The `connectivity` stack gives it |
| Management and security subscriptions | `alz-log-destination` (a role the `bootstrap` stack creates) | Sets the operations log and Sentinel workspaces as the destinations of the activity log. 2 operations (reading the workspace, and setting it as the destination). Cannot read logs |
| Management subscription | `alz-flow-log-destination` (a role the `bootstrap` stack creates) | Sets the storage in the operations log resource group as the destination of VNet flow logs. When Traffic Analytics is on, creates its data collection rule and endpoint ([DES-005](DES-005-network.en.md), chapter 7) |
| `tfstate-landing-zones` | Storage Blob Data Contributor | Reading and writing state |
| The place for agents (the Foundry resource) | `alz-agent-projects` (a role seeding creates) | Creates and deletes the agent project of each vending, and its connection to the ARM MCP server (chapter 5) |
| Resource group of the always-on part | Reader | Reads the object ID of the purchasing identity, to assign the Reservation Purchaser role on subscriptions that have purchases. Reads the billing scope of new subscriptions from a tag |
| Vended subscriptions | Owner | Everything in the initial configuration. For newly created ones, obtained as the creator. For existing ones, assigned by a person |

- Owner of existing subscriptions is not assigned from the portal. That would mean giving the portal's identity
  permission to assign Owner on any subscription.
  The owner of that subscription assigns it once, following [OPS-004](../operations/OPS-004-vending.en.md).
  Instead, the portal shows the commands with the values filled in on the request page (only to platform
  administrators, until the approval).
- Management Group Contributor is not narrowed to a custom role that only moves subscriptions. When moving a
  subscription, Azure requires
  `Microsoft.Management/managementGroups/write` (which includes creating and changing management groups) on both the
  management group before and after the move.
  Even with a custom role, only delete could be removed, and the protection would hardly change.

`alz-vending-network` has the following 32 operations. The first 6 are for linking AI workload VNets to forwarding
rulesets (7.2).
The next 13 are for the configuration with a firewall (7.1). Of the 9 after that, the first 8 were verified live to
allow creation, change and deletion.
The 9th is for linking custom Private DNS zones to hub VNets.
The 2 after that are for syncing the hub-side peering of an expanded VNet (chapter 7).
The next one is for the configuration with a DDoS protection plan. A policy (Modify) attaches the plan to VNets being
created, and
Azure checks joining the attached plan with the permissions of the identity that creates the VNet.
The last one is for registering the names of the AI service's private endpoints in the Private DNS zones
(it does not allow writing records in the zones directly).

```text
Microsoft.Network/dnsForwardingRulesets/read
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/read
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/write
Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/delete
Microsoft.Network/locations/dnsResolverOperationResults/read
Microsoft.Network/locations/dnsResolverOperationStatuses/read
Microsoft.Network/virtualNetworks/read
Microsoft.Network/firewallPolicies/read
Microsoft.Network/firewallPolicies/ruleCollectionGroups/read
Microsoft.Network/firewallPolicies/ruleCollectionGroups/write
Microsoft.Network/firewallPolicies/ruleCollectionGroups/delete
Microsoft.Network/ipGroups/read
Microsoft.Network/ipGroups/write
Microsoft.Network/ipGroups/delete
Microsoft.Network/ipGroups/join/action
Microsoft.Network/routeTables/read
Microsoft.Network/routeTables/routes/read
Microsoft.Network/routeTables/routes/write
Microsoft.Network/routeTables/routes/delete
Microsoft.Network/networkManagers/ipamPools/read
Microsoft.Network/networkManagers/ipamPools/associateResourcesToPool/action
Microsoft.Network/networkManagers/networkGroups/staticMembers/read
Microsoft.Network/networkManagers/networkGroups/staticMembers/write
Microsoft.Network/networkManagers/networkGroups/staticMembers/delete
Microsoft.Network/privateDnsZones/virtualNetworkLinks/read
Microsoft.Network/privateDnsZones/virtualNetworkLinks/write
Microsoft.Network/privateDnsZones/virtualNetworkLinks/delete
Microsoft.Network/virtualNetworks/join/action
Microsoft.Network/virtualNetworks/virtualNetworkPeerings/read
Microsoft.Network/virtualNetworks/virtualNetworkPeerings/write
Microsoft.Network/ddosProtectionPlans/join/action
Microsoft.Network/privateDnsZones/join/action
```

- Owner is needed because moving a subscription between management groups requires permission for role assignments
  without conditions
  ([ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md)). It is also needed for role assignments for the
  people who use the vending.
- vending has no permissions on the platform and always-on part subscriptions other than the roles in the table
  above. The live specs check this.
- The remaining risks are in [DES-002](DES-002-control-plane.en.md), chapter 4.

## 11. Cost

The cost of vending itself (list prices in December 2026; to be confirmed with actual bills).

| Item | Price |
|:--|:--|
| Subscriptions, management groups, role assignments, budgets | Free |
| Defender for Cloud plans | With the `free` default (Resource Manager and Key Vault), about USD 5 per month per subscription and about USD 0.25 per month per Key Vault. Other plans cost according to the number of protected resources |
| VNets, subnets, NSGs, route tables | Free |
| AVNM | About USD 15 per month per VNet that has configurations applied (`corp` and `online` VNets) |
| IPAM | About USD 0.2 per month per IP address in use |
| Links to Private DNS zones | Free (the charges are for zones and the number of queries) |

The AVNM charges are allocated as platform cost, in proportion to usage
([ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md)).
The Defender for Cloud charges go to the vended subscription itself, so they are not allocated.

## 12. Tests

- The live specs are `tests/spec/test_landing_zones.py`. For each vending, they check the placement, the people who
  use it, the budget, resource providers, the encryption at host feature,
  Defender for Cloud plans and contacts, sending the activity log, service health notifications, VNet addresses,
  subnets (including the subnets and delegations for AI workloads),
  the connection to the hub, DNS links, forwarding ruleset links and exemptions. The pipeline checks only the vendings
  that were applied.
- After the whole platform is destroyed, `tests/spec/test_destroyed.py` checks that nothing created for vendings
  remains.
- The permissions of vending are checked by `tests/spec/test_bootstrap.py`.
- The permissions of the identity that buys reservations (Reservation Purchaser on subscriptions that have purchases,
  and only its own state) are checked by `tests/spec/test_purchases.py`, and
  the refusal of changes and removal of purchase items, and the amount limit, by `tests/plan/test_purchases.py`.
- What is checked, and the mapping to the requirements, is in
  [chapter 9 of the requirements](../requirements/REQ-001-requirements.en.md) (generated).

What was verified live with a service principal that has the same permissions as the vending identity
(2026-12-18):

| What was verified | Result |
|:--|:--|
| Vending to an existing subscription (83 resources) passes in a single apply | OK |
| Running plan again shows no differences | OK |
| After the membership is added, AVNM creates the peering with the hub on both sides, and it becomes `Connected` | OK (1–2 minutes) |
| Decommissioning, and undoing it (moving between management groups) | OK |
| Changing from `corp` to `online` (switching membership, removing links, removing peering) and adding a subnet | OK |
| Deleting the definition and applying (removing what was created, going back to the top-level management group) | OK |
| Creating a new subscription (Microsoft Customer Agreement; 2026-12-26, with the pipeline) | OK (the two-phase flow, in one run) |

## 13. Still to be decided

| Item | When |
|:--|:--|
| Verifying with an Enterprise Agreement (assigning the billing role, and creating) | When an environment to verify it in is available |
