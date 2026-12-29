---
id: LRN-001
title: Overview and philosophy
status: approved
updated: 2026-12-29
summary: What this platform is, and why it has this shape. The always-on part, stacks, profiles, and principles
minutes: 30
source_hash: "893a907e67c3"
---

# Overview and philosophy

This chapter explains the overall shape of the platform, and the thinking that decided that shape.
Every time platform administrators change a setting or add a new part, they judge for themselves whether the change fits the rules.
Here you first get the map and the yardstick for that.

## What you will learn in this chapter

- You can explain what this platform does and what it does not do
- You can explain what remains after the platform is destroyed, and why
- You can explain the order of the stacks, and the difference between the `free` and `production` profiles
- You know the principles (azapi only, requests become PRs, the canary hierarchy first, no secrets, and so on) and where the ADRs that decided them are
- You know which chapter covers which topic in depth

Prerequisites: none

## 1. What this platform is

This repository builds and operates an Azure **platform** with Terraform.
The platform is the part that all workloads share: management groups, policies, the hub network, and the logging platform.
In Microsoft's terms, it is called the "platform landing zone".

On top of the platform, the company's **users** (teams that run workloads) start using Azure through self-service.
Users request in the portal and receive **vending**. Vending means preparing a subscription and its set
(placement in a management group, permissions, budget, VNet, and so on) in response to a request.

The target is one Azure tenant. Because it is an environment for learning and verification, the platform is built and destroyed many times.
Still, the design and operations are held to the same level as production (chapter 2 of the [requirements specification](../requirements/REQ-001-requirements.en.md)).

| What this platform does | What this platform does not do |
|:--|:--|
| Builds the management group hierarchy and assigns the ALZ policies with a pinned version | Build, run, or delete users' workloads (except the AI services, data services, and Databricks service created by request) |
| Places the hub network, Private DNS, and the logging platform, and configures Defender for Cloud | Use external modules (such as AVM) |
| Vends subscriptions in response to requests | Change Azure directly from the portal |
| Deploys and destroys the whole platform from the portal's screen for administrators | Store secrets or certificates |
| Shows costs, security, and compliance in the portal | Handle several tenants with one repository |

Destroying the platform does not delete the vended subscriptions themselves. Only what the platform created (connections, roles, budgets, and so on) is removed
([ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.en.md)).
The subscriptions go back directly under the top management group (`placement` in [stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf)).
Workloads that users created in other resource groups are not touched. The network resource group of a landing zone, and the AI services,
data services, and Databricks service created by request, are deleted together with their data and whatever users placed in them.

The sample app in `samples/` is used for end-to-end checks. It is not part of the platform.

## 2. The always-on part, and a platform you can build and destroy

The whole is split into two: the **always-on part** and the **platform**.
This was decided in [ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.en.md).

- The **always-on part** is the part that remains when the platform is destroyed. It holds the storage for the state, the CI identities, and the self-service portal.
- The **platform** is the part you can build all at once and destroy all at once.

The always-on part is placed in the **control plane subscription**, pointed to by `control_plane.subscription_id` in `config/platform.yaml`.
This subscription is not put into the platform's management group hierarchy.

```mermaid
flowchart LR
  subgraph always["Always-on part (remains when the platform is destroyed)"]
    state["State and CI identities"]
    portal["Portal"]
    top["Top management groups"]
  end
  subgraph platform["Platform (built and destroyed all at once)"]
    hier["Hierarchy and policies"]
    mgmt["Logs and security"]
    net["Hub network"]
    kept["Stacks that normally stay<br>Log export destination, teams, reservation purchases"]
  end
  lz["Vended subscriptions"]
  repo["Repository"]
  portal -- "Turns requests into PRs" --> repo
  repo -- "Pipelines (OIDC)" --> platform
  repo -- "Pipelines (OIDC)" --> lz
  portal -. "Reads only" .-> platform
  hier -- "Policies" --> lz
```

### Why split them

There are three reasons.

1. Even when the platform is destroyed, the portal, the records of requests, the documents, and the means to rebuild the platform remain.
2. The portal does not depend on the platform, so you can start building from a state with no platform, by operating the portal.
3. Destroying is separated from the path of everyday changes. A mistake in the settings cannot delete everything.

In exchange, the platform's policies do not apply to the control plane subscription.
Rules such as tags and regions are kept by the always-on part's stacks themselves, and checked by live specs.

