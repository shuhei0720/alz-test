---
id: LRN-002
title: Management groups and policy
status: approved
updated: 2026-12-22
summary: The management group hierarchy, the ALZ library, guardrails, remediation, exemptions, and MCSB
minutes: 35
source_hash: "ca1b71632453"
---

# Management groups and policy

This chapter covers the two layers that hold the "rules" on Azure: the management group hierarchy and policy.
Helping when a user's deployment is denied, approving exemptions, and taking in updates of the ALZ library are all the platform administrator's work.
If you know which rule reaches Azure from which file, and in which order, you can do all of them safely.

## What you will learn in this chapter

- You can explain who builds the management group hierarchy, and with which stack
- You know the flow from the ALZ library and `lib/` to the assignments of each management group, and where that code is
- You can explain why the service guardrails are enforced even in `free`, and how remediation works
- You can tell apart the three entry points for exemptions (the landing zone definition, the policy stack, and the platform-wide MCSB exemptions)
- You can explain why the canary hierarchy and the policy that protects the state storage have the shape they have

Prerequisites: LRN-001 (Overview and philosophy)

## 1. The overall flow

First, some terms.

| Term | Meaning |
|:--|:--|
| Management group | A box that holds subscriptions. Boxes can be nested, and a rule put on a box above also applies to the boxes below and the subscriptions in them |
| Policy definition | One rule, such as "deny this kind of resource" or "add this setting" |
| Initiative | A set of definitions (also called a policy set) |
| Assignment | Putting a definition or an initiative on a scope such as a management group. It has parameters and whether to enforce it (`enforcementMode`) |
| Archetype | A bundle that says "this management group gets these assignments". A term of the ALZ library |
| ALZ library | The set of Azure Landing Zones definitions, initiatives, assignments, and archetypes that Microsoft publishes |

On this platform, rules reach Azure in this order.

```mermaid
flowchart LR
  MG[Management group hierarchy<br>config/management-groups.yaml] -->|alzkit lib generate| ARCH[Architecture definitions<br>lib/architecture_definitions/]
  LIB[ALZ and AMBA libraries<br>pinned versions] --> DS[Data source of the<br>alz provider]
  CUSTOM[Definitions only for this platform<br>lib/] --> DS
  ARCH --> DS
  CFG[Policy settings<br>config/policy.yaml] --> MOD[modules/policy]
  DS --> MOD
  MOD -->|azapi| AZ[Definitions, assignments,<br>role assignments, and exemptions in Azure]
```

Four stacks are involved. A stack is a Terraform unit that has one state.

| Stack | Target | Identity that applies it | Contents |
|:--|:--|:--|:--|
| `management-groups-canary` | Canary hierarchy | bootstrap | `modules/management-groups` |
| `policy-canary` | Canary hierarchy | governance | `modules/policy` |
| `management-groups` | Production hierarchy | bootstrap | `modules/management-groups` |
| `policy` | Production hierarchy | governance | `modules/policy` |

In every stack, the contents are in a module, and the stack only passes the target hierarchy (`root` or `canary`).
For example, [stacks/policy-canary/main.tf](../../stacks/policy-canary/main.tf) is just a few lines that call `modules/policy` with `hierarchy = "canary"`.
Pipelines and identities as a whole are covered in LRN-006 (Pipelines and identities).

## 2. The management group hierarchy

### 2.1 Shape

The hierarchy is written once, in [config/management-groups.yaml](../../config/management-groups.yaml).
The ID is `<root_id>-<name>` (for example, `alz-corp`).

```mermaid
flowchart TB
  ROOT[Top level alz] --> PF[platform]
  ROOT --> LZ[landingzones]
  ROOT --> SB[sandbox]
  ROOT --> DC[decommissioned]
  PF --> MGT[management]
  PF --> CON[connectivity]
  PF --> IDN[identity]
  PF --> SEC[security]
  LZ --> CORP[corp]
  LZ --> ONL[online]
```

| Management group | What it holds |
|:--|:--|
| `management` | The management subscription (log destination and so on) |
| `connectivity` | The connectivity subscription (hubs, AVNM, DNS) |
| `security` | The security subscription (Sentinel) |
| `identity` | Empty for now. Add the identity subscription here when you use one |
| `corp`, `online` | Vended subscriptions. Internal-facing ones go to `corp`, internet-facing ones to `online` |
| `sandbox`, `decommissioned` | For trials, and for vendings that were decommissioned |

Part of the definition. `archetypes` are the archetypes put on that management group.

```yaml
management_groups:
  - name: platform
    display_name: Platform
    # platform_custom is the assignments only for this platform (lib/archetype_definitions/)
    archetypes: [platform, platform_custom, amba_platform]
  - name: management
    display_name: Management
    parent: platform
    archetypes: [management, amba_management]
    subscriptions: [management]
  - name: connectivity
    display_name: Connectivity
    parent: platform
    archetypes: [connectivity, amba_connectivity]
    subscriptions: [connectivity]
```

