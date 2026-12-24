---
id: LRN-003
title: Logs and security
status: approved
updated: 2026-12-22
summary: How logs are collected, per-subscription settings, Defender, Sentinel, AMBA, immutable export, budgets, and notices
minutes: 35
source_hash: "a753aac9115f"
---

# Logs and security

This chapter covers which logs the platform collects, by which mechanism, and where, and the security mechanisms built on top of them.
When you investigate a failure or a suspicious operation, the first things you need are "where that log is" and "why it is there".
Many choices are made to keep costs down, so we also cover the reasons for what is collected and what is not.

## What you will learn in this chapter

- You can explain what reaches the operations log workspace, and by which mechanism
- You can explain why the per-subscription settings (activity log, service health, Defender for Cloud) are placed by Terraform rather than by policy
- You know where the code is, and which toggles apply, for Defender for Cloud, Sentinel, AMBA, and the export to immutable storage
- You can explain where budgets, cost allocation, dashboards, and scheduled notifications are computed, and who receives them
- You can explain what differs between `free` and `production` for logs and security

Prerequisites: LRN-001 (Overview and philosophy), [LRN-002 (Management groups and policy)](LRN-002-management-groups-and-policy.en.md)

## 1. The overall map

Logs go to three main places: the operations log workspace (a Log Analytics workspace, the Azure service that stores and searches logs),
the Sentinel workspace, and storage.

```mermaid
flowchart LR
  SUB[Subscription<br>activity log] --> LAW[(Operations log<br>workspace)]
  MG[Management group<br>operation records] --> LAW
  RES[Resource<br>diagnostic logs] --> LAW
  VM[Virtual machine<br>performance and changes] --> LAW
  ENTRA[Entra ID<br>audit and sign-in] --> LAW
  LAW -->|production| ARC[Immutable storage<br>export destination]
  SUB -->|production| SEN[(Sentinel<br>workspace)]
  MG -->|production| SEN
  ENTRA -->|production| SEN
  VNET[VNet<br>flow logs] --> ST[Flow log<br>storage]
  ST -->|production| TA[Traffic Analytics]
  TA --> LAW
```

Where each of them is created:

| Created by | What it creates |
|:--|:--|
| `log-archive` stack | The storage that receives the immutable export (kept even when the platform is destroyed) |
| `management` stack | The operations log workspace, data collection rules, the identity for the monitor agent, diagnostic settings for management groups and Entra ID, the export rule, Sentinel, flow log storage, budgets of the platform subscriptions, and the common settings of the management and security subscriptions |
| `connectivity` stack | Hub flow logs, and the common settings of the connectivity subscription |
| `landing-zones` stack | Spoke flow logs, and the common settings and budgets of vended subscriptions |
| `policy` stack | Resource diagnostic logs, association of data collection rules to virtual machines, and AMBA alerts (all of them policy assignments) |
| Portal | Dashboards, scheduled notifications, and cost allocation |

## 2. The operations log workspace

### 2.1 Settings and their reasons

There is exactly one workspace, named `law-<root_id>-<short name>`, in `rg-<root_id>-logs-<short name>` in the management subscription.
It is created by [stacks/management/main.tf](../../stacks/management/main.tf).

```hcl
        sku = { name = "PerGB2018" }
        # Retention for analytics. Data past it is deleted. Tables kept for the long term are extended one by one below.
        retentionInDays = local.logging.retention_days
        # No daily ingestion cap (-1). When the cap is reached, the rest of that day's logs are lost,
        # and logs needed for audits and investigations go missing too. The brake on costs is the management subscription's budget notification.
        workspaceCapping = { dailyQuotaGb = -1 }
        features = {
          # Stop ingestion and queries with keys, and allow only Entra ID authentication.
          disableLocalAuth = true
          # Users can query only the logs of resources they can read (no permission on the whole workspace is needed).
          enableLogAccessUsingOnlyResourcePermissions = true
        }
```

(Lines 72-83 of [stacks/management/main.tf](../../stacks/management/main.tf))