### What remains after the platform is destroyed

What remains is not only the always-on part. Inside the platform, too, there are stacks that a normal destroy leaves, and a stack that is always left.
`layer` and `destroy` in [config/stacks.yaml](../../config/stacks.yaml) express this distinction.

```yaml
# identity:       The name of the CI identity used for apply. The same as the name of the GitHub environment
# layer:          control-plane = the always-on part (kept when the platform is destroyed)
#                 landing-zone  = the platform (deployed and destroyed all at once)
#                 portal        = the portal (placed in the always-on part. The portal's pipeline deploys it)
# resource_types: The resource types this stack may create, change, and delete.
#                 If the plan has any other type, the plan checks fail
# resource_providers: The resource providers this stack registers in the target subscription.
#                 If the plan has any other registration, the plan checks fail
# destroy:        What happens when the platform is destroyed. If not written, the stack is destroyed.
#                 on_request = normally kept, and destroyed only when "Also delete what normally stays" is chosen
#                 never      = not destroyed (a stack that holds things that cannot be undone)
```

(lines 3 to 13 of [config/stacks.yaml](../../config/stacks.yaml))

| What remains | Who creates it | Category | Why it is kept |
|:--|:--|:--|:--|
| The storage for the state, the first identities (plan, bootstrap, directory, management, vending, the portal) | Seeding | Always-on part | The base of the pipelines. Without it, nothing can run |
| The top management groups `<root_id>` and `<root_id>-canary` | Seeding | Always-on part | Where the platform is placed. The pipelines' permissions are limited to these two |
| The remaining CI identities, the state location for each stack, role assignments | The `bootstrap` stack | Always-on part (`control-plane`) | Used by the later stacks |
| The portal | Seeding (its location) and the `portal` stack | Always-on part (`portal`) | Runs without the platform, and is the entry point that starts the platform deployment |
| The immutable export destination for logs | The `log-archive` stack | Platform (`destroy: on_request`) | Audit logs. A rebuilt platform keeps using the same export destination |
| Teams and app registrations (Entra ID) | The `entra` stack | Platform (`destroy: on_request`) | Deleting a group loses its members and role assignments |
| Reservation purchases | The `purchases` stack | Platform (`destroy: never`) | A reservation is a transaction that cannot be undone. So that a rebuilt platform does not treat reservations already bought as new purchases |

**Seeding** is the initial setup done only once, with a person's permissions. It is done on the setup screens, started from the public introduction page
(on the command line, `uv run alzkit seed apply`). It creates the base the pipelines need to run. [LRN-006](LRN-006-pipelines-and-identities.en.md) covers it in detail.

The portal's "Architecture diagram" reads the management groups, subscriptions, network, and main resources from the live environment and draws them.
Each element shows a state such as Healthy, Drifted, or Not deployed, so you can see how much of the platform exists right now.

![Viewing the state of management groups, subscriptions, and the network in the architecture diagram](../../portal/public/media/diagram.en.gif)

## 3. Stacks, and their order

A **stack** is a unit of Terraform with its own state. Under `stacks/`, there is a directory for each stack.
The state is split per stack so that a failure or a mistaken operation in one stack does not reach the other stacks
(decided in [ADR-0003](../adr/ADR-0003-stacks-and-identities.en.md)).

The list of stacks is [config/stacks.yaml](../../config/stacks.yaml). The pipelines deploy from the top down, and destroy from the bottom up.

```mermaid
flowchart LR
  b["bootstrap<br>Always-on part"] --> c1["management-groups-canary<br>Hierarchy"]
  subgraph canary["Canary hierarchy"]
    c1 --> c2["policy-canary<br>Policies"]
  end
  c2 --> p1["management-groups<br>Hierarchy"]
  subgraph prod["Production"]
    p1 --> p2["log-archive<br>Log export destination"] --> p3["management<br>Management"] --> p4["connectivity<br>Connectivity"] --> p5["policy<br>Policies"]
    p5 --> p6["entra<br>Teams"] --> p7["landing-zones<br>One per landing zone"] --> p8["purchases<br>Reservation purchases"]
  end
```

