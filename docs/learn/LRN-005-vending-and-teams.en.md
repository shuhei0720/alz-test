---
id: LRN-005
title: Vending and teams
status: approved
updated: 2026-12-29
summary: From landing zone and team definitions to subscriptions, VNets and access
minutes: 40
source_hash: "2733ea3602d6"
---

# Vending and teams

Vending is handing a subscription, together with its initial configuration, to users.
This chapter follows, with the code, how a landing zone definition file becomes things in Azure, how teams and app registrations work,
and how a request becomes a PR. Vending is the part of the platform that runs most often. The goal is that you can explain what happens behind
the scenes each time you approve a request.

## What you will learn in this chapter

- You can explain the items of a landing zone definition (`config/landing-zones/<name>.yaml`) and what each becomes in Azure
- You know why each landing zone runs on its own, with its own state, and where that code is
- You can explain why the platform rules still hold when users are given Owner of the subscription
- You know how teams and app registrations connect to the access of a landing zone
- You can trace the path from a portal request to a PR and on to the apply after approval

Prerequisites: LRN-001 (the big picture and the philosophy), LRN-002 (management groups and policies), LRN-004 (network). The details
of pipelines and identities are in LRN-006 (pipelines and identities), so you may read that after this chapter.

## 1. What vending is

In this platform, the unit that users work in is the subscription. Users decide what happens inside the subscription, and
policies assigned to management groups keep the limits that must not be crossed. Vending is the operation that hands over such a
"subscription placed inside the limits", ready to use.

One landing zone creates the following (the comment at the top of [stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) and the
`.tf` files in the same directory).

```mermaid
flowchart LR
  D["Landing zone definition<br/>config/landing-zones/name.yaml"] --> S["Vending stack<br/>stacks/landing-zones"]
  S --> A["Subscription<br/>(new or existing)"]
  S --> P["Placement in a management group"]
  S --> R["Role assignments for users"]
  S --> B["Budget"]
  S --> C["Common settings<br/>Defender, logs, health alerts"]
  S --> N["VNet and subnets"]
  S --> E["Policy exemptions"]
  S --> G["Agent project"]
  S --> K["Only when requested<br/>AI services, data services, Databricks service"]
```

| File | What it creates |
|:--|:--|
| [main.tf](../../stacks/landing-zones/main.tf) | Subscription, placement in a management group, resource provider registration, role assignments, budget, common settings |
| [network.tf](../../stacks/landing-zones/network.tf) | VNet, subnets, NSGs, route table, network group membership, links to Private DNS zones |
| [firewall.tf](../../stacks/landing-zones/firewall.tf) | Routes, IP group and per-landing-zone rules in the configuration with a firewall |
| [exemptions.tf](../../stacks/landing-zones/exemptions.tf) | Policy exemptions |
| [dns.tf](../../stacks/landing-zones/dns.tf) | Custom Private DNS zones |
| [flow-logs.tf](../../stacks/landing-zones/flow-logs.tf) | VNet flow logs |
| [agents.tf](../../stacks/landing-zones/agents.tf) | Agent project |
| [services.tf](../../stacks/landing-zones/services.tf), [data-service.tf](../../stacks/landing-zones/data-service.tf), [databricks.tf](../../stacks/landing-zones/databricks.tf) | AI services, data services, Databricks service (4.8) |
| [purchases.tf](../../stacks/landing-zones/purchases.tf) | Role for the identity that buys reservations |

## 2. Landing zone definitions

### 2.1 One file is one landing zone

A landing zone definition is a YAML file under `config/landing-zones/`. One file is one landing zone, and the file name (without the
extension) is the name of the landing zone. The name goes into the name of the Azure subscription, the name of the budget, the state file name
and more. The rule for the name is in the validation of the stack's variable.

```hcl
variable "name" {
  description = "払い出しの名前。config/landing-zones/<名前>.yaml を読む。state は、払い出しごとに分ける。"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,28}[a-z0-9]$", var.name))
    error_message = "払い出しの名前は、英小文字で始まる 3〜30 文字（英小文字、数字、ハイフン）にしてください。"
  }
}
```

(Lines 1 to 9 of [stacks/landing-zones/variables.tf](../../stacks/landing-zones/variables.tf))

### 2.2 Items

The items you can write are set by the schema [schemas/landing-zone.schema.json](../../schemas/landing-zone.schema.json).
A schema (JSON Schema) is a definition that lets a machine check the shape of a file and the range of its values. The same schema is used by
the CI validation, the portal's request forms and the explanatory text.