| Setting | Value | Reason |
|:--|:--|:--|
| Pricing tier | Pay-as-you-go (`PerGB2018`) | You don't pay for what you don't use. A commitment tier costs money even when unused |
| Retention for analytics | 30 days (`retention_days` in `config/logging.yaml`) | The range included in the ingestion price |
| Daily ingestion cap | None (`-1`) | When the cap is reached, the rest of that day's logs are lost. Cost increases are caught by the budget notification |
| Key authentication | Disabled | Only Entra ID authentication is allowed |
| What can be read | Follows resource permissions | Users can query only the logs of resources they can read |
| Public endpoints | Enabled for both ingestion and query | Closing them needs Private Link, which has a fixed cost. Protection is Entra ID authentication and permissions |
| Replication to the secondary region | Toggle `log_replication` (disabled in both profiles) | It costs money in proportion to ingestion. Even in `production` it is disabled, because it cannot be combined with VM Insights or Container Insights |

These choices were decided in [ADR-0018](../adr/ADR-0018-cost-efficiency.en.md). When several approaches meet the same requirement, the cheaper one is chosen, and approaches whose billing stops while unused come first.
The cost of logs depends on how much is ingested and how long it is kept, so both are held down by settings.

### 2.2 Long-term retention

Only the tables that audits check later have their total retention extended to 365 days. Data past the analytics retention moves to long-term retention, which has a lower unit price.

```yaml
long_term_retention:
  # Records of subscription and management group operations
  AzureActivity: 365
  # Entra ID audit logs
  AuditLogs: 365
  # Entra ID sign-in logs (the 4 kinds above)
  SigninLogs: 365
  AADNonInteractiveUserSignInLogs: 365
  AADServicePrincipalSignInLogs: 365
  AADManagedIdentitySignInLogs: 365
```

(Lines 26-35 of [config/logging.yaml](../../config/logging.yaml))

Azure provides the tables, so Terraform only changes their settings (`azapi_update_resource.long_term_table` in `main.tf`).
Data in long-term retention is read with search jobs or restore.

### 2.3 How to change it

To change retention days and tables, edit [config/logging.yaml](../../config/logging.yaml). The meaning of each item is in [schemas/logging.schema.json](../../schemas/logging.schema.json).
To change the settings of the workspace itself, edit `stacks/management/main.tf` and look at the difference in the pull request's plan.
The live specs ([tests/spec/test_management.py](../../tests/spec/test_management.py)) check that the workspace is pay-as-you-go, that it accepts only Entra ID authentication, and the long-term tables.

## 3. What arrives, and by which mechanism

| Log | Mechanism that sends it | Code | Cost in `free` |
|:--|:--|:--|:--|
| Subscription activity log (operations in that subscription, and notices from Azure) | A diagnostic setting per subscription | `modules/subscription-settings/activity-log.tf` (section 4) | Ingestion is free |
| Records of operations on management groups | A diagnostic setting per management group (`Administrative` and `Policy`) | [stacks/management/diagnostics.tf](../../stacks/management/diagnostics.tf) | Ingestion is free |
| Resource diagnostic logs | Policy. When `resource_logs_all` is disabled, only the audit categories (`Deploy-Diag-LogsAudit`); when enabled, all of them (`Deploy-Diag-LogsCat`) | `gated_assignments` in `config/policy.yaml` | Depends on the amount ingested |
| Virtual machine performance and configuration | Policy associates the data collection rules with virtual machines | `data_collection_rules` in `stacks/management/main.tf` | Not associated in `free` |
| Entra ID audit logs and sign-in logs | A tenant-wide diagnostic setting | [stacks/management/entra-logs.tf](../../stacks/management/entra-logs.tf) | Depends on the amount (about 6 MB a day in the test tenant) |

Management group records do not appear in subscription activity logs. Policy cannot configure them, so the `management` stack places them.
Note that the comment at the top of [stacks/management/diagnostics.tf](../../stacks/management/diagnostics.tf) says "the subscription activity log and resource diagnostic logs are sent by policy",
but the activity log is now sent by Terraform (section 4).

A data collection rule (an Azure Monitor setting that decides what to collect from virtual machines) collects nothing just by being placed.

| Rule | Condition | What it collects |
|:--|:--|:--|
| `vminsights` | Always | Performance, and process and network dependencies (VM Insights) |
| `changetracking` | When the toggle `change_tracking` is enabled | Changes to files, software, and services, and inventory |

Policies switched by the toggles `vm_insights` and `change_tracking` associate the rules with virtual machines and assign the identity for the monitor agent (`id-<root_id>-ama-<short name>`).
The `policy` stack gives roles so that the remediation identities of the policies can use this identity and the rules (`vm_agent_role_assignments` in [modules/policy/main.tf](../../modules/policy/main.tf)).

### Entra ID logs