| Stack | What it holds | Identity used for apply | When the platform is destroyed |
|:--|:--|:--|:--|
| `bootstrap` | The state location for each stack, the CI identities and their trust, role assignments | bootstrap | Kept (always-on part) |
| `management-groups-canary` | The canary hierarchy. The same structure as production, with no subscriptions in it | bootstrap | Destroyed |
| `policy-canary` | Assigns the ALZ policies to the canary hierarchy | governance | Destroyed |
| `management-groups` | The production hierarchy, and the placement of the platform subscriptions | bootstrap | Destroyed |
| `log-archive` | The immutable export destination for logs | management | Kept |
| `management` | The log workspace, data collection rules, notifications, budgets, Defender for Cloud settings, Sentinel | management | Destroyed |
| `connectivity` | AVNM, the IPAM pools, the hub VNet, Private DNS zones. In `production`, also Firewall and more | connectivity | Destroyed |
| `policy` | Assigns the policies verified in the canary hierarchy to the production hierarchy | governance | Destroyed |
| `entra` | Team groups and app registrations | directory | Kept |
| `landing-zones` | Vending. One state per landing zone | vending | Destroyed |
| `purchases` | Reservation purchases. One state per landing zone that has purchases | purchasing | Kept |
| `portal` | The portal app, sign-in settings, the job for scheduled notifications, and more | portal | Kept (always-on part) |

Each part of the order has a reason.

- **The canary hierarchy comes first.** Changes that target management groups (the hierarchy, policies) go into the canary hierarchy, which has the same structure as production, first.
  Only after they pass the live specs do they move on to production ([ADR-0027](../adr/ADR-0027-canary-first.en.md)).