| Item | Required | Meaning | In Azure |
|:--|:--|:--|:--|
| `display_name` | Required | What the subscription is for | The name shown in the portal and in notifications |
| `owner` | Required | E-mail address of the owner | Recipient of budget alerts and platform notices |
| `management_group` | Required | `corp` (internal), `online` (internet-facing), `sandbox` (a place to try things) | The management group that holds the subscription |
| `budget` | Required | Monthly budget | Budget (does not stop billing) |
| `access` | Required | Who uses it, with which role | Role assignments |
| `subscription_id` | Optional | When an existing subscription is used | If omitted, a new one is created |
| `workload` | Optional | The kind of a new subscription (DevTest and so on) | Subscription kind |
| `defender_plans` | Optional | Paid Defender for Cloud plans | When written, replaces the platform-wide default |
| `networks` | Optional | VNet size and subnets per region | VNet allocated from IPAM |
| `private_dns_zones` | Optional | Custom Private DNS zones | Zones in the connectivity subscription |
| `firewall_rules` | Optional | Traffic that Azure Firewall lets through | Per-landing-zone rules (effective in corp under `production`) |
| `exemptions` | Optional | Policies that are not applied | Policy exemptions |
| `services` | Optional | Services the platform creates inside (`ai`, `data`, `databricks`) | AI services, data services, Databricks service (4.8) |
| `purchases` | Optional | Reservation purchases | Reservations (chapter 8) |
| `decommissioned` | Optional | No longer used | Moved to the decommissioned management group (chapter 9) |
| `removed` | Optional | Cancel | Deletes what was created (chapter 9) |

The mock landing zone definition is a good example of how to write a VNet.

From `config/landing-zones/sales-portal.yaml` (requests rewrite this file, so it is not linked).

```yaml
networks:
  japaneast:
    size: 22
    subnets:
    - name: snet-app
      size: 26
    - name: snet-data
      size: 27
    - name: snet-batch
      size: 24
    - name: snet-test
      size: 24
```

`subnets` are the subnets the platform creates (optional). Azure chooses the ranges from the free space in the VNet. Users can add and change
them on their own.
`size` is the size of the address range (the prefix length). You do not write the addresses themselves. The platform allocates a free
range from an IPAM (IP address management) pool. Because no person picks the ranges, the addresses of landing zones never overlap.

> **Try it**: Open the repository locally, temporarily delete the `budget` line of `config/landing-zones/sales-portal.yaml`, and run
> `uv run alzkit validate --strict`. Check that it reports a missing required item, then put the file back.
> The same validation runs in CI ("Validate config" in `.github/workflows/ci.yaml`) and when a request is submitted in the portal.

## 3. One run per landing zone, and the state

### 3.1 One stack, as many runs as there are landing zones

There is only one vending stack, `stacks/landing-zones`. The variable `name` says which landing zone it is.
The state (the file in which Terraform remembers what it created) is kept separately for each landing zone, as `<name>.tfstate` in the
container `tfstate-landing-zones`.

This was decided in [ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md). There are three reasons.
First, adding a landing zone needs only one definition file, so the request's PR, and what the reviewer reads, is just that file.
Second, failures stay small. If deleting the VNet of one landing zone fails, changes to other landing zones still go through.
Third, cancelling becomes a change of one line in the definition.

### 3.2 Which landing zones are handled

`uv run alzkit ci landing-zones` builds the list of landing zones that the pipeline handles
(`landing_zones` in [src/alzkit/ci.py](../../src/alzkit/ci.py)). The list contains two kinds:

- Those that have a definition file
- Those whose definition file is gone but whose state still holds resources (the apply deletes what is left)

The vending pipeline ([.github/workflows/vending.yaml](../../.github/workflows/vending.yaml)) narrows this further to the landing zones whose
definitions changed (`--changed-from`). Whether a definition changed is decided with `git diff --name-only --no-renames`. A renamed definition
counts both as a deleted definition and as an added one. A run in which no definition changed, such as when only the workflow file changed,
handles all of them (`select_landing_zones`).

```mermaid
flowchart TD
  M["The request's PR is merged"] --> SET["Settings<br/>plan or apply, changed landing zones"]
  SET -->|team definitions changed| EN["entra<br/>teams and app registrations"]
  SET --> LZ["One job per landing zone<br/>(in parallel; one failure does not stop the others)"]
  EN --> LZ
  LZ --> PU["purchases<br/>only landing zones with purchases"]
  PU --> RP["Report<br/>an Issue on failure"]
```

The vending pipeline does not start the platform pipeline (`landing-zone.yaml`). It does not touch other landing zones either.
Choosing which pipeline runs by the files that changed was decided in [ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md).
User requests are frequent, and applying the whole platform for each request would make both the wait and the impact of a failure large.
The platform pipeline, in its daily scheduled run at 03:37 (Japan time), applies all landing zones if the platform is deployed, and puts back
what was changed by hand to match the definitions.

### 3.3 Always run on the branch's latest content

Only the stacks whose definitions requests change (teams, vending, purchases of reservations) run on the latest content of the branch, not on the commit that started the workflow.