The setting that sends Entra ID logs is a tenant-wide setting. It belongs to no subscription and no management group.
The `management` stack places it ([stacks/management/entra-logs.tf](../../stacks/management/entra-logs.tf)). Seeding gives the CI identity `management`
rights on a scope that holds only this setting (`/providers/Microsoft.aadiam`). They are not rights to change users or groups.
The kinds sent are the 5 listed in `entra_id_logs` in [config/logging.yaml](../../config/logging.yaml). It has been confirmed that they can be sent even from a tenant without Entra ID licenses.

Azure does not let you create the diagnostic setting while the destination workspace does not exist. It is placed in the same stack as the workspace, so Terraform keeps the order,
and destroying removes them together. When `sentinel` is enabled, the same logs are also sent to the Sentinel workspace.
You can see whether they arrive in "Administration" → "Entra ID logs" in the portal ([src/alzportal/entra_logs.py](../../src/alzportal/entra_logs.py) reads the amount that arrived and the last time).

## 4. Per-subscription settings

### 4.1 Terraform places them

Settings placed on the subscription itself are placed by Terraform, not by policy remediation. This was decided in [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md).
The contents are in [modules/subscription-settings](../../modules/subscription-settings/main.tf), which is called once per subscription.

| Setting | File | Calling stack |
|:--|:--|:--|
| Send the activity log to the operations log workspace | `activity-log.tf` | `management` for the management and security subscriptions, `connectivity` for the connectivity one, `landing-zones` for vended ones |
| Service health notifications | `service-health.tf` | Same as above |
| Defender for Cloud plans and notification contacts | `defender.tf` | Same as above |
| AMBA placement and notifications (when `amba` is enabled) | `amba.tf` | Same as above |
| Send the activity log to Sentinel as well (when `sentinel` is enabled) | `sentinel.tf` | Same as above |

There are four reasons.

- What is placed shows in the plan. What remediation creates is not in the state and does not show in the plan.
- When the platform is destroyed, nothing is left to delete by hand. What remediation created remains after destroy.
- The settings are placed in the same run that vends the subscription. There is no waiting for remediation.
- The recipients can be decided per subscription (the platform team for platform subscriptions, the owner for vended ones).

The ALZ assignments that do the same (`Deploy-AzActivity-Log`, `Deploy-SvcHealth-BuiltIn`, `Deploy-AMBA-Res-SvcHlth`)
are not assigned, through `removed_assignments` in `config/policy.yaml` (section 3.3 of LRN-002).

### 4.2 The activity log is placed by "overwriting"

The setting that sends the activity log is not written as an ordinary resource. Only an overwrite (PUT), and a DELETE on destroy, are sent.

```hcl
resource "azapi_resource_action" "activity_log" {
  for_each = toset([local.placement])

  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.activity_log_setting_id
  method      = "PUT"

  body = {
    properties = {
      workspaceId = local.workspace
      logs = [
        for category in local.activity_log_categories : { category = category, enabled = true }
      ]
    }
  }
```

(Lines 30-44 of [modules/subscription-settings/activity-log.tf](../../modules/subscription-settings/activity-log.tf))

Measurements in a live environment showed that, after a subscription diagnostic setting was placed or deleted, some Azure endpoints returned old contents. The mismatch took about 30 minutes to clear.
An ordinary resource (`azapi_resource`) reads the current state before and after creating it, so recreating it right after deletion fails, wrongly reporting "already exists".
This happens when the platform is destroyed and deployed again right away. An overwrite does not read, so it does not fail.

In exchange, if the setting is deleted or changed from outside, this does not show as a difference in the plan. The daily live specs find it.
To place it again, increase the number used as the `for_each` key.

```hcl
  # Placement number. The Defender for Cloud plans and notification contacts, and the setting that sends the activity log, are placed by overwriting.
  # If they are deleted or changed from outside, this does not show as a difference in the plan (the daily live specs find it).
  # To place them again, increase this number by one. Every subscription is placed again on the next run
  # (docs/operations/OPS-003-operations.md).
  placement = "1"
```

(Lines 21-25 of [modules/subscription-settings/main.tf](../../modules/subscription-settings/main.tf))

### 4.3 Service health notifications

Outages on the Azure side, planned maintenance, advisories, and service retirement notices are sent by email ([modules/subscription-settings/service-health.tf](../../modules/subscription-settings/service-health.tf)).
An alert rule must be placed inside the subscription it watches, so one set of a resource group, an action group, and an alert rule is created per subscription.
The notices are not filtered by kind. New kinds still arrive.