(Lines 16 to 30 of [config/management-groups.yaml](../../config/management-groups.yaml))

The control plane subscription of the always-on part (the base of the pipelines, where the state and the CI identities are) is kept outside this hierarchy.
This keeps the platform's policies, and the permissions of the identities that build the platform, from reaching the always-on part.

### 2.2 Who builds it

The hierarchy is built by two hands.

| Part | Built by | Code |
|:--|:--|:--|
| The top-level management groups `alz` and `alz-canary` | Seeding (`uv run alzkit seed apply`, run once with a person's permissions) | `management_groups` in [src/alzkit/seed.py](../../src/alzkit/seed.py) |
| The management groups below them, and the placement of the platform subscriptions | The `management-groups` and `management-groups-canary` stacks (the bootstrap identity) | [modules/management-groups/main.tf](../../modules/management-groups/main.tf) |

Seeding also sets the tenant-wide management group settings (`hierarchy_settings` in the same file).
A subscription created without naming a management group goes into `alz`, and creating management groups requires permission.
This keeps subscriptions without the platform's policies from appearing outside the hierarchy.

Building the lower hierarchy with the bootstrap identity instead of governance was decided in [ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md).
When this was verified live, the identity that created a management group became the owner of that management group.
Moving subscriptions between management groups also required User Access Administrator without conditions.
If governance built them, the conditions on its permission to assign roles would lose their meaning.
So the work went to bootstrap, which was already handled with the most care, and the permissions of governance, which changes policies often, stayed narrow.
To keep resources that have nothing to do with the bootstrap stacks from slipping in, `resource_types` in [config/stacks.yaml](../../config/stacks.yaml) lists the types each stack may handle.
If the plan has any other type, the plan check fails.

### 2.3 Reading the code

[modules/management-groups/main.tf](../../modules/management-groups/main.tf) is a short file.

- It splits the groups into `level_1` and `level_2` resources and creates the shallower ones first, because a child cannot be created before its parent.
  The depth is at most two levels below the top (`hierarchies` in [modules/config/main.tf](../../modules/config/main.tf) sets `level` to 1 or 2).
- `placement` puts the platform subscriptions in their management groups. Only in the production hierarchy.
  When the stack is destroyed, the subscriptions go back to the default location (`alz`).
- Temporary failures right after creating or deleting (the parent is not visible yet, a child still appears to exist, permissions have not arrived) are waited out and retried with
  `error_message_regex` in `retry`. This is so that one apply runs to the end.

### 2.4 How to change it

1. Change [config/management-groups.yaml](../../config/management-groups.yaml). The meaning of each item is in [schemas/management-groups.schema.json](../../schemas/management-groups.schema.json).
2. Regenerate `lib/architecture_definitions/` with `uv run alzkit lib generate`. Do not edit it by hand.
3. Check with `uv run alzkit validate`. If you did not regenerate, it fails here.
4. Open a PR. After the merge, the change goes to the canary hierarchy first, and to production only after it passes (chapter 6).

> **Try it**: Change one `display_name` in `config/management-groups.yaml`, and run `uv run alzkit validate`.
> Then run `uv run alzkit lib generate`, and see with `git diff` what changes in `lib/architecture_definitions/`.
> When you have checked, put it back with `git checkout -- config lib`.

## 3. The ALZ library and lib/

### 3.1 Pinning the library

The ALZ library and the AMBA (Azure Monitor Baseline Alerts) library are pinned to versions in `dependencies` of [lib/alz_library_metadata.json](../../lib/alz_library_metadata.json).
Now `platform/alz` is `2026.12.1` and `platform/amba` is `2026.10.0`.
New versions are found by the weekly [.github/workflows/updates.yaml](../../.github/workflows/updates.yaml) (`uv run alzkit versions check`), which reports them in an Issue.

The library is read with the data source of the `alz` provider (`data "alz_architecture"`).
The `alz` provider is used only for computing; changes in Azure are made with `azapi`.
The provider settings are in [stacks/policy/terraform.tf](../../stacks/policy/terraform.tf), where `library_references` points to `lib/`.
The metadata in `lib/` in turn pulls in the ALZ and AMBA libraries as dependencies.

### 3.2 Archetypes only for this platform

On top of the library's archetypes (`root`, `platform`, `landing_zones`, `corp`, and so on), this platform adds its own.
They are in [lib/archetype_definitions/](../../lib/archetype_definitions/).

| Archetype | Management group | Assignments | Purpose |
|:--|:--|:--|:--|
| `root_custom` | Top level | `Deploy-Diag-LogsAudit` | Send only the audit categories of resource diagnostic logs |
| `platform_custom` | `platform` | `Audit-Tag-DeployedBy`, `Audit-Tag-DeployedBy-Rg` | Find resources outside Terraform management |
| `landing_zones_custom` | `landingzones` | `Deny-VNet-Without-Ipam`, `Deny-Spoke-Dns-Zones`, `Deny-AI-Unapproved-Model` | Deny addresses not from IPAM, arbitrary Private DNS zones, and AI models not approved |

The custom definitions are in [lib/policy_definitions/](../../lib/policy_definitions/), and the assignments in [lib/policy_assignments/](../../lib/policy_assignments/).
Like those of the ALZ library, the definitions are placed on the top-level management group (`root_custom`).

### 3.3 Removing assignments, and gating them

Files that override archetypes are not used to remove assignments of the library.
Write the assignment names in [config/policy.yaml](../../config/policy.yaml).

| Item | Meaning | Current contents |
|:--|:--|:--|
| `removed_assignments` | Never assigned, whatever the profile | Those that set up Defender for Cloud automatically, those that set up the activity log and service health automatically, and the AMBA notification recipients (11 in total) |
| `gated_assignments` | Assigned only when a toggle is on | DDoS association, diagnostic logs (all categories or audit only), VM Insights, change tracking, VM backup, AMBA alerts |

Most of the removed ones are removed because Terraform puts the same thing on each subscription (chapters 4 and 5 of LRN-003).
`modules/config` combines these two into `excluded_policy_assignments`, and `modules/policy` leaves them out of the library's assignments.

A misspelled name would let an assignment that costs money in even when its toggle is off.
So a postcondition of the data source stops it.

```hcl
  # Missing a misspelled name of something not to assign (config/policy.yaml), or a rename in a library update,
  # would let an assignment that costs money in even when its toggle is off.
  lifecycle {
    postcondition {
      condition = length(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))) == 0
      error_message = "config/policy.yaml の割り当てのうち、ライブラリにないもの: ${join("、", sort(setsubtract(local.excluded_assignments, flatten([
        for group in self.management_groups : keys(group.policy_assignments)
      ]))))}"
    }
  }
```

(Lines 28 to 39 of [modules/policy/main.tf](../../modules/policy/main.tf))

Note that the comment at the top of the same file says "adding and removing policies is done by overriding lib/archetype_definitions/",
but in the current mechanism, removing is done in `config/policy.yaml`, and adding is done with the custom archetypes in `lib/`.

### 3.4 Passing the platform's values

The library's assignments hold placeholder values for things such as the log destination.
[modules/policy/settings.tf](../../modules/policy/settings.tf) replaces them with this platform's values.

- `policy_default_values`: the workspace, the monitor agent identity, data collection rules, where the DNS zones are, the DDoS protection plan, AMBA values, and so on.
- `policy_assignments_to_modify`: parameters per assignment that cannot be passed as default values (such as the AVNM ID of `Deny-VNet-Without-Ipam`).

The IDs of what they refer to are built from the naming rules, without reading the state of other stacks.
That no placeholder value remains is checked both by the plan check ([tests/plan/test_policy.py](../../tests/plan/test_policy.py)) and by the live spec.

### 3.5 When you update the library

1. Look at the Issue, and change the versions with `uv run alzkit versions update`.
2. In the PR's plan, look at assignments added, assignments removed, and anything whose enforcement changes. Anything the library newly ships as DoNotEnforce becomes enforced, as in chapter 4.
3. If a name in `config/policy.yaml` has disappeared from the library, the plan fails with the postcondition above.
4. If a remediation identity now needs a new role, the plan check fails. Confirm that it is needed, and add it to [config/policy-roles.yaml](../../config/policy-roles.yaml).
5. If the zones that the DNS policy registers into change, the live spec fails. Update [config/private-dns-zones.yaml](../../config/private-dns-zones.yaml) to match (LRN-004).

## 4. Guardrails

### 4.1 Enforcing the service guardrails

A guardrail is a rule put on users' subscriptions that they cannot remove.
The ALZ library ships the service guardrails (`Enforce-GR-*`, `Enforce-Encrypt-CMK0`, `Enforce-Subnet-Private`)
with a setting that only records violations without denying them (`DoNotEnforce`).
According to [ADR-0030](../adr/ADR-0030-service-guardrails.en.md), 28 of the 80 assignments are like this, and they are assigned to `platform` and `landingzones`.

Enforcing these 28 in both `free` and `production` was decided in [ADR-0030](../adr/ADR-0030-service-guardrails.en.md).
Policies themselves cost nothing, so there is no reason to relax them only in `free`.
If the rules differed, what worked in `free` would be denied in `production`, and trying things in `free` would mean less.
Guardrails that only record are not followed, and you end up fixing things after the violations have grown.
For what must get through, there is a way out: exemptions (chapter 7).

The code looks at the toggle `guardrails_enforced` and enforces every `DoNotEnforce` assignment, without keeping a list of names.

```hcl
        {
          # Enforce the guardrails that the library assigns as "do not enforce" (only record violations)
          # (toggle guardrails_enforced).
          for property in ["enforcementMode"] : property => "Default"
          if local.toggles.guardrails_enforced && try(item.content.properties.enforcementMode, "") == "DoNotEnforce"
        },
```

(Lines 86 to 91 of [modules/policy/main.tf](../../modules/policy/main.tf))

In the message shown on a violation, the marker `{enforcementMode}` in the library's text is replaced with `must` for enforced ones and `should` for ones that only record (lines 92 to 104 of the same file).
`guardrails_enforced` is `true` in both profiles. It is kept only so that, when the platform is brought into an environment that already has resources, you can start with recording only.

### 4.2 The one rule that needs a part

The network guardrail (`Enforce-GR-Network0`) has rules that cannot be met without a platform part.

```hcl
  network_guardrail = {
    policy_assignments = {
      "Enforce-GR-Network0" = {
        parameters = {
          ddosPlanResourceId = jsonencode({ value = local.ddos_plan_exists ? local.resources.ddos_protection_plan_id : "" })
          vnetModifyDdos     = jsonencode({ value = local.ddos_plan_exists ? "Modify" : "Disabled" })
          subnetUdr          = jsonencode({ value = "Deny" })
        }
      }
    }
  }
```

(Lines 67 to 77 of [modules/policy/settings.tf](../../modules/policy/settings.tf))

- "Associate VNets with the DDoS protection plan" is set to `Modify` only when there is a plan (`ddos_protection` is `network`).
- "Attach a route table to subnets" (`subnetUdr`) is always `Deny`. Vending creates a route table and attaches it to the subnets even without a firewall, so it can be met in `free` too.
  Only the hub subnets are taken out with an exemption (7.2).

The decision in [ADR-0030](../adr/ADR-0030-service-guardrails.en.md) says "the one rule for route tables is enabled only when there is a firewall", but the current code and section 3.6 of [DES-003](../design/DES-003-governance.en.md) say "always deny". The code is the actual behavior.

In the storage guardrail (`Enforce-GR-Storage0`), the policy that turns on classic Defender for Storage per storage account is stopped by setting `storageThreatProtection` to `Disabled`.
This is because Terraform decides the Defender for Cloud plans per subscription (LRN-003).

### 4.3 Policy comes after the platform resources

The order of the production stacks is: management groups, then platform resources (`log-archive`, `management`, `connectivity`), then `policy`, then vending.
Placing policy after the platform resources was decided in [ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md).

The reason is the order of destroying. Destroying runs in the reverse order of deploying.
ALZ assigns a policy to `platform` that denies deleting the identity for the monitor agent (`DenyAction-DeleteUAMIAMA`).
If policy were deployed first, `management` would come first when destroying, and the policy, still in effect, would stop the deletion of the identity.
With policy placed after, it goes away first when destroying.

Thanks to this order, the `policy` stack can assign roles to remediation identities on specific resources (the log destination, the Private DNS zones),
because those resources already exist. Which resource groups "already exist" is written in `resource_groups_ready` in `settings.tf`.

There is also something accepted. In the first deployment, platform resources are created before the policies take effect.
So the live spec (`test_platform_resources_pass_the_enforced_guardrails` in [tests/spec/test_policy.py](../../tests/spec/test_policy.py)) checks every time that platform resources do not violate the enforced guardrails.

## 5. Remediation

Auto-remediating policies (`DeployIfNotExists` and `Modify`) only fix resources created or changed after the assignment.
Resources that existed before the assignment (including the subscription itself) are fixed by creating remediation tasks.
`uv run alzkit policy remediate` does this ([src/alzkit/remediate.py](../../src/alzkit/remediate.py)).

1. Re-run the policy evaluation in the subscriptions under the platform hierarchy
2. Count the resources that are noncompliant with auto-remediating policies, per subscription and assignment
3. Create a remediation task for each pair and wait until it finishes. Pairs that fix the same definition in the same
   subscription are fixed one after the other (when two tasks write the same resource at the same time, the one that arrives
   later is refused). A task that left resources unfixed is run once more. If it still cannot fix them, fail the job for
   the platform subscriptions, and give a warning and go on for vended ones (so that one resource of a team does not stop
   the platform run of the whole company)

In step 2, only the fresh records written by the evaluation in step 1 are counted.
Even after an assignment is removed or its effect is disabled, the old "noncompliant" records remain for about a day, and remediation tasks created for them fail.

| When | Where |
|:--|:--|
| Right after the apply of the `policy` stack | The `Remediate` step of [.github/workflows/terraform.yaml](../../.github/workflows/terraform.yaml) (only when `remediate: true`, which [.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml) passes for `policy`) |
| The daily scheduled run | The same step. On scheduled runs, the apply job runs even without a diff |

Evaluation and remediation need `Microsoft.PolicyInsights`. [stacks/policy/main.tf](../../stacks/policy/main.tf) registers it in every platform subscription.

What remediation creates is not in the Terraform state, and it remains even after the platform is destroyed.
So settings put on the subscription itself (activity log, service health, Defender for Cloud) are not left to remediation; Terraform puts them.
This decision is [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md), and LRN-003 looks at it in detail.

## 6. The canary hierarchy

Management groups with the same structure as production are built under `alz-canary`, and the pipeline goes through them first.
This was decided in [ADR-0027](../adr/ADR-0027-canary-first.en.md).

```mermaid
flowchart LR
  B[Always-on part<br>bootstrap] --> C1[Canary hierarchy<br>management-groups-canary]
  C1 --> C2[Canary policy<br>policy-canary]
  C2 -->|Live spec passed| P1[Production hierarchy<br>management-groups]
  P1 --> P2[Archive destination<br>log-archive]
  P2 --> P3[Operational logs<br>management]
  P3 --> P4[Network<br>connectivity]
  P4 --> P5[Production policy<br>policy]
  P5 --> P6[Teams<br>entra]
  P6 --> P7[Vending<br>landing-zones]
  P7 --> P8[Purchases<br>purchases]
```

Changes that target management groups have the widest effect. A single assignment can stop the deployments of every user.
The canary hierarchy has only management groups and policies, so it costs nothing.
Each stack runs plan, the plan check, apply, and the live spec, and if any of them fails, the later stacks do not run.

The canary hierarchy differs from production in these points.

| Difference | Reason |
|:--|:--|
| ` (canary)` is added at the end of display names | To tell them apart |
| No subscriptions are placed | Placing them would need as many subscriptions as production |
| No roles on specific resources are assigned | There are no subscriptions, so remediation does not run. Since it does not depend on production resources, it can come before production ([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)) |
| No exemptions for the hubs and log storage, no deletion of `SecurityCenterBuiltIn`, no Monitoring Reader for AMBA | Each of these targets production subscriptions or resources |

In the code, the conditions `var.hierarchy == "root"` in `modules/policy` make these differences (`main.tf`, `hub-exemptions.tf`, `log-storage-exemption.tf`, `benchmark.tf`, `amba.tf`).

There is also something accepted. The canary hierarchy has no resources, so the effect of policies on real resources (deny, remediation) cannot be checked there.
What can be checked is that Azure accepts the definitions and assignments, and that the contents of the assignments are as designed.
`test_real_hierarchy_carries_what_was_verified_on_the_canary` in the production live spec checks that the production assignments are the same as those checked on the canary.

## 7. Exemptions

An exemption keeps an assignment in place and lifts the rule only for a specific scope. This platform has three entry points.

| Entry point | Where it is written | Stack that creates it (identity) | Scope |
|:--|:--|:--|:--|
| Per vending | `exemptions` of the landing zone definition | `landing-zones` (vending) | The vended subscription, or a resource group or resource in it |
| Platform exceptions | Code (`modules/policy/hub-exemptions.tf`, `log-storage-exemption.tf`) | `policy` (governance) | Platform resource groups |
| Platform-wide MCSB exemptions | `benchmark_exemptions` in `config/policy.yaml` and `config/settings.yaml` | `policy` (governance) | Management groups (chapter 8) |

### 7.1 Exemptions per vending

A user submits one as a request that changes the landing zone definition. When a platform administrator approves and merges it, the vending pipeline applies only that one.

```yaml
exemptions:
- name: disks-without-customer-key
  assignment: landingzones/Enforce-Encrypt-CMK0
  policies:
  - Deny-OsAndDataDisk-Cmk
  category: waiver
  reason: 模擬の営業ポータルは検証用で、守るべきデータを置かない。ディスクは、Azure が管理する鍵で暗号化する。
  expires: '2027-06-30'
```

(From `config/landing-zones/sales-portal.yaml`. Requests rewrite this file, so it is neither linked nor pinned to line numbers.)

[stacks/landing-zones/exemptions.tf](../../stacks/landing-zones/exemptions.tf) creates them.

- `assignment` is the target assignment (`<management group>/<assignment name>`). With `policies`, it applies only to those policies in the assignment (if omitted, to the whole assignment).
- `category` is `waiver` (accepted knowingly) or `mitigated` (met in another way).
- If `assignment` names an assignment that does not exist, or a reference ID that is not in the assignment, the plan fails and shows the names you can write. You find out before the merge.
- If you write `mcsb` instead of `assignment`, it applies to both the v1 and v2 MCSB assignments.
- `expires` is optional. If written, the exemption applies until the end of that day (UTC), and after that it is removed on the next run.
- None are created for decommissioned vendings.
- Requests in the portal rewrite landing zone definitions, so comments written by hand do not stay ([DES-007](../design/DES-007-portal.en.md)).

Users own their subscriptions, but they cannot create exemptions for the platform's assignments themselves ([ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md)).
Targeting an assignment on a management group needs a permission on that assignment, and only the vending identity has it.
If there is an exemption created without going through a definition, the live spec fails.

Exemptions near their expiry are reported in two places.

| Mechanism | Recipient | Code |
|:--|:--|:--|
| The `Exemptions` job of the daily scheduled run turns those within 30 days and those past expiry into an Issue (label `exemptions`) | Platform administrators | `uv run alzkit policy exemptions` ([src/alzkit/exemptions.py](../../src/alzkit/exemptions.py)) |
| Notices of the portal's scheduled notifications (and email, if turned on in the settings) | The owner of the vending | [src/alzportal/notices.py](../../src/alzportal/notices.py) |

How users write them is in [GUIDE-002](../guide/GUIDE-002-guardrails.en.md).
However, the "When the expiry comes" section of GUIDE-002 says "email to the owner is in preparation", while in the current code the owner is also reached by notices (and email).

> **Try it**: Run `uv run alzkit policy exemptions`. It does not connect to Azure; it reads only the landing zone definitions and
> shows exemptions within 30 days of their expiry or past it. In the portal, "Exemptions" in "Ledgers" shows the same ones with their expiry.

![Viewing subscriptions, firewall, exemptions, and permissions in the ledgers](../../portal/public/media/ledger.en.gif)

### 7.2 Platform exceptions

Platform subscriptions have no exemption mechanism like the landing zone definition.
This is because resources the platform creates are built so as not to violate the enforced policies. Only exceptions with a reason are held by the `policy` stack. Only the route table exception for the hub subnets is scoped to the whole connectivity subscription. The others are scoped to resource groups.

| Exemption | Scope | Policy lifted | Reason |
|:--|:--|:--|:--|
| `hub-subnets-without-route-table` | The whole connectivity subscription | The one route table rule in `Enforce-GR-Network0` | Hub subnets are for Azure services. Their routes are decided by the services and the platform. When a region is added, the hub subnets are created before the `policy` stack runs, so the exemption is placed beforehand on the whole subscription, not per resource group |
| `log-storage-trusted-services` | Operational log resource group | `Deny-Storage-NetworkAclsBypass` in `Enforce-GR-Storage0` | VNet flow logs cannot write without the "trusted Azure services" exception |
| `log-archive-trusted-services` | Resource group of the log archive destination | Same as above | The same applies to workspace export |

Only that one rule is lifted. Other guardrails, such as disabled public access and the ban on shared keys, stay in effect.
`test_platform_subscriptions_carry_only_the_designed_exemptions` checks that the exemptions of platform subscriptions match these exactly, nothing more and nothing less.

## 8. Handling MCSB

### 8.1 The source of the recommendations

The Microsoft Cloud Security Benchmark (MCSB) is the Microsoft initiative behind the Defender for Cloud recommendations and the secure score.
The ALZ library assigns v1 (`Deploy-ASC-Monitoring`) and v2 (`Deploy-MCSB2-Monitoring`) to the top-level management group.
As is, the same violation as an ALZ assignment appears in two places: in the recommendations and in noncompliance. Recommendations that this platform has no way to fix also keep appearing.
So [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) puts three kinds of platform-wide exemptions.

| Kind | Name in Azure | How it is decided | Upkeep |
|:--|:--|:--|:--|
| Those that overlap with ALZ | `alz-overlap-v1`, `alz-overlap-v2` | Policies that are in other assignments of the same management group and are not set to `Disabled`. Computed at plan time | None |
| Those removed by platform design | `<name>-v1`, `<name>-v2` | `benchmark_exemptions` in [config/policy.yaml](../../config/policy.yaml) (14 now) | A PR that changes the definition |
| Those added by platform administrators | Same as above | `benchmark_exemptions` in [config/settings.yaml](../../config/settings.yaml) (empty now) | A request for a "Platform-wide exemption" in the portal |

- Policies are picked and exempted, not the whole assignment. Exempting the whole would make all recommendations disappear, so a precondition stops it.
- A policy in both v1 and v2 is exempted in both; one in only one version is exempted only there.
- Those removed by platform design and those added by platform administrators cannot share names or policies (`alzkit validate`).
- Things that still need fixing (guest accounts, the number of owners, and so on) are not exempted; they stay visible.

A platform administrator looks at the recommendations of all subscriptions together with "View recommendations" in "Administration", and requests "Exempt for the whole platform" from there.
To exempt for one vending, use `mcsb` as in 7.1.

![Requesting a platform-wide exemption from the platform-wide recommendations](../../portal/public/media/recommendations.en.gif)

### 8.2 Deleting SecurityCenterBuiltIn

Defender for Cloud assigns MCSB by itself (named `SecurityCenterBuiltIn`) to a subscription whose management groups above have no MCSB assignment.
If it remains, the same recommendations are evaluated twice, and the platform-wide exemptions do not apply to it. If a management group has the assignment, it is not created again.
So it is deleted once, in three places.

| When | Target | Code | Identity |
|:--|:--|:--|:--|
| First seeding | Platform subscriptions | `remove_default_benchmark` in [src/alzkit/seed.py](../../src/alzkit/seed.py) | A person |
| Redeploying after destroying the platform | Platform subscriptions | `platform_default_benchmark_off` in [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) | governance |
| On vending | Vended subscriptions | `default_benchmark_off` in [modules/subscription-settings/defender.tf](../../modules/subscription-settings/defender.tf) | vending |

The second one is needed because, while the platform is destroyed, there is no assignment at the top level, and it may be created when `management` and `connectivity`, which run first, turn on Defender plans.

```hcl
resource "azapi_resource_action" "platform_default_benchmark_off" {
  for_each = var.hierarchy == "root" ? module.config.subscriptions : {}

  type        = "Microsoft.Authorization/policyAssignments@2026-07-01"
  resource_id = "/subscriptions/${each.value}/providers/Microsoft.Authorization/policyAssignments/SecurityCenterBuiltIn"
  method      = "DELETE"

  retry = local.retry

  depends_on = [azapi_resource.assignment]
}
```

(Lines 200 to 210 of [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf))

`depends_on` makes it delete after MCSB is assigned at the top level. If there is nothing, Azure returns 204 and nothing happens.
The CI identities that set the plans (management, connectivity) are not given permission to delete the assignment.
The Defender for Cloud plans and contacts themselves are covered in LRN-003.

## 9. The policy that protects the state storage

If the storage account that holds the Terraform state is deleted, the platform can no longer be managed with Terraform.
Protecting it with a DenyAction policy instead of a delete lock was decided in [ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.en.md).

A delete lock also stops deleting everything under the locked resource.
Under the state storage are a container per stack and role assignments on the containers, and they must be deleted when stacks or identities change.
With the lock, a person had to remove the lock each time. A policy can stop only the deletion of the account itself.

```python
                "policyRule": {
                    "if": {
                        "allOf": [
                            {"field": "type", "equals": "Microsoft.Storage/storageAccounts"},
                            {"field": "name", "equals": "[parameters('storageAccountName')]"},
                        ]
                    },
                    "then": {
                        "effect": "denyAction",
                        "details": {
                            "actionNames": ["delete"],
                            "cascadeBehaviors": {"resourceGroup": "deny"},
                        },
                    },
                },
```

(Lines 378 to 392 of [src/alzkit/seed.py](../../src/alzkit/seed.py))

| Item | Name | Location |
|:--|:--|:--|
| Definition | `<root_id>-deny-storage-delete` (mode Indexed) | The control plane subscription |
| Assignment | `deny-state-storage-delete` | The resource group of the always-on part |
| Assignment | `deny-portal-storage-delete` | The portal's resource group |

- They are created by seeding, not by a Terraform stack (the names are in [src/alzkit/naming.py](../../src/alzkit/naming.py), such as `state_protection_definition_id`).
- The mode is Indexed so that deleting the whole resource group is denied too (`cascadeBehaviors`). A definition with mode All does not deny deleting the resource group.
- Accepted: deleting the whole subscription is not stopped by the policy. When you retire the always-on part, delete the assignments first ([OPS-001](../operations/OPS-001-initial-setup.en.md)).

## 10. Quick reference for changes

| What you want to do | Where to write it | How to check |
|:--|:--|:--|
| Add or move a management group | `config/management-groups.yaml` | `uv run alzkit lib generate`, `uv run alzkit validate` |
| Remove an assignment of the library | `removed_assignments` in `config/policy.yaml` | plan (postcondition) |
| Tie an assignment that costs money to a toggle | `gated_assignments` in `config/policy.yaml` | plan |
| Add an assignment only for this platform | `lib/policy_definitions/`, `lib/policy_assignments/`, `lib/archetype_definitions/*_custom*` | Apply to the canary hierarchy |
| Change parameters of an assignment | `modules/policy/settings.tf` | plan, live spec |
| Allow a new role for remediation identities | `config/policy-roles.yaml` | plan check |
| Lift a rule only inside one vending | `exemptions` of the landing zone definition (request) | plan |
| Exempt an MCSB recommendation platform-wide | `benchmark_exemptions` in `config/policy.yaml` (design) or `config/settings.yaml` (request) | `uv run alzkit validate`, plan |
| Update the library | `lib/alz_library_metadata.json` (`uv run alzkit versions update`) | plan, live spec |

## Check your understanding

```quiz
? Why is the management group hierarchy built with the bootstrap identity instead of governance?
- Because governance can only have permission to read management groups
+ Because the identity that creates a management group becomes its owner, and moving subscriptions needs a permission without conditions, so governance's conditions would lose their meaning
- Because only bootstrap can build the canary hierarchy
> As in ADR-0021, the creating identity becomes the owner, so if governance built them, the conditions on its role assignments would stop working.
> The work went to bootstrap, which is already handled with the most care, and governance, which changes often, keeps narrow permissions.
```

```quiz
? You misspelled a name in removed_assignments of config/policy.yaml so that it is not in the library. What happens?
- The wrong name is ignored, and the others are removed correctly
- Azure refuses it at apply time
+ The plan of the policy stack fails with the postcondition of the data source, and shows the names not in the library
> The postcondition of data "alz_architecture" in modules/policy/main.tf checks that the names to remove exist in the library.
> If it were missed, an assignment that costs money would get in regardless of its toggle, so it is stopped at plan time.
```

```quiz
? Why is the policy stack placed after the management and connectivity stacks?
- Because policy definitions cannot be created without the log destination
+ Because destroying runs in reverse, so the policy that denies deleting platform resources goes away first, and roles on specific resources can be assigned after those resources exist
- Because it must come after the canary hierarchy
> This was decided in ADR-0024. ALZ's DenyAction-DeleteUAMIAMA denies deleting the identity for the monitor agent.
> If policy came first, the management identity could not be deleted when destroying.
```

```quiz
? You decided to knowingly accept one MCSB recommendation in all subscriptions. How do you request it?
- Write mcsb in exemptions of every landing zone definition
- Add an exemption resource to modules/policy/benchmark.tf
+ Request "Exempt for the whole platform" from the platform-wide recommendations in the portal, which goes into benchmark_exemptions of config/settings.yaml
> Platform-wide exemptions added by platform administrators are benchmark_exemptions in config/settings.yaml. The policy stack creates them for both v1 and v2.
> mcsb in a landing zone definition applies only inside that vending.
```

```quiz
? Why is the state storage protected with a DenyAction policy instead of a delete lock?
+ Because a lock also stops deleting the containers and role assignments under it, and the pipeline alone can no longer finish changes
- Because a policy can also stop deleting the whole subscription
- Because locks cannot be created with Terraform
> As in ADR-0022, with the lock, applies that removed stacks or identities failed with ScopeLocked.
> DenyAction stops only the deletion of the account. Deleting the whole subscription is not stopped by the policy (a lock could stop it), but only owners can cancel a subscription and there is a grace period, so this is accepted.
```

## Summary

- The hierarchy is written in `config/management-groups.yaml`. Seeding builds the top level, and the bootstrap identity builds what is below with `modules/management-groups`.
- For policy, `lib/` is layered on the pinned ALZ and AMBA libraries, computed with the `alz` data source, and put in place with `azapi`. Removal is in `config/policy.yaml`, values are in `settings.tf`.
- The service guardrails are enforced even in `free`. What must get through gets through with an exemption. Policy comes after the platform resources.
- `alzkit policy remediate` remediates after the apply and every day. Settings on the subscription itself are put by Terraform, not by remediation.
- Changes go through the canary hierarchy before production. The canary only checks that definitions and assignments are accepted.
- There are three entry points for exemptions. MCSB overlaps are exempted automatically, and `SecurityCenterBuiltIn` is deleted in three places. The state storage is protected by a DenyAction policy.

Next, [LRN-003 (Logs and security)](LRN-003-logs-and-security.en.md) looks at the settings that Terraform puts instead of leaving them to policy, and at how logs are collected.

## Learn more

- [DES-003 Detailed design (governance)](../design/DES-003-governance.en.md): The whole design of the hierarchy, assignments, remediation, exemptions, and MCSB
- [ADR-0021](../adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md): Why the hierarchy is built with the bootstrap identity, and the permissions verified live
- [ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md): Why policy comes after the platform resources
- [ADR-0027](../adr/ADR-0027-canary-first.en.md): The two stages of the pipeline that goes through the canary hierarchy first
- [ADR-0030](../adr/ADR-0030-service-guardrails.en.md): The decision to enforce the service guardrails even in `free`
- [ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md): MCSB, `SecurityCenterBuiltIn`, and exemptions for recommendations
- [ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md): Why users cannot create the platform's exemptions even though they are owners
- [ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.en.md): The decision to protect the state storage with DenyAction
- [GUIDE-002](../guide/GUIDE-002-guardrails.en.md): The explanation for users of guardrails and how to request exemptions
- [OPS-003](../operations/OPS-003-operations.en.md): Day-to-day operations, including remediation and the daily run