```yaml
  # Stacks that requests change (the ones both the platform and the vending pipeline apply)
  # always run on the latest content of the branch (in a PR, the PR's content).
  # So that a request merged after the run started is not rolled back by the old definition from when it started.
  # Other stacks use the commit that started the workflow (an empty value does that).
  CHECKOUT_REF: >-
    ${{ contains(fromJSON('["entra", "landing-zones", "purchases"]'), inputs.stack)
    && github.event_name != 'pull_request' && github.ref || '' }}
```

(Lines 56 to 62 of [.github/workflows/terraform.yaml](../../.github/workflows/terraform.yaml). The comments are in Japanese in the file.)

For example, suppose a landing zone's request is merged after the daily run has started. If the daily run applied that landing zone with
the definition from the commit it started on, it would undo the change that was just merged. Running on the latest content prevents this.
The same would happen with a team's definition (an application that was just registered) and with the purchases of reservations, so they are handled the same way.

### 3.4 Plan and apply

`uv run alzkit ci vending-mode` decides whether to plan or apply (`vending_mode` in [src/alzkit/ci.py](../../src/alzkit/ci.py)).
It applies only on a merge into `main`, and only when the platform is deployed. Requests merged while the platform is not deployed are
applied together by the platform pipeline the next time the platform is deployed.

### 3.5 Resource provider registration

Registering a resource provider makes an Azure service usable in a subscription. The vending stack registers, in the vended subscription,
the providers listed in `resource_providers` of `landing-zones` in [config/stacks.yaml](../../config/stacks.yaml)
(`azapi_resource_action.provider` in `main.tf`). What each stack registers is written in the configuration, and a plan check rejects
registrations not in the list. This was decided in [ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md). A registration makes
the service usable in that subscription, so it should not grow silently. Registrations are never undone.

The stack also registers one feature, encryption at host (`EncryptionAtHost`). The platform's guardrails require encryption at host for virtual
machines, so without it not a single virtual machine could be created in a vended subscription.

## 4. What vending creates

### 4.1 Subscription

If the definition has no `subscription_id`, the stack creates a subscription alias, which creates a new subscription.

```hcl
resource "azapi_resource_action" "subscription" {
  count = local.create ? 1 : 0

  type        = "Microsoft.Subscription/aliases@2021-10-01"
  resource_id = "/providers/Microsoft.Subscription/aliases/${local.root_id}-${var.name}"
  method      = "PUT"

  body = {
    properties = {
      displayName = "${local.root_id}-${var.name}"
      workload    = try(local.definition.workload, "Production")
    }
  }
  # The run records are public, so the billing scope is not shown.
  sensitive_body = {
    properties = { billingScope = sensitive(data.azapi_resource.billing[0].output.scope) }
  }
```

(Lines 147 to 163 of [stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf))

- It only creates; it never deletes. Even when the platform is rebuilt, the same subscription keeps being used under the same name.
- The ID of the billing scope (`billingScope`) is not made public, so it is not in the settings files. Seeding keeps the one chosen in the initial setup
  in a tag of the state resource group, and the stack reads it from there. Seeding also gives the vending identity the role that can create subscriptions
  in that billing scope ([OPS-004](../operations/OPS-004-vending.en.md)).
- The flow that creates new subscriptions has been verified live (Microsoft Customer Agreement): it goes from the merge to the live tests in one
  run (2026-12-26). The apply has two phases. It first creates only the subscription, waits until the permissions of the vending identity take
  effect, and then creates the rest ([DES-006](../design/DES-006-vending.en.md)).
- To use an existing subscription, a person assigns Owner of that subscription to the vending identity (`vending`) once.

### 4.2 Placement

The stack places the subscription in the management group named by `management_group` in the definition (`azapi_resource.placement`).
With `decommissioned: true`, it places it in the decommissioned management group. When the placement changes, the subscription first goes back
to the top-level management group and is then placed in the new one. Placing it in the new one first makes deleting the old placement fail,
which was found in the live environment (comment in `main.tf`).

### 4.3 Who uses it

One item of `access` is a pair of a principal and a role. The principal is written in one of three ways.

| How it is written | Who gets the role |
|:--|:--|
| `team: <team>` | The team's security group (chapter 6) |
| `application: <team>/<app>` | The service principal of the team's app registration |
| `principal_id: <object ID>` | An Entra ID group, user or service principal |

There are only three roles: `owner`, `contributor` and `reader`. The name of each assignment is made with `uuidv5` from the landing zone name,
the principal and the role. Because the name is known at plan time, every run produces the same assignments.
A team or app added in the same request does not exist in Entra ID yet when the PR is planned, so that assignment does not appear in the plan.
After the merge, the team stack runs first, so the assignment is made.

### 4.4 Budget and common settings