The recipients are `contacts.platform_alerts` in `config/settings.yaml` for platform subscriptions, and the owner (`owner` of the definition) for vended subscriptions.
If the platform team also received the notices for vended subscriptions, the same notice would arrive as many times as there are vended subscriptions.

## 5. Defender for Cloud

Defender for Cloud is a service that assesses the security of Azure resources (recommendations and the secure score) and detects threats with paid plans.
[ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md) split it as follows.

| Part | Mechanism | Code |
|:--|:--|:--|
| Free assessment (recommendations, secure score) | The MCSB assignments (ALZ library). Exemptions for overlaps and platform decisions are in section 8 of LRN-002 | `modules/policy/benchmark.tf` |
| Paid plans | Placed by Terraform. Policy is not allowed to enable them | [modules/subscription-settings/defender.tf](../../modules/subscription-settings/defender.tf) |
| Notification contacts | Placed by Terraform | Same as above |

### 5.1 Plans

The plans enabled by default are listed in the toggle `defender_plans`.

| Profile | Plans enabled by default |
|:--|:--|
| `free` | `resource_manager`, `key_vault` |
| `production` | In addition to those 2: `servers_p2`, `storage`, `app_service`, `sql`, `sql_on_vm`, `open_source_databases`, `cosmos_db`, `containers`, `cspm`, `ai` |

- To change them per vending, write `defender_plans` in the landing zone definition. It goes through the request, pull request, approve, and apply route.
- Plans are placed by PUT with exactly what is written. Reading the current value and merging it would send back settings that Azure attaches even to disabled features, and that was rejected.
- On destroy (including when a plan is removed from the settings), the plan goes back to the free tier (`Free`) (`plan_off`).
- Plans not written in the settings are not touched.

The ALZ assignments that enable Defender for Cloud automatically (`Deploy-MDFC-Config-H224` and others) are not assigned.
This is so that the settings decide what is enabled in which subscription, and the plan shows it.

### 5.2 Notification contacts

High-severity alerts and critical-risk attack paths are sent by email.
The recipients are `contacts.security` in `config/settings.yaml`, the owner for vended subscriptions, and also people with the Owner role on the subscription.
Like the activity log, this is placed by overwriting; to place it again, increase `placement`.

### 5.3 Viewing recommendations

The portal reads recommendations and scores from Azure Resource Graph.
Users see them under "Security" of their own subscription, and platform administrators see those of all subscriptions together through "View recommendations" in "Administration".
Things to accept are requested as exemptions (sections 7 and 8 of LRN-002). The portal screens are covered in detail in LRN-009 (Using the portal).