- **Policies come after the platform's resources.** Policies refer to the log destination and the Private DNS zones, and protect them from deletion.
  The order makes the resources exist first and the policies go away first ([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).
- **Vending comes after policies.** Vended subscriptions are covered by the policies from the moment they are created.

Stacks do not read the state of other stacks. Values are either resource IDs built from the naming rules, or read from the live environment.
The state contains values that may be sensitive, so the reading side is not given permission to read the whole state of the other stack.

For each stack, the resource types it may handle (`resource_types`) and the resource providers it registers (`resource_providers`) are written down.
If the plan has anything else, the plan checks fail ([ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md),
[DES-002](../design/DES-002-control-plane.en.md)). This makes what a stack handles and what it registers a subject of review and checks.
Registering makes that service usable in that subscription. It is not something that should grow silently.

## 4. Settings, profiles, and toggles

### Two input files

The input for the whole platform is written in two files.

| File | What it holds | How it is changed |
|:--|:--|:--|
| [config/platform.yaml](../../config/platform.yaml) | The tenant, the platform subscriptions and the control plane subscription, the repository, whether new subscriptions can be created | A PR, and running seeding again |
| [config/settings.yaml](../../config/settings.yaml) | Regions and address spaces, budgets, notification recipients, common tags, the platform configuration (profile and toggles), and more | A request in the portal (can also be changed by a PR) |

What is decided at seeding is separated from what is changed in operations. Requests in the portal can change only the latter.
The repository is public, so anyone can read the values written here. Secrets are not written in them.

Besides these, there are landing zone definitions (`config/landing-zones/<name>.yaml`) and team definitions (`config/teams/<name>.yaml`).
Every file is validated with the JSON Schemas in `schemas/`.

### Profiles and toggles

Expensive parts and optional features are **toggles**. A toggle is a setting that decides whether to place a part, which SKU to use, or which feature to use.
There are 19 of them now, and they are defined only in [schemas/toggles.schema.json](../../schemas/toggles.schema.json).

```json
    "firewall": {
      "title": "Azure Firewall",
      "description": "ハブに Azure Firewall を置く。無効のときは、corp のスポークはインターネットへの出口を持たない。",
      "x-cost": "Azure Firewall の時間料金と、通したデータの量",
      "x-en": {
        "description": "Places Azure Firewall in the hub. When disabled, corp spokes have no outbound path to the internet.",
        "x-cost": "Hourly charge of Azure Firewall and the amount of data processed"
      },
      "type": "boolean"
    },
```

(lines 13 to 22 of [schemas/toggles.schema.json](../../schemas/toggles.schema.json))

`x-cost` is the field that says what costs money for that item. It is also shown on the portal's "Platform configuration" screen. `x-en` holds the text shown on the English screens ([ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md)).

A set of toggle values is called a **profile**. There are two in `config/profiles/`.

| Profile | Contents | Monthly estimate (list prices of December 2026) |
|:--|:--|:--|
| `free` | Does not place parts that cost money (Azure Firewall, gateways, Bastion, and so on) | About 65–75 dollars, plus about 5 dollars per landing zone (about 20 dollars with a VNet) |
| `production` | Places all parts, with the higher SKUs | About 8,200 dollars (two regions), plus the usage-based cost of logs |

The amounts are the estimates of NFR-CST-01 and NFR-CST-02 in the [requirements specification](../requirements/REQ-001-requirements.en.md).

Only items that cost money (items that have `x-cost`) may have different values in `free` and `production`.
Settings that cost nothing, such as policy enforcement, stay the same. This is because `free` is the configuration for trying the same rules as `production` without the parts that cost money.
The unit test `test_free_differs_from_production_only_where_it_costs_money`
([tests/unit/test_config.py](../../tests/unit/test_config.py)) checks this rule.

The profile to use is chosen with `profile` in `config/settings.yaml`.
Only the items you want to change from the profile are written in `toggles` in the same file.
Making the input YAML and switching expensive parts by profile was decided in [ADR-0004](../adr/ADR-0004-yaml-and-profiles.en.md),
and making each item changeable on its own was decided in [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md).
With profiles alone, you could not "reduce only the Defender plans" or "stop only VM monitoring";
the only way was to add another profile file. Overrides are limited to one place (`toggles`), so reading the two files tells you the current values.

The code that reads the settings exists in both Terraform ([modules/config](../../modules/config/main.tf)) and Python ([src/alzkit/config.py](../../src/alzkit/config.py)).
Terraform is used for deployment, and Python for validation, tests, and the portal.
[tests/unit/test_terraform_parity.py](../../tests/unit/test_terraform_parity.py) checks that both give the same result.

> **Try it**
>
> Validate the settings. No connection to Azure is needed.
>
> ```bash
> uv run alzkit validate
> ```
>
> Write both `log_replication: true` and `vm_insights: true` in `toggles` of `config/settings.yaml`, and run it again.
> A problem appears saying that the two cannot be used together. After checking, put the file back.

## 5. Principles

From here, we look at the principles that apply all over the platform. When you add something new, check that it fits them.

### Use only azapi

For Terraform providers, only `azapi` is used to create and read resources.
There are four exceptions. The `alz` provider is used only as a data source that reads the ALZ policy library.
The `msgraph` provider is used only for Entra ID objects (team groups, app registrations).
The `fabric` provider is used only for Microsoft Fabric workspaces and their roles.
The `databricks` provider is used only for the settings inside Databricks.
External modules such as AVM are not used.

This was decided in [ADR-0002](../adr/ADR-0002-azapi-only.en.md), for three reasons.
`azapi` writes the Azure Resource Manager API as it is, so new features (such as the IPAM of AVNM) can be used without waiting for the provider to support them.
Retry conditions can be written for each resource, which makes it easier to finish in one apply.
The ALZ library needs inheritance and overrides of definitions to be resolved, so that is left to `alz` instead of being written by hand.

### Driven by settings

Values specific to the environment are placed only in `config/`. They are not written in code, workflows, or documents
([ADR-0025](../adr/ADR-0025-one-repository-per-platform.en.md)).
The code builds names and IDs from the naming rules. The only Terraform variables of the stacks are the name of the landing zone (`name`), the name of the portal's release (`release`),
and what the pipelines read on every run and pass to the vending stack (whether the platform is deployed, whether the inside of Fabric and Databricks can be read, and the ID of the Databricks account).

### Requests become PRs

The portal has no permission to change the platform or landing zones. In Azure, it has only permission to read, and the permissions to record requests, send scheduled notifications, and run the agents.
In Entra ID, it only adds and removes team members and creates approved accounts.
A request becomes a PR as a change to settings files. Checks, approval, and apply follow the same path as a PR made by hand.

This was decided in [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md). With a single path for changes,
every change gets the same checks, plan, approval, and live specs.
Even if the portal is taken over, all it can change through PRs is the landing zone and team definitions, and the platform settings (`config/settings.yaml`).
CI fails a PR from the App that changes any other file.

![A user submits a request and follows its progress](../../portal/public/media/request.en.gif)

### The canary hierarchy first

Changes to management groups go first into the canary hierarchy (under `<root_id>-canary`), which has the same structure as production.
Only after they pass the live specs do they move on to production. A change that fails in the canary hierarchy does not reach production.

This was decided in [ADR-0027](../adr/ADR-0027-canary-first.en.md). Changes that target management groups have the widest impact.
A single policy assignment can stop the deployments of all users.
Management groups and policies also cost nothing, so the canary hierarchy can be kept at no cost.
What is created inside subscriptions, such as the logging platform, the network, and vending, has no canary copy.
A copy would need as many subscriptions as the platform has, and in `production` the cost of Firewall and gateways would double.
These are protected by the plan checks and the live specs of each stack.

### No secrets

Authentication uses managed identities and OIDC. From GitHub Actions, sign-in to Azure uses user-assigned managed identities and
GitHub's OIDC federation. There are no secrets to store.

This was decided in [ADR-0010](../adr/ADR-0010-no-secrets.en.md). If nothing is stored, nothing can leak and nothing can expire.
The exception is the key of the GitHub App that the portal uses to create PRs on GitHub. It too is placed in Key Vault in a form that cannot be taken out,
and the portal only asks Key Vault to sign.

### For the same requirements, choose the cheaper option

When several approaches meet the same requirements, choose the cheaper one. Prefer approaches whose billing stops while they are not used.
Parts with a fixed cost are toggles, and are off in `free`.

This was decided in [ADR-0018](../adr/ADR-0018-cost-efficiency.en.md), so that a learning and verification environment does not keep paying for hours it is not used.
Most of the cost comes from parts that run all the time and from logs that grow with volume, so these two are kept down first.
For example, the portal runs on the consumption plan of Azure Container Apps, and scales down to 0 when there is no traffic.

### One repository, one platform

One repository corresponds to one platform of one tenant, and one portal.
When someone else uses it, they create a copy of the template as their own repository from the setup screens of the introduction page, and do seeding once in their own tenant.

This was decided in [ADR-0025](../adr/ADR-0025-one-repository-per-platform.en.md).
The deployment identities trust only the GitHub Actions of one repository. It is safest to give that permission only to a repository you manage yourself.
If one portal handled many tenants, its owner could change everyone's tenants,
and settings, state, identities, workflows, and tests would all need more distinctions of "which project".

### Write live specs first

Tests are written with pytest. In each phase, the **live specs** (`tests/spec`), which check whether Azure after deployment meets the specification, are written first.
Live specs do not use the Terraform state or outputs; they read Azure Resource Manager directly.

This was decided in [ADR-0007](../adr/ADR-0007-testing.en.md). Reading without going through Terraform finds both Terraform's mistakes and
changes made outside Terraform. [LRN-007](LRN-007-code-walkthrough.en.md) looks at the test layers in detail.

### Keep it simple

The repository and the code are kept as simple as possible (requirement NFR-MNT-04, chapter 2 of the [architecture design](../design/DES-001-architecture.en.md)).

- Before adding something, check that what already exists is not enough
- Do not build mechanisms that have no use yet
- Do not write the same thing in two places (the exception is the naming rules. They exist in both Terraform and Python, and a test checks that they match)
- Delete what is no longer used, in the same change

## 6. How to read on

The following chapters cover each area of the map in this chapter in depth.

| Chapter | Main topics | To read in depth now |
|:--|:--|:--|
| [LRN-002 Management groups and policy](LRN-002-management-groups-and-policy.en.md) | The hierarchy, the ALZ library, guardrails, exemptions | [DES-003](../design/DES-003-governance.en.md) |
| [LRN-003 Logs and security](LRN-003-logs-and-security.en.md) | The logging platform, Defender for Cloud, Sentinel, log export | [DES-004](../design/DES-004-management.en.md) |
| [LRN-004 Network](LRN-004-network.en.md) | AVNM, the hub, Private DNS, the firewall | [DES-005](../design/DES-005-network.en.md) |
| [LRN-005 Vending and teams](LRN-005-vending-and-teams.en.md) | Landing zone definitions, teams, reservation purchases | [DES-006](../design/DES-006-vending.en.md), [DES-008](../design/DES-008-teams.en.md) |
| [LRN-006 Pipelines and identities](LRN-006-pipelines-and-identities.en.md) | Workflows, plan and apply, CI identities, seeding | [DES-002](../design/DES-002-control-plane.en.md) |
| [LRN-007 Finding your way around the code](LRN-007-code-walkthrough.en.md) | The repository layout, alzkit, tests, examples of changes, documents | Chapter 2 of the [architecture design](../design/DES-001-architecture.en.md) |
| [LRN-008 Operations](LRN-008-operations.en.md) | What runs automatically, the work left to people, responding to alerts | [OPS-003](../operations/OPS-003-operations.en.md) |
| [LRN-009 Using the portal](LRN-009-portal-operations.en.md) | Requests, approvals, the screens for administrators | [DES-007](../design/DES-007-portal.en.md), [GUIDE-001](../guide/GUIDE-001-portal.en.md) |

## Check your understanding

```quiz
? You destroyed the whole platform. Which of these is deleted?
- The storage for the state
- The portal
+ The hub VNet
- Reservations already bought (the purchases stack)
> The hub VNet belongs to the connectivity stack and goes away with the platform.
> The storage for the state and the portal are the always-on part. A reservation is a transaction that cannot be undone, so the purchases stack is destroy: never and is not destroyed.
```

```quiz
? Which items may have different values in the free and production profiles?
- Policy items, such as guardrail enforcement (guardrails_enforced)
+ Only items that cost money, which have x-cost
- All items
> free is the configuration for trying the same rules as production without the parts that cost money.
> Settings that cost nothing (such as policy enforcement) stay the same. tests/unit/test_config.py checks this.
```

```quiz
? A user requested vending in the portal, and a platform administrator approved it. Who creates the resources in Azure?
- The portal's managed identity
- The user who made the request
+ The CI identity of the pipeline that runs after the merge to main
- The GitHub App
> The portal has no permission to change the platform or the landing zones (ADR-0009). On approval, the portal merges the PR,
> and the pipeline applies with a CI identity (OIDC). The GitHub App can create branches, commits, and PRs, merge, start workflows, and so on, but it does not touch Azure.
```

```quiz
? A policy change failed the live specs of policy-canary. What happens?
- Only the production policy stack is applied
+ The later stacks (production) do not run, and production does not change
- The canary hierarchy is rolled back automatically
> The canary hierarchy comes first, and when an earlier stack fails, the later stacks do not run (ADR-0027).
> A change that fails in the canary hierarchy does not reach production. There is no automatic rollback; you open a PR that fixes it.
```

```quiz
? You want to build the same platform in another tenant. What do you do?
- Add the settings of a second tenant to config/ of this repository
+ Create a new repository from the template, and do seeding in that tenant
- Split terraform.tfvars per environment
> One repository corresponds to one platform of one tenant (ADR-0025).
> This keeps branches per environment out of the code. There is also no mechanism that switches environments with Terraform variables.
```

## Summary

- The whole is split into the always-on part (state, CI identities, the portal, the top management groups) and a platform you can build and destroy.
  Even inside the platform, `log-archive` and `entra` normally stay, and are destroyed only when "Also delete what normally stays" is chosen. `purchases` is never destroyed.
- Stacks are deployed in the order of `config/stacks.yaml`, the canary hierarchy and then production, and destroyed in reverse order.
- Whether parts exist and their SKUs are chosen with toggles. `free` and `production` differ only in items that cost money.
- The principles are: azapi only, driven by settings, requests become PRs, the canary hierarchy first, no secrets, choose the cheaper option,
  one platform per repository, write live specs first, and keep it simple.

## Learn more

- [Requirements specification](../requirements/REQ-001-requirements.en.md): the purpose, scope, terms, and all requirements
- [Architecture design](../design/DES-001-architecture.en.md): the overall approach, the list of stacks and identities, the table of toggles
- [ADR-0014](../adr/ADR-0014-control-plane-outside-landing-zone.en.md): placing the always-on part outside the platform
- [ADR-0003](../adr/ADR-0003-stacks-and-identities.en.md): splitting state and identities per stack
- [ADR-0027](../adr/ADR-0027-canary-first.en.md): passing through the canary hierarchy first
- [ADR-0004](../adr/ADR-0004-yaml-and-profiles.en.md) and [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md): YAML, profiles, and changing toggles one by one
- [ADR-0002](../adr/ADR-0002-azapi-only.en.md): using only azapi
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md): requests become PRs
- [ADR-0010](../adr/ADR-0010-no-secrets.en.md): no secrets
- [ADR-0018](../adr/ADR-0018-cost-efficiency.en.md): choosing the cheaper option
- [ADR-0025](../adr/ADR-0025-one-repository-per-platform.en.md): one repository, one platform
- [ADR-0007](../adr/ADR-0007-testing.en.md): the kinds of tests, and writing live specs first