The stack creates the budget `budget-<name>`. It e-mails the owner (`owner`) when the month-end forecast exceeds 100% and when the actual cost
exceeds 80% and 100%. It does not stop billing. Azure does not allow a budget on a newly created subscription for 48 hours, so there it is
added by the first apply after 48 hours have passed (the daily scheduled run, for example).

The common settings placed in every subscription (Defender for Cloud plans and contacts, sending the activity log, service health alerts) are
placed by the module [modules/subscription-settings](../../modules/subscription-settings/main.tf). It is the same part as for the platform
subscriptions ([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)).

### 4.5 Network

When `networks` is written, the stack creates one VNet per region. The overall network design is covered in LRN-004 (network), so here
only the parts that concern vending are listed.

- Addresses are allocated from an IPAM pool. For subnets too, only the size is given, and Azure picks the range from the free space in the VNet.
- The size can be enlarged through a request, but not reduced ([ADR-0046](../adr/ADR-0046-vnet-growth.en.md)).
- A `corp` VNet joins an AVNM (Azure Virtual Network Manager) network group and is connected to the hub.
  The connection comes 1 to 2 minutes after the apply.
- In a VNet with `ai: true` (corp only, /21 or larger), the platform creates subnets for agents (`snet-agents`, /24), for MCP servers
  (`snet-mcp`, /26), for private endpoints (`snet-pe`, /26) and for the AI gateway (`snet-gateway`, /27) ([ADR-0012](../adr/ADR-0012-ai-workloads.en.md),
  [ADR-0045](../adr/ADR-0045-ai-workload-network.en.md)).
- The inside of the VNet (adding subnets or NSG rules) is the part users may change. After creation, the VNet itself is not compared for drift.
  Only the size, the DNS servers, the route table attached to the platform's subnets, and the tags stay owned by the platform
  (`azapi_update_resource` in network.tf).

### 4.6 Policy exemptions

One item of `exemptions` becomes one policy exemption ([exemptions.tf](../../stacks/landing-zones/exemptions.tf)).

- The target is written as `assignment: <management group>/<assignment name>`. If you write an assignment that does not exist, or a policy
  reference ID that is not in the assignment, the plan fails. You find out before the merge.
- Writing `mcsb` (the policies behind Defender for Cloud recommendations) instead of an assignment applies the exemption to the MCSB assignments.
- The scope can be narrowed with `resource_group` and `resource`. The platform's policy is that narrower is better.
- With `expires`, the exemption is effective until the end of that day (UTC) and is deleted by the next run after that. From 30 days before the
  expiry, the daily run reports it in an Issue (label `exemptions`).
- Only the vending identity can create exemptions. The owner of the subscription (the user) cannot make a management group assignment the
  target of an exemption, so users cannot create them on their own.

### 4.7 Private DNS zones and firewall rules

The zones in `private_dns_zones` are created not in the user's subscription but in the connectivity subscription, and are linked to all hubs and
to this landing zone's VNets ([ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md)). Owners and contributors get, per zone,
a role that lets them register records.

`firewall_rules` go into the firewall policy as a per-landing-zone rule collection group `rcg-lz-<name>` (priority 20000).
Only the `production` configuration has a firewall, so in `free` they have no effect even if written.

### 4.8 Services the platform creates inside (AI services, data services and Databricks)

Normally the users create what is inside a subscription. Only what is written in `services` is created by the platform, which also keeps
its configuration afterwards ([services.tf](../../stacks/landing-zones/services.tf),
[data-service.tf](../../stacks/landing-zones/data-service.tf), [databricks.tf](../../stacks/landing-zones/databricks.tf)). The ones that
exist now are `ai`, `data` and `databricks`.

AI services (`ai`, [ADR-0053](../adr/ADR-0053-ai-service.en.md)):

- In `rg-<name>-ai`, the platform creates Microsoft Foundry and what is behind it (data stores, keys, monitoring), the AI gateway
  (API Management), and the container registry. The contents are in [modules/ai-service](../../modules/ai-service/main.tf).
- `shared: true` is the shared set, of which the company has only one. The teams that use it are written in `ai` of the team definition.
  Other landing zones reach it through the firewall, so it can be placed only in a configuration with a firewall.
- Without `shared`, the set is dedicated to that landing zone. The teams that use it are written in `services.ai.users`.
- Each team gets one Foundry project. The roles of the members, the apps that can use it, and the monthly cost limit belong to the project.
- The names are decided at creation (they change if the set is deleted and created again). The team page of the portal reads the current
  endpoints from Azure and shows them.

Data services (`data`, [ADR-0054](../adr/ADR-0054-data-service.en.md)):

- In `rg-<name>-data`, the platform creates a Microsoft Fabric capacity (an amount of compute) and one workspace for each team. The contents
  are in [modules/data-service](../../modules/data-service/main.tf). Shared and dedicated work in the same way as the AI services.