![Viewing a subscription's costs, security, and compliance](../../portal/public/media/dashboard.en.gif)

## 6. Microsoft Sentinel

Microsoft Sentinel is a SIEM (a system that collects and analyzes logs to detect attacks) that finds security threats in logs.
It is placed only when the toggle `sentinel` is enabled (`production`). This was decided in [ADR-0040](../adr/ADR-0040-sentinel.en.md).

- It is enabled on a dedicated workspace `law-<root_id>-sentinel-<short name>` (`rg-<root_id>-security-<short name>`) in the security subscription. It is created by [stacks/management/sentinel.tf](../../stacks/management/sentinel.tf).
- It is kept separate from the operations log workspace, because Sentinel's price applies to everything ingested into the workspace it is enabled on. If virtual machine performance data and the like were put in too, that would also be charged at Sentinel's price.
- The retention for analytics is 90 days. On a workspace with Sentinel enabled, retention up to 90 days costs nothing. The operations log workspace (365 days) handles long-term retention.

| Log put in | Mechanism that sends it | Sentinel ingestion cost |
|:--|:--|:--|
| Activity log (all subscriptions) | `modules/subscription-settings/sentinel.tf` | None |
| Records of operations on management groups | `stacks/management/sentinel.tf` | None |
| Entra ID audit logs and sign-in logs | `stacks/management/entra-logs.tf` | Yes |
| Defender for Cloud alerts | Integration in the Defender portal (not put in the workspace) | None |

After enabling `sentinel`, connect the workspace in the Defender portal ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
Analytics rules start from the one Azure places when Sentinel is enabled (Fusion); the security team chooses the others in the Defender portal. Terraform does not hold them.

## 7. AMBA (Azure Monitor Baseline Alerts)

AMBA is a library that creates the alert rules Microsoft recommends, automatically, through policy. [ADR-0044](../adr/ADR-0044-amba.en.md) divided the work as follows.

| Part | Held by |
|:--|:--|
| Definitions and initiatives | The library (pinned version). Placed regardless of profile (they cost nothing) |
| Assignments that create alerts (13) | `gated_assignments` in `config/policy.yaml`. Only when the toggle `amba` is enabled (lines 82-97) |
| The location for subscription-wide rules `rg-<root_id>-amba-<short name>`, and the alert processing rule for notifications `apr-<root_id>-amba` | `modules/subscription-settings/amba.tf` |
| The identity used by log search alerts `id-<root_id>-amba-<short name>` | [stacks/management/amba.tf](../../stacks/management/amba.tf) |
| Monitoring Reader for that identity at the top management group | [modules/policy/amba.tf](../../modules/policy/amba.tf) |
| Cleanup when disabled | `uv run alzkit amba cleanup` (the `management` apply job) |

Notifications attach the same action group as the service health notifications, only to alerts raised by AMBA rules.
AMBA rules are recognized by strings contained in the alert description (`amba_alert_descriptions` in `modules/config`). Alerts that users create themselves are not touched.
The library's notification assignment (`Deploy-AMBA-Notification`) is not assigned, because it would make the recipient a single one for the whole platform.

### Why the cleanup searches every time

Per-resource metric rules are placed in the resource group of the target resource; they are not deleted when the assignment is removed, and they keep costing money.
So when `amba` is disabled, the `management` apply job searches Resource Graph for rules with the tag `_deployed_by_amba` and deletes them ([src/alzkit/amba.py](../../src/alzkit/amba.py)).
The plan job shows what will be deleted with `--dry-run`. When the platform is destroyed, everything is deleted with `--destroy` before the `management` stack is destroyed.

The rules are not held one by one in the Terraform state because, until the assignment is gone, policy recreates rules with the same names.
If they were held in the state, rules recreated after deletion would be treated as already deleted and left behind. Searching every time deletes recreated ones on the next run too.
When disabling `amba`, the AMBA assignments are also made non-enforcing before the `management` stack runs (detach; section 8 of LRN-004).

## 8. Export to immutable storage

To keep audit logs in the form regulations require, the tables kept for the long term are also exported to storage that nobody can delete (immutable storage).
This was decided in [ADR-0042](../adr/ADR-0042-log-archive.en.md).

| Item | Name | Created by | Condition |
|:--|:--|:--|:--|
| Resource group | `rg-<root_id>-archive-<short name>` | `log-archive` stack | Always |
| Storage (GRS) | `st<root_id>la<short name><6 characters>` | Same as above | Always (costs nothing while empty) |
| A container per table | `am-<table name in lowercase>` | Same as above | Always |
| Retention setting (365 days, appending allowed) | Per container | Same as above | Always |
| Lock of the retention setting | Per container | Same as above | When `log_immutable_export` is enabled and `immutable_export.locked` is `true` |
| Export rule `to-log-archive` | Workspace | `management` stack ([log-export.tf](../../stacks/management/log-export.tf)) | When `log_immutable_export` is enabled |

```hcl
resource "azapi_update_resource" "archive_retention" {
  for_each = azapi_resource.archive_container

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2026-09-01"
  parent_id = each.value.id
  name      = "default"

  body = {
    properties = {
      immutabilityPeriodSinceCreationInDays = local.archive.retention_days
      allowProtectedAppendWrites            = true
    }
  }
```

(Lines 165-177 of [stacks/log-archive/main.tf](../../stacks/log-archive/main.tf))

- Normally, the `log-archive` stack is not destroyed when the platform is destroyed (`destroy: on_request` in [config/stacks.yaml](../../config/stacks.yaml)). A rebuilt platform keeps using the same export destination.
  Only when "Also delete what normally stays" is chosen is it destroyed, after its retention policies are removed. If they are locked, nobody can delete it until the period passes, so it is left and the destroy continues.
- It is placed after `management-groups` and before `management`. The export rule cannot be created without the destination.
- The lock cannot be undone. Disabling the export does not remove it, and the period can be extended but not shortened. To try the export, set `locked` to `false` before enabling it, check it, and then set it to `true`.
- After Terraform first sets the period, it does not change it (`ignore_changes`). Extending it is manual work ([OPS-003](../operations/OPS-003-operations.en.md)). The live specs check that the configuration file and the actual period are the same.
- The storage has public access disabled and shared keys forbidden. The export needs the "trusted Azure services" exception. The `policy` stack places an exemption from just the one guardrail policy that denies this exception (`Deny-Storage-NetworkAclsBypass`), in the resource group of the export destination (section 7.2 of LRN-002).

## 9. Flow logs and Traffic Analytics

A VNet flow log is a record of the traffic that went through a VNet. It is collected on every VNet (hub and vended spokes), regardless of profile.
This was decided in [ADR-0041](../adr/ADR-0041-flow-logs.en.md). As long as the amount fits in the free allowance, the only cost even in `free` is storage.

| Item | Created by |
|:--|:--|
| The destination storage `st<root_id>fl<short name><6 characters>` (per region, in the operations log resource group) | [stacks/management/flow-logs.tf](../../stacks/management/flow-logs.tf) |
| Hub flow logs | [stacks/connectivity/flow-logs.tf](../../stacks/connectivity/flow-logs.tf) |
| Spoke flow logs | [stacks/landing-zones/flow-logs.tf](../../stacks/landing-zones/flow-logs.tf) |

- Records are deleted after 90 days, by one storage lifecycle management rule; the retention setting of each flow log is not used. That would add a rule for each flow log and hit the limit.
- Network Watcher does not accept storage without the "trusted Azure services" exception as a destination. So, as with the export destination, an exemption from just `Deny-Storage-NetworkAclsBypass` is placed in the operations log resource group.
- Traffic Analytics (a feature that analyzes flow logs to make the peers and volume of traffic easy to see) is the toggle `traffic_analytics`. It is enabled in `production` and sends to the operations log workspace every 60 minutes (every 10 minutes costs 1.5 times as much).
- The operations log workspace is not enclosed in a Network Security Perimeter, because that does not work with Traffic Analytics or Entra ID logs ([ADR-0043](../adr/ADR-0043-no-network-security-perimeter.en.md); section 9 of LRN-004).

## 10. Budgets and cost allocation

### 10.1 Budgets

A budget is a notification that tells you costs have gone up. It does not stop billing.

| Target | Where the amount is written | Created by | Recipients |
|:--|:--|:--|:--|
| Platform subscriptions | `budgets` in `config/settings.yaml` (`management`, `connectivity`, `security`) | [stacks/management/budgets.tf](../../stacks/management/budgets.tf) | `contacts.platform_alerts` |
| The subscription of the always-on part | `budgets.control_plane` in `config/settings.yaml` | `bootstrap` stack (kept even when the platform is destroyed) | Same as above |
| Vended subscriptions | `budget` in the landing zone definition | [stacks/landing-zones/main.tf](../../stacks/landing-zones/main.tf) | `owner` of the definition |

All of them use the same 3 notification levels (`budget_notifications` in [modules/config/outputs.tf](../../modules/config/outputs.tf) for the platform and always-on part, and a local value with the same name in `stacks/landing-zones/main.tf` for vended ones): when the month-end forecast is about to exceed 100% (`forecast-100`), and when the actual cost exceeds 80% and 100% (`actual-80`, `actual-100`).
Since the workspace has no ingestion cap (2.1), these budget notifications are the brake on costs.

### 10.2 Cost allocation

The platform's costs are divided in proportion to the costs of the vended subscriptions. This was decided in [ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md).

```text
Allocated amount for subscription i = P × (cost of i) ÷ (total cost of all vended subscriptions)
```

- P is the total actual cost of the platform subscriptions and the subscription of the always-on part. The cost of ingesting logs collected from users' subscriptions is also part of P.
- If you assume that users who use more also use more of the platform, making it proportional to cost is the easiest to explain.
- Cost Management allocation rules are not used. Their ratios are fixed at creation, and recreating them needs billing account administrator rights.
- The portal does the calculation and does not store the results (`allocate` in [src/alzportal/costs.py](../../src/alzportal/costs.py)). So that the rounded total matches P, it adds one unit at a time in order of the largest remainder.

The ingestion cost of users who produce many logs is also allocated to everyone. So the logs collected centrally are limited to the kinds needed for audits and security,
and the rule is that users keep detailed application logs in their own workspaces ("Consequences" in ADR-0015).

## 11. Dashboards and scheduled notifications

The portal reads costs, recommendations, and compliance from Azure and shows them. This was decided in [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md).
It avoids adding a dedicated analytics platform or parts that run all the time.

| Mechanism | Contents |
|:--|:--|
| What it reads | Azure Resource Graph (recommendations, scores, policy states, Advisor) and Cost Management (costs) |
| Permissions | The portal's managed identity is Reader on the top management group. On the subscription of the always-on part, only Cost Management Reader |
| What is shown | Only the subscriptions on which the person holds a role |
| How long results are kept | Costs for 6 hours, recommendations and noncompliance for 10 minutes |

Scheduled notifications are run by a scheduled job in the same environment as the portal (`python -m alzportal notify`), at the configured frequency (weekly or daily; weekly by default) ([src/alzportal/notices.py](../../src/alzportal/notices.py)).

- There are 3 kinds of items: Defender for Cloud recommendations with "High" severity, noncompliance with policies marked "important" in the settings, and exemptions within 30 days of their expiry or past it (vended subscriptions only).
- For each subscription, only the latest run is kept as notices, and items added since the previous run are marked. Each run records the secure score (because Azure does not return past scores).
- When turned on in the settings, the same contents are also sent by email (Azure Communication Services). The recipient is `owner` of the definition for vended subscriptions, and `contacts.security` for the others.
- The notices are the source of truth; email is an extra. Even if an email does not arrive, opening the portal tells you.

Immediate notification of high-severity alerts is done not by scheduled notifications but by Defender for Cloud's email notifications (5.2).

![Viewing the run records of scheduled notifications, and whether Entra ID logs are arriving](../../portal/public/media/notices.en.gif)

## 12. Toggles only in production

The toggles for logs and security are as follows. The values are in [config/profiles/free.yaml](../../config/profiles/free.yaml) and [config/profiles/production.yaml](../../config/profiles/production.yaml).

| Toggle | `free` | `production` | What changes | Code |
|:--|:--|:--|:--|:--|
| `sentinel` | Disabled | Enabled | The Sentinel workspace and the settings that send to it | `stacks/management/sentinel.tf`, `modules/subscription-settings/sentinel.tf`, seeding |
| `amba` | Disabled | Enabled | AMBA assignments, placement and notifications, identity | `config/policy.yaml`, `modules/subscription-settings/amba.tf`, `stacks/management/amba.tf` |
| `log_immutable_export` | Disabled | Enabled | The export rule, and the lock of the retention setting | `stacks/management/log-export.tf`, `stacks/log-archive/main.tf` |
| `resource_logs_all` | Disabled | Enabled | Diagnostic logs go from audit categories only to all categories | `config/policy.yaml` |
| `vm_insights` | Disabled | Enabled | VM Insights assignments | `config/policy.yaml` |
| `change_tracking` | Disabled | Enabled | Change tracking assignments and data collection rule | `config/policy.yaml`, `stacks/management/main.tf` |
| `traffic_analytics` | Disabled | Enabled | Traffic Analytics | `stacks/connectivity/flow-logs.tf`, `stacks/landing-zones/flow-logs.tf` |
| `defender_plans` | 2 | 12 | Paid plans | `modules/subscription-settings/defender.tf` |
| `log_replication` | Disabled | Disabled | Replication to the secondary region | `stacks/management/main.tf` |

What is placed in both profiles: the operations log workspace, long-term retention, the activity log and service health notifications, the free assessment, flow logs, budgets, and the empty export destination.
The rule that `free` and `production` may differ only in items that cost money is covered in LRN-001 (Overview and philosophy).

After choosing a profile, you can change values item by item. Only the changed items are written in `toggles` in `config/settings.yaml` (this was decided in [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md)).
In the portal, you change them as a request from "Change the platform configuration" in "Administration". Items that cost money show what costs money.
If both `log_replication` and `vm_insights` are enabled, `uv run alzkit validate` fails ([src/alzkit/validate.py](../../src/alzkit/validate.py)).
When a part that was enabled is disabled, a step that makes the users of it let go first (detach) runs inside the pipeline ([ADR-0047](../adr/ADR-0047-detach-before-removal.en.md); section 8 of LRN-004).

![Choosing the platform configuration by profile and parts, and submitting it as a request](../../portal/public/media/settings.en.gif)

## Check your understanding

```quiz
? Why is there no daily ingestion cap on the operations log workspace?
- Because a cap would change the workspace's pricing tier
+ Because when the cap is reached, the rest of that day's logs are lost, and the logs needed for audits and investigations go missing. Cost increases are caught by the budget notification
- Because Azure does not allow setting a cap
> As in ADR-0018 and the comment in stacks/management/main.tf. Stopping ingestion removes the logs exactly when you want to investigate.
> The brake on costs is the management subscription's budget notification.
```

```quiz
? Someone deleted the setting that sends a subscription's activity log, in the Azure portal. What happens?
- A difference appears in the next plan, and apply puts it back
+ No difference appears in the plan. The daily live specs find it, and increasing placement in modules/subscription-settings/main.tf places it again on the next run
- Policy remediation recreates it the next day
> This setting is placed by overwriting (PUT) and the current state is not read. Azure can return old contents, and reading would make it impossible to recreate right after deletion (ADR-0029).
> The policy assignments that do the same are removed with removed_assignments.
```

```quiz
? Why can the management stack place the setting that sends Entra ID logs, which is a tenant-wide setting?
- Because the CI identity is given the Global Administrator role
- Because anyone can send Entra ID logs
+ Because seeding gives the management identity rights on a scope that holds only this setting
> The scope is /providers/Microsoft.aadiam. These rights cannot change users or groups.
> The setting is in the same stack as the destination workspace, so Terraform keeps the order, and destroying removes them together.
> You check whether they arrive in "Entra ID logs" in "Administration" in the portal.
```

```quiz
? Why is Sentinel enabled on a dedicated workspace instead of the operations log workspace?
+ Because Sentinel's price applies to everything ingested into the workspace it is enabled on, so only the logs used for security monitoring are put in
- Because Sentinel cannot be enabled in the management subscription
- Because the operations log workspace keeps data for only 30 days
> As in ADR-0040. If it were enabled on the operations log workspace, which also receives virtual machine performance data and so on, Sentinel's price would apply to that volume too.
> The activity log has no ingestion cost even in Sentinel.
```

```quiz
? You enabled log_immutable_export, set immutable_export.locked to true, and applied. Which of these can you not do afterward?
- Disable the export
- Extend the retention period
+ Shorten the retention period, or delete exported logs or the storage before the period passes
> A locked retention setting cannot be undone; it can only be extended. Disabling the export leaves the lock in place.
> That is why the export destination is in the log-archive stack, which is kept even when the platform is destroyed (ADR-0042).
```

## Summary

- The center of logging is the single operations log workspace in the management subscription: pay-as-you-go, 30-day retention, no cap, Entra ID authentication only. The audit tables are kept for 365 days.
- The activity log, service health, and Defender for Cloud are placed by `modules/subscription-settings`, from the stack responsible for each subscription. They are not left to policy remediation.
- Management group records and Entra ID logs are sent by the `management` stack, and resource diagnostic logs and virtual machine monitoring by policy.
- Sentinel, AMBA, the export to immutable storage, Traffic Analytics, all-category diagnostic logs, and most paid plans are toggles enabled only in `production`.
- Budgets only notify; they do not stop billing. Cost allocation, dashboards, and scheduled notifications are computed by the portal from what it reads from Azure.

Next, [LRN-004 (Network)](LRN-004-network.en.md) covers the hub and spoke, DNS, the `production` parts, and the detach that runs when a part is removed.

## Learn more

- [DES-004 Detailed design (log platform, notifications, budgets)](../design/DES-004-management.en.md): The whole design of the workspace, the mechanisms that send logs, costs, recipients, and budgets
- [ADR-0018](../adr/ADR-0018-cost-efficiency.en.md): Choosing the cheaper approach for the same requirement, and how log collection and retention were decided
- [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md): Why Terraform places the per-subscription settings, and the problem of Azure returning old contents
- [ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md): How Defender for Cloud plans, notification contacts, and recommendations are handled
- [ADR-0040](../adr/ADR-0040-sentinel.en.md): The decision to enable Sentinel on a dedicated workspace and limit the logs put in
- [ADR-0044](../adr/ADR-0044-amba.en.md): AMBA alerts, and how notification recipients and cleanup are divided
- [ADR-0042](../adr/ADR-0042-log-archive.en.md): The immutable export destination, and the conditions for the lock
- [ADR-0041](../adr/ADR-0041-flow-logs.en.md): VNet flow logs and Traffic Analytics
- [ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md): The formula for allocating the platform's costs
- [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md): The decision that the portal builds dashboards and scheduled notifications from what it reads from Azure
- [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md): The decision to let toggles be changed item by item in the portal
- [OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md): Deploying and destroying the platform, and how to check the Entra ID logs
- [OPS-003](../operations/OPS-003-operations.en.md): Everyday operations, such as the placement number and how to extend the retention period