- Fabric is a SaaS operated by Microsoft. It does not go inside a VNet; who can use it is decided by Entra ID sign-in and roles.
- When it runs only in set hours on weekdays, there is no charge while it is stopped. When a request is approved while it is stopped, the
  pipeline starts it only when needed, creates what is needed, and puts it back ([capacity.py](../../src/alzkit/capacity.py)).

Databricks (`databricks`, [ADR-0055](../adr/ADR-0055-databricks-service.en.md)):

- In `rg-<name>-databricks`, the platform creates a serverless workspace and the closed storage for the data, and for each team one catalog
  (the place for data) and one SQL compute. The contents are in [modules/databricks-service](../../modules/databricks-service/main.tf).
- The storage is made with the same part as the AI services ([modules/encrypted-storage](../../modules/encrypted-storage/storage.tf)). Access
  with keys is turned off, the data is encrypted with the company's own key, and a network security perimeter closes it.
- The settings inside are created by the vending identity as an administrator of the Databricks account. Only the first time the company uses
  Databricks, a person makes it that administrator. The pipeline creates the workspace first, waits for that work, and then creates the rest
  ([databricks.py](../../src/alzkit/databricks.py)).

### 4.9 Agent project

So that the configuration advice and questions agents can read this subscription, the stack creates a project `lz-<name>` inside Foundry
([agents.tf](../../stacks/landing-zones/agents.tf)). The project's managed identity gets only Reader on this subscription.
The agents read Azure with this identity, so a user's agent can read only inside the user's own subscription.
The read scope was decided in [ADR-0011](../adr/ADR-0011-agent-read-scope.en.md), and the split into projects in
[ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md). When the read scope is set by the identity's role rather than by instructions,
the agent cannot read outside its permissions, whatever it answers.
For decommissioned landing zones, the project is deleted.

## 5. Users become Owner of the subscription

In vending, users (the owner's team) are normally given Owner of the subscription.
This was decided in [ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md). If every grant of access needed a request, users would
wait and platform administrators would approve more. Making the subscription the unit you hand over, and enforcing the rules with policies,
is easier for both.

It can be handed over because there are things an Owner still cannot cross:

- Policies are assigned to management groups, and the owner of a subscription cannot change them.
- Creating an exemption needs permissions on the assignment itself, which the owner does not have. Exemptions are written in the definition and requested.

What goes into the state is also split into three groups.

| Group | What | When users change it |
|:--|:--|:--|
| The platform keeps managing it | Placement, the role assignments written in the definition, budget, Defender for Cloud, activity log, service health alerts, network group membership, Private DNS zone links | The daily run puts it back to match the definition |
| Created once and handed over | VNet, subnets, NSGs | Not put back (the VNet's size and DNS servers, the attached route table, and the tags are put back) |
| The user's own | Resources users create, role assignments users add | Not touched. Not put in the state |

If users' resources were in the state, every change users make would become a difference from the platform. The platform looks only at what it created.

## 6. Teams and app registrations

### 6.1 Team definitions

A team is an Entra ID security group. When you give a team access to a landing zone, it applies to all members.
The definition is `config/teams/<name>.yaml`, the schema is [schemas/team.schema.json](../../schemas/team.schema.json), and the design is
[DES-008](../design/DES-008-teams.en.md).

| Item | Meaning |
|:--|:--|
| `display_name`, `description` | Display name and description |
| `admins` | Team administrators (UPNs or object IDs of people in the tenant). They can add and remove members in the portal without a request |
| `applications` | App registrations. Redirect URIs such as `web_redirect_uris`, and `federated_credentials` (a GitHub Actions environment or a managed identity) |
| `ai`, `data`, `databricks` | Use the services shared in the company as this team (4.8). In `ai`, you can also write the monthly cost limit and the apps that use it |

### 6.2 What the entra stack creates

[stacks/entra/main.tf](../../stacks/entra/main.tf) creates them with Microsoft's `msgraph` provider.

- For each team, a security group `<root_id>-team-<name>`
- For each app, an app registration (unique name `<root_id>-app-<team>-<app>`), a service principal and federated credentials.
  No secrets and no certificates are created
- The owners of the group are this stack's identity (`directory`) and the portal's identity. The portal's identity can change only the members of team groups
- Terraform does not manage the group's members. Team administrators change them on the portal's "Teams" screen

This was decided in [ADR-0038](../adr/ADR-0038-teams-in-entra.en.md). Members come and go often, and sending each change through a PR and an
approval would make users wait. Only the shape of the team (who the administrators are, which apps exist) is decided by the definition and
approval; members are left to the team administrators.

The Microsoft Graph permissions given to the `directory` identity are set by seeding (`GRAPH_PERMISSIONS` in
[src/alzkit/seed.py](../../src/alzkit/seed.py)). They are permissions such as `Application.ReadWrite.OwnedBy` and `Group.Create`, which can change
only what the identity itself owns.

### 6.3 How it connects to landing zones

The vending stack does not read the entra state. It looks up the team's group and app in Microsoft Graph by the unique name (`uniqueName`)
that the naming rule decides (`data "msgraph_resource" "team"` and `"application"` in `main.tf`). Because the stacks are not connected through
state, rebuilding one does not break the other.

In a run where team definitions changed, the vending pipeline runs the entra stack before the vending stack
(`runs_teams` in `src/alzkit/ci.py`). Even if one request adds a team and gives that team access to a landing zone, after the merge the
assignment is made when the group already exists.

![On the Teams screen, add a member and check the subscriptions the team can use](../../portal/public/media/teams.en.gif)

### 6.4 Take care when deleting

- When a group is deleted, its members and role assignments do not come back. A plan check
  ([tests/plan/test_destroy_guard.py](../../tests/plan/test_destroy_guard.py)) stops changes that remove teams or apps. In the same PR,
  write a permission with an expiry date in [config/destroy-allowlist.yaml](../../config/destroy-allowlist.yaml).
- A deleted app stays in "Deleted items" for 30 days, and during that time no app can be created with the same unique name. If you put it back
  in the definition, the entra stack first deletes the remaining one completely and then creates it. The application ID changes.
- Normally, the entra stack is not destroyed when the platform is destroyed (`destroy: on_request` in `config/stacks.yaml`).

### 6.5 Account creation

When a person joining a team has no account in the tenant, a team administrator requests "Account creation". This does not become a PR.
After approval, when the requester receives it, the portal creates the account in Entra ID and shows the first password once, only to the requester.
Platform administrators never see the password (10.6 of [DES-008](../design/DES-008-teams.en.md)).

## 7. Requests become PRs

### 7.1 The path

The portal has no permission to change the platform or landing zones. A request becomes a PR that changes configuration files, and goes through
the same checks, plan, approval and apply as a PR made by hand. This was decided in
[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md). With a single path for changes, every change gets the same checks and
records, and what a compromised portal could change with PRs is limited to the configuration files.
Apart from PRs, all it can do is add and remove team members, create accounts, and start a deploy, a destroy or a retry with the contents of `main`.

```mermaid
sequenceDiagram
  actor U as User
  participant P as Portal
  participant G as GitHub
  actor A as Platform administrator
  U->>P: Request (the form is built from the schema)
  P->>P: Same validation as CI
  P->>G: Branch, commit, PR
  G->>G: Checks and plan
  A->>P: Approve
  P->>G: Merge the PR
  G->>G: The vending pipeline applies
  P-->>U: Progress
```

- The PR title is `request <number>: <kind> (<target name>)`, written in Japanese (ADR-0048 keeps the text of PRs made from requests in Japanese). The body contains only the number, the kind, the target file, the estimate (for reservation purchases)
  and a link to the request's screen in the portal. The requester's name and reason are kept only in the portal's records and are not put in the
  repository (`_send` in `src/alzportal/requests.py`).
- Only requests that are "Waiting for approval" (all checks passed) can be approved. The portal merges with squash, naming the head commit of the
  PR at the time of approval. Who approved is written in the portal's records before the merge.
- A landing zone (or team) can have only one request in progress. If two overlap, the one merged later stops.
- Do not merge or close a request's PR directly in GitHub. The portal's records would then not show who approved ([OPS-004](../operations/OPS-004-vending.en.md)).

![A user requests vending and follows its progress](../../portal/public/media/request.en.gif)

### 7.2 Kinds of request

The kinds of request are in `KINDS` in [src/alzportal/request_kinds.py](../../src/alzportal/request_kinds.py). A kind is decided by which items of which file it changes.
Only questions are not in `KINDS`; `ask` in `src/alzportal/requests.py` handles them.

| File it changes | Kinds |
|:--|:--|
| Landing zone definition | Subscription vending, VNet vending and expansion, Access grant, Budget change, Display name and owner change, Policy exemption, Defender for Cloud plan change, Reservation purchase, Private DNS zone creation, Firewall opening, AI services, Data services, Databricks service, Subscription decommissioning |
| Team definition | Team creation, Team change, App registration, Use AI, Use data, Use Databricks |
| (not a PR) | Account creation, questions |
| Platform settings (`config/settings.yaml`) | Address reservation and release, Platform settings, Platform-wide exemptions, Common firewall rules, Platform configuration |

The platform settings kinds are covered in LRN-009 (portal operations). Cancelling a landing zone (`removed`) is not a kind of request.
It deletes VNets and more, so a platform administrator does it with a PR.

### 7.3 Guarding what the portal can change

A PR that the portal's GitHub App was involved in fails at the first step of CI if it changes anything other than `config/landing-zones/`,
`config/teams/` and `config/settings.yaml`. This check is written directly in the workflow file, and the App has no permission to change workflow files.

```bash
          changed="$(git diff --name-only --no-renames origin/main...HEAD)"
          outside="$(grep -v -e '^config/landing-zones/' -e '^config/teams/' -e '^config/settings\.yaml$' <<< "$changed" || true)"
          if [ -n "$outside" ]; then
```

(Lines 55 to 57 of [.github/workflows/ci.yaml](../../.github/workflows/ci.yaml))

This check is effective only when `main` is protected and a PR and a passing `Static checks` are required. Setting up the protection is part of the
initial setup (LRN-008 (operations)).

## 8. Reservation purchases

A reservation means buying a fixed period in advance to pay less than pay-as-you-go. You write it in `purchases` in the landing zone definition and
send it through request and approval like any other change. This was decided in [ADR-0037](../adr/ADR-0037-reservation-purchases.en.md).

- The `purchases` stack ([stacks/purchases/main.tf](../../stacks/purchases/main.tf)) does the buying. After the vending stack, it runs once for
  each landing zone that has purchases.
- The identity that buys is the dedicated `purchasing`. The vending stack gives it the Reservation Purchaser role directly, only on subscriptions
  that have purchases ([purchases.tf](../../stacks/landing-zones/purchases.tf)). It was found live that Azure does not let a role inherited from
  above buy.
- A reservation is a transaction that cannot be undone. Items that were written cannot be changed or deleted. A plan check
  ([tests/plan/test_purchases.py](../../tests/plan/test_purchases.py)) refuses it. To buy more, add a new item.
- The total of new purchases in one request has a limit (`purchases` in `config/settings.yaml`; currently 300,000 yen). The PR plan compares it with
  an estimate from retail prices, and the plan right before the apply compares it with Azure's quote.
- The `purchases` stack is not destroyed when the platform is destroyed (`destroy: never`). This is so that a rebuilt platform does not count reservations that
  were already bought as new purchases.

## 9. Decommissioning and cancelling

| | Decommission (`decommissioned: true`) | Cancel (`removed: true`) |
|:--|:--|:--|
| Request | "Subscription decommissioning" | None (a platform administrator submits a PR) |
| Subscription | Moves to the decommissioned management group | Goes back directly under the top-level management group |
| Users' resources | Not deleted. New resources can no longer be created | Those in other resource groups are not deleted. Those placed in the network resource group are deleted with it. If anything that uses the VNet remains, deleting the VNet fails |
| What the platform created | Stays (the agent project and exemptions are deleted) | Role assignments, budget, VNets, the AI services, data services and Databricks service (with the data in them) and more are deleted |

To undo a decommissioning, delete the `decommissioned: true` line.

To cancel, merge the definition with `removed: true`, and delete the file after the deletion has finished. `modules/config` treats a definition with
`removed: true` as "no definition", so the stack deletes what it created.

If you delete the definition file without writing `removed: true`, the plan check fails with "deletion without permission" for a landing zone that has a VNet.
This guard keeps the VNet from being deleted when the file is deleted by mistake.

## 10. Mock users and the sample app

Some problems are found only by working with a user's permissions. A person's account cannot be automated because of multi-factor
authentication, so the mock user was made a team's app ([ADR-0019](../adr/ADR-0019-mock-users-and-sample-apps.en.md)).

- There is a mock landing zone `sales-portal` and the app `web` of its team `sales-portal`. The app has a federated credential that trusts this
  repository's GitHub Actions environment `sample-sales-portal`. The `access` of the landing zone definition gives this app Owner.
- The sample app is in [samples/](../../samples/README.md), written with Bicep and the Azure CLI. It stands for code that users own themselves.
- Start the workflow [samples.yaml](../../.github/workflows/samples.yaml) by hand and choose `deploy`, `check` or `destroy`.
  While the virtual machine runs it costs about 13 yen per hour, so delete it with `destroy` after checking.
- The scenario of the check and its results are recorded in [OPS-005](../operations/OPS-005-end-to-end-check.en.md).

## 11. When something goes wrong

From the table in [OPS-004](../operations/OPS-004-vending.en.md), the common ones.

| What happens | Cause and what to do |
|:--|:--|
| The placement (`placement`) keeps failing with `AuthorizationFailed` | The vending identity is not Owner of the existing subscription. Assign Owner and rerun the job |
| Creating the subscription fails with `SubscriptionCountReachedLimit` | The billing account's limit on the number of subscriptions. Use an existing one, or ask Azure support to raise the limit |
| The plan fails with `Resource not found` for `data.azapi_resource.exempted_assignment` | The exemption's `assignment` names an assignment that does not exist |
| The plan check fails with "deletion without permission" | `removed: true` was not written for a cancellation |
| Approval shows "Could not merge the pull request" | After the request, the same file was changed by another PR. Reject it and ask the requester to submit again |
| Team members cannot be changed in the portal (403) | The portal's identity is not an owner of that group. In the Entra admin center, add the portal's identity to the owners |

## Check your understanding

```quiz
? What is the main reason the vending state is kept separately for each landing zone?
- Terraform cannot keep more than 100 resources in one state
+ So that a failure in one landing zone does not stop changes to the others, and adding or cancelling needs only a change to the definition file
- Each landing zone uses a different Azure tenant
> This was decided in ADR-0026. With one state, a failure to delete one VNet would stop the apply of every landing zone. With separate states, a request's PR is a single definition file, and cancelling is the single line removed: true. Terraform limits and tenants have nothing to do with it.
```

```quiz
? A landing zone request was merged while the daily run was in progress. Why do the stacks whose definitions requests change run on the latest content of the branch?
- Because the plan is faster on the latest content
- To behave the same as the other stacks
+ Because applying with the old definition from when the run started would undo the request that was just merged
> As the comment on CHECKOUT_REF in terraform.yaml says. Only the stacks whose definitions requests change (teams, vending, purchases of reservations) run on the latest content of the branch. The other stacks run on the commit that started the run, so it is not about matching them.
```

```quiz
? Why can users not remove the platform's guardrails even though they are Owner of the subscription?
- Because they are given a custom role that removes policy operations from Owner
+ Because policies are assigned to management groups, and creating an exemption also needs permissions on the assignment, which the subscription owner does not have
- Because the portal blocks all of the users' Azure operations
> As in ADR-0033, what is handed over is the built-in Owner. The limits are set by management group policies. Exemptions are written in the landing zone definition, requested, and created by the vending identity. The portal has no part in users' Azure operations.
```

```quiz
? In one request you added a new team and gave that team access to a landing zone. Why does the PR's plan not show the role assignment for that team?
+ Because the team's group does not exist in Entra ID yet, and the vending stack skips assignments for teams it cannot find in a PR plan
- Because the vending stack cannot read the entra state
- Because access for teams is given by hand after the merge
> The vending stack looks up groups in Microsoft Graph by unique name. At PR time the group does not exist yet, so the assignment is skipped. After the merge, the vending pipeline runs the entra stack first, so the assignment is made when the group exists. The entra state is never read by design.
```

```quiz
? You deleted the definition file of a landing zone you no longer use, without writing removed: true, and opened a PR. What happens for a landing zone that has a VNet?
- Because there is no file, the pipeline does not handle that landing zone, and nothing happens
- The whole subscription is deleted
+ The plan check fails with "deletion without permission", and the VNet is not deleted
> A landing zone whose definition is gone but whose state still holds resources is in the list, and the apply tries to delete them. To prevent accidental deletion, tests/plan/test_destroy_guard.py stops deletions without removed: true. The subscription itself is never deleted in any case.
```

## Summary

- Vending starts from one definition file. The schema sets the items and the ranges of values, and CI and the portal apply the same validation.
- There is one stack, run with a separate state for each landing zone, in parallel. Requests handle only the landing zones that changed.
- Users are given Owner, and the limits are kept by management group policies. The state holds only what the platform created.
- A team is a security group, and team administrators change its members. Vending looks up teams and apps by unique name and gives them roles.
- A request becomes a PR and goes through checks, approval (the merge) and the pipeline's apply. The portal can change only fixed configuration files.

## Learn more

- [DES-006 Detailed design (vending)](../design/DES-006-vending.en.md): design of the definition items, runs and state, network, cancellation and reservation purchases
- [DES-008 Detailed design (teams and app registrations)](../design/DES-008-teams.en.md): team definitions, what is created, permissions, the portal's Teams screen
- [OPS-004 Vending procedures](../operations/OPS-004-vending.en.md): approving, vending, changing, decommissioning, cancelling, and what to do when something goes wrong
- [OPS-005 End-to-end check](../operations/OPS-005-end-to-end-check.en.md): the scenario checked with mock users and the sample app, and its results
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md): portal requests become PRs
- [ADR-0012](../adr/ADR-0012-ai-workloads.en.md): where AI workloads go, and VNets for AI
- [ADR-0019](../adr/ADR-0019-mock-users-and-sample-apps.en.md): mock users and the sample app
- [ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md): each stack declares its resource providers
- [ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md): one run per landing zone
- [ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md): split the pipelines by who makes the change
- [ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md): users become Owner of the subscription
- [ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md): split agents by Foundry project
- [ADR-0037](../adr/ADR-0037-reservation-purchases.en.md): reservation purchases
- [ADR-0038](../adr/ADR-0038-teams-in-entra.en.md): teams as Entra ID groups
- [GUIDE-001 Using the portal](../guide/GUIDE-001-portal.en.md): the request and team screens from the user's side
