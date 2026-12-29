---
id: DES-004
title: Detailed design (log platform, notifications, budgets)
status: approved
updated: 2026-12-29
source_hash: "2c5787b58869"
---

# Detailed design (log platform, notifications, budgets)

The design of the operations log destination, the preparation for monitoring virtual machines, notifications to platform administrators, and the budgets of the platform subscriptions.
Created by the `management` stack. The overall approach is in [DES-001](DES-001-architecture.en.md), identities and permissions are in
[DES-002](DES-002-control-plane.en.md), and policies are in [DES-003](DES-003-governance.en.md).

## 1. Structure

```mermaid
flowchart TB
  subgraph MGMT[Management subscription / rg-alz-logs-jpe]
    LAW[(law-alz-jpe<br>Operations log destination)]
    DCR[Data collection rules<br>dcr-alz-purpose-jpe]
    UAMI[id-alz-ama-jpe<br>Identity for the monitoring agent]
  end
  subgraph SUBS[Platform subscriptions]
    BUD[budget-alz-name<br>Budget]
  end
  POL[Policies<br>policy stack] -. Specified as destination .-> LAW
  POL -. Associated with virtual machines .-> DCR
  POL -. Assigned to virtual machines .-> UAMI
  DCR --> LAW
  BUD -- Email --> ADM[Platform administrator]
```

| Thing | Name | Location |
|:--|:--|:--|
| Resource group | `rg-<root_id>-logs-<short name of the region>` | Management subscription |
| Workspace | `law-<root_id>-<short name of the region>` | The resource group above |
| Data collection rules | `dcr-<root_id>-<purpose>-<short name of the region>` | Same as above |
| Identity for the monitoring agent | `id-<root_id>-ama-<short name of the region>` | Same as above |
| Budget | `budget-<root_id>-<name of the subscription>` | Each platform subscription |
| Budget of the always-on part (when `budgets.control_plane` is written) | `budget-<root_id>-control-plane` | Subscription of the always-on part. Created by the `bootstrap` stack, and kept even when the platform is destroyed |
| Diagnostic settings of management groups | `to-law-<root_id>-<short name of the region>` | Each management group of the production hierarchy |
| Resource group of the log export destination | `rg-<root_id>-archive-<short name of the region>` | Management subscription. Created by the `log-archive` stack, and kept even when the platform is destroyed ([ADR-0042](../adr/ADR-0042-log-archive.en.md)) |
| Storage of the log export destination | `st<root_id>la<short name of the region><6 characters>` | The resource group above |
| Storage that flow logs are written to (per region) | `st<root_id>fl<short name of the region><6 characters>` | The resource group of the operations logs |
| Export rule (when `log_immutable_export` is enabled) | `to-log-archive` | Workspace |
| Resource group of Sentinel (when `sentinel` is enabled) | `rg-<root_id>-security-<short name of the region>` | Security subscription |
| Workspace of Sentinel (same as above) | `law-<root_id>-sentinel-<short name of the region>` | The resource group above |

Names follow from the naming rules. The policy stacks build IDs with the same rules, and use them as parameters of the assignments.

### How logs are sent

| Log | How it is sent | Cost on `free` |
|:--|:--|:--|
| Activity log of subscriptions | A diagnostic setting per subscription. Placed by the stack responsible for that subscription (chapter 6) | Ingestion is free |
| Records of operations on management groups | Diagnostic settings of this stack. Cannot be set by policy | Ingestion is free (the same table as the activity log) |
| Resource diagnostic logs | Policies. `free` sends only the audit categories, `production` sends all (toggle `resource_logs_all`) | Costs according to the amount ingested |
| Performance and configuration of virtual machines | Policies associate the data collection rules of chapter 5 with virtual machines | Not associated on `free` |
| Entra ID audit logs and sign-in logs | One tenant-wide diagnostic setting. The categories sent are `entra_id_logs` in `config/logging.yaml`. The `management` stack places it. Seeding grants the management identity the permission to write this tenant setting (Contributor on the scope `/providers/Microsoft.aadiam`; chapter 4 of [DES-002](DES-002-control-plane.en.md)). Whether logs arrive is shown in "Administration" in the portal | Costs according to the amount ingested. About 6 MB per day in the verification tenant, within the free grant |

Logs from users' subscriptions are also collected in the same workspace, with the same mechanism (FR-MGT-09).

| Log | Location | Who pays |
|:--|:--|:--|
| Activity log | Workspace for operations logs | Ingestion is free |
| Diagnostic log categories needed for audit and security | Workspace for operations logs | Included in the platform cost, and allocated in proportion to users' costs ([ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md)) |
| Detailed application logs (execution logs, performance, traces) | A workspace that users create in their own subscription | Users (shown directly on their bill) |

The "send settings" this stack creates are those of the management groups, Entra ID, and the activity logs of the management and security subscriptions.
Resource diagnostic logs are set by policies, so they are not created with Terraform (the same logs would be sent twice).

The order of the production stacks is "management groups → `management` → policies". Policies refer to the resources created here,
assign the remediation identities roles targeting the workspace, and protect the identity for the monitoring agent from deletion
([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).

## 2. Cost

List prices as of 2026-12-18 (Japan East, US dollars). Checked with the public Azure pricing API.

| Thing | Cost |
|:--|:--|
| Workspace | No fixed cost. Decided by the amount ingested and the amount retained |
| Ingestion (Analytics logs) | USD 3.34 per GB. Free up to 5 GB per month per billing account |
| Analytics retention | Free up to 31 days after ingestion (90 days for the activity log). Beyond that, USD 0.15 per GB-month |
| Long-term retention | USD 0.029 per GB-month |
| Export to immutable storage (`log_immutable_export`) | USD 0.145 per GB exported, plus the storage cost of the destination storage (GRS). Nothing is exported on `free` (the destination is empty and costs nothing) |
| Email notifications | Free up to 1,000 emails per month |
| Data collection rules, managed identities, action groups, budgets | Free |

There is no fixed cost on `free`. The cost is decided by the ingestion volume,
and ingestion of the activity log is free, so the default configuration is expected to stay within the free grant
(check the actual volume in the `Usage` table after deployment).

Choices made to keep costs down ([ADR-0018](../adr/ADR-0018-cost-efficiency.en.md)):

| Choice | Reason |
|:--|:--|
| The pricing tier is pay-as-you-go (PerGB2018) | Commitment tiers (minimum 100 GB per day) cost money even when not used |
| Analytics retention is 30 days | Within the free range. Extending it adds retention costs to all tables |
| Long-term retention only for the tables used for audit | About one fifth of the unit price of analytics retention. Can be specified per table |
| Ingestion and queries are received on public endpoints | Closing them needs Private Link (Azure Monitor Private Link Scope and private endpoints), which has a fixed cost. Protection is Entra ID authentication and permissions |
| No replication to the secondary region | It costs according to the ingestion volume (about USD 0.36 per GB). Toggle `log_replication` |

## 3. Log destination

| Setting | Value | Reason |
|:--|:--|:--|
| Region | Primary region | |
| Pricing tier | Pay-as-you-go (PerGB2018) | Chapter 2 |
| Analytics retention | `retention_days` in `config/logging.yaml` (30 days) | Chapter 2 |
| Daily ingestion cap | None | Chapter 4 |
| Key-based authentication | Disabled | Only Entra ID authentication is allowed. Removes the path through which shared keys could leak |
| Access scope | Follows resource permissions | Users can query only the logs of resources they can read. No need to hand out permissions on the whole workspace |
| Public endpoints | Enabled for both ingestion and queries | Chapter 2 |
| Replication to the secondary region | Only when `log_replication` is enabled | Chapter 2 |

### Long-term retention

Write the tables and their total retention period (days) in `long_term_retention` in `config/logging.yaml`.
Data past the analytics retention moves to long-term retention. Data in long-term retention is read with search jobs or restore.

| Table | Total retention period | Content |
|:--|:--|:--|
| `AzureActivity` | 365 days | Records of operations on subscriptions and management groups |
| `AuditLogs` | 365 days | Entra ID audit logs |
| `SigninLogs` | 365 days | Entra ID sign-ins of people |
| `AADNonInteractiveUserSignInLogs` | 365 days | Entra ID sign-ins of people that need no interaction (token refresh) |
| `AADServicePrincipalSignInLogs` | 365 days | Entra ID sign-ins of apps |
| `AADManagedIdentitySignInLogs` | 365 days | Entra ID sign-ins of managed identities |

- The tables are provided by Azure. Terraform changes only their settings (the total retention period).
- Until the settings at the source exist (the diagnostic setting per subscription for the activity log, and the tenant-wide diagnostic setting for the Entra ID logs), the tables stay empty.
- Export to immutable storage (`log_immutable_export`) is an additional measure for `production`. See the next section.

### Export to immutable storage

On `production`, the tables kept in long-term retention are also exported to storage that nobody can delete ([ADR-0042](../adr/ADR-0042-log-archive.en.md)).
This is because workspace logs can be deleted by the administrators of the workspace, and destroying the platform deletes the workspace together with its logs.

| Thing | Content | Stack that creates it |
|:--|:--|:--|
| Resource group and storage of the export destination | Created regardless of the profile (costs nothing when empty). Kept even when the platform is destroyed | `log-archive` (before `management`) |
| A container per table `am-<table name>` | Where the export writes. Created before the export | `log-archive` |
| Retention setting per container | The period is `immutable_export.retention_days` in `config/logging.yaml` (365 days). Overwriting and deleting blobs is denied until the period has passed. Only appending to append blobs is allowed | `log-archive` |
| Lock of the retention setting | When `log_immutable_export` is enabled and `immutable_export.locked` is `true`. Cannot be undone | `log-archive` |
| Deleting blobs past the period | One lifecycle management rule | `log-archive` |
| Export rule | When `log_immutable_export` is enabled. It is part of the workspace, so it is deleted when the platform is destroyed | `management` |

| Setting | Value | Reason |
|:--|:--|:--|
| Redundancy | GRS (replicated to the paired region) | The audit trail is not lost in a region outage. The exported volume is small |
| Public access, shared keys | Disabled, forbidden | As the guardrail (`Enforce-GR-Storage0`) requires |
| Firewall exception | Trusted Azure services | The export cannot write without this exception. The `policy` stack exempts only the one policy that denies the exception, in this resource group |
| Resource instance rules | Not declared by Terraform | "Sensitive data discovery" of Defender for Cloud adds a rule for its own scanner. The live specs confirm that the scanner is the only target ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)) |
| Retention of deleted containers and blobs | 7 days | As the guardrail requires (for blobs, those after lifecycle management deleted them) |

- The retention period is not changed after Terraform first sets it. After it is locked, it can only be extended, and it can be extended at most 5 times.
  When extending it, a person does it with the procedure in [OPS-003](../operations/OPS-003-operations.en.md). The live specs check that the settings file and the actual period are the same.
- To try the export, set `locked` to `false` before enabling `log_immutable_export`, and set it to `true` after confirming that it can write.
- Once locked, it stays locked even if you go back to `free` (even if the export is stopped).

### Microsoft Sentinel

The toggle `sentinel` (enabled on `production`) places a workspace dedicated to Sentinel in the security subscription
([ADR-0040](../adr/ADR-0040-sentinel.en.md)). Sentinel pricing applies to everything ingested into the workspace,
so it is separate from the operations log workspace, and only logs used for security monitoring are put in it.

| Item | Value |
|:--|:--|
| Analytics retention | 90 days (with Sentinel, retention costs nothing up to 90 days) |
| Key-based authentication, access scope, public endpoints | Same as the operations log workspace |
| Activity log | Sent from all subscriptions with the diagnostic setting `to-law-<root_id>-sentinel-<short name of the region>` (no ingestion cost) |
| Records of operations on management groups | Sent from the management groups of the production hierarchy with a diagnostic setting of the same name (no ingestion cost) |
| Entra ID logs | `entra_id_logs` in `config/logging.yaml`. Sent with a tenant diagnostic setting of the same name |
| Defender for Cloud alerts | Arrive through the Microsoft Defender portal integration. No data connector is placed in the workspace |
| Analytics rules | What Azure places when Sentinel is enabled (Fusion). Others are chosen in the Microsoft Defender portal |

The settings that send to the operations log workspace are kept as they are. The step after enabling Sentinel
(connecting it in the Microsoft Defender portal) is in "Start using Sentinel" of [OPS-001](../operations/OPS-001-initial-setup.en.md).

## 4. Ingestion volume

No daily ingestion cap is set (the workspace setting is `-1`).

- When the cap is reached, the rest of the day's logs are not ingested, and are lost. Logs needed for audit and investigation would be missing too.
- The ingestion volume is kept down by the kinds of logs collected (chapter 1; only what is used for queries and notifications goes into analytics).
- An increase in cost is noticed through the budget notifications of the management subscription (chapter 7).
  The AMBA "cap reached" alert is not created (there is no cap, so it never fires; rules also cost money;
  [ADR-0044](../adr/ADR-0044-amba.en.md)).
  When the cost increases, check which tables increased in the `Usage` table of the workspace.

## 5. Preparing to monitor virtual machines

Logs of virtual machines are sent by the Azure Monitor Agent, following data collection rules.
This stack places the rules and the identity for the agent. Associating them with virtual machines and assigning the identity is done by policies.

| Data collection rule | What it collects | Condition for creating it | Condition for the policy that associates it |
|:--|:--|:--|:--|
| `vminsights` | Performance, processes and their network dependencies | Always | `vm_insights` is enabled |
| `changetracking` | Changes of files, software and services, inventory | `change_tracking` is enabled | `change_tracking` is enabled |

- Placing a rule alone collects nothing and costs nothing. On `free`, the policies that associate them are not assigned
  (3.4 of [DES-003](DES-003-governance.en.md)).
- `changetracking` needs the solution (`ChangeTracking`) that provides its destination tables
  in the workspace. It is installed under the same condition as the rule.
  After the solution is installed, it takes a few tens of seconds for the tables to exist, so creating the rule is retried.
- The identity for the monitoring agent is protected from deletion by an ALZ policy (`DenyAction-DeleteUAMIAMA`).
- The roles to attach the identity to virtual machines and to associate them with the change tracking rule are given to the remediation
  identities by the `policy` stack (section 3.2 of [DES-003](DES-003-governance.en.md)).

## 6. Notification recipients

The notifications that reach platform administrators are the budget notifications (chapter 7), and the Service Health notifications and AMBA alerts of the platform subscriptions (the table below).
The recipient of all of them is `contacts.platform_alerts` in `config/settings.yaml`.

- If a placeholder address remains as a recipient, the validation before deployment (`alzkit validate --strict`) fails.

### Per-subscription settings

The same settings are placed once in every subscription (`modules/subscription-settings`).
They are placed by the stack responsible for the subscription. This stack places them in the management and security subscriptions.
The `connectivity` stack places them in the connectivity subscription, and the `landing-zones` stack in vended subscriptions.
No stack places them in the identity subscription (which can be omitted) yet. To use one, it has to be added to the targets of this stack,
and the identity of this stack needs Owner on the identity subscription.
They are not left to policy remediation ([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)).
The only differences by profile are sending the activity log to Sentinel, the Defender for Cloud plans and the AMBA alerts.

| Setting | Content | Recipient |
|:--|:--|:--|
| Sending the activity log | The diagnostic setting `to-law-<root_id>-<region>`. Sends all categories to the operations log workspace. When `sentinel` is enabled, a second diagnostic setting also sends them to the Sentinel workspace | None |
| Service Health notifications | In `rg-<root_id>-service-health-<region>`, the action group `ag-<root_id>-service-health` and the alert rule `alert-<root_id>-service-health`. Reports outages, planned maintenance, advisories and retirement notices on the Azure side | `contacts.platform_alerts` for the platform subscriptions. For vended subscriptions, only the person responsible for each |
| Defender for Cloud | Paid plans and notification contacts. Which plans are enabled, and how that is decided, is in [ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md) | `contacts.security` and the person responsible for the vending. The owners of the subscription also receive them |
| AMBA alerts (when `amba` is enabled) | The place for alerts `rg-<root_id>-amba-<region>`, with the alert processing rule `apr-<root_id>-amba` in it. The alert rules are created by AMBA policies ([ADR-0044](../adr/ADR-0044-amba.en.md)). Rules that watch the whole subscription are created in the place for alerts, and per-resource metric rules in the resource group of that resource. The processing rule identifies alerts of AMBA rules by their description, and attaches the Service Health action group (it is not attached to alerts that users created) | Same as the Service Health notifications |

- All of them are deleted when the platform is destroyed or a vending is canceled (the Defender for Cloud plans go back to the free tier).
- Sending the activity log and the Service Health notifications cost nothing.
- AMBA alert rules cost money (metric alerts per monitored time series, log search alerts per evaluation frequency, monthly).
  When `amba` is disabled, the place for alerts is deleted together with its resource group. Rules created outside the place for alerts (tag `_deployed_by_amba`) are
  found under the top-level management group with Resource Graph and deleted by the apply job of this stack (`alzkit amba cleanup`;
  what is deleted is shown by the plan job, and if there is anything, the apply job runs even when there are no differences). Before disabling it,
  the AMBA assignments are made not to enforce ([ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)). What the policies recreate
  before the assignments are gone is also deleted in the next run.
  When the platform is destroyed, the pipeline deletes all rules with the same tag before this stack is destroyed (`alzkit amba cleanup --destroy`).
- AMBA log search alerts read the logs of resources in each subscription with the identity `id-<root_id>-amba-<region>` (which this stack creates in the operations log resource group).
  The `policy` stack assigns the Monitoring Reader role at the top-level management group.
- If the Service Health notifications are changed from outside, a difference shows in the plan, and the daily run puts them back.
- The setting that sends the activity log, and the Defender for Cloud plans and notification contacts, are placed by overwriting. Changes from outside do not show as a difference in the plan.
  The daily live specs find them and open a failure issue. How to place them again is in chapter 4 of [OPS-003](../operations/OPS-003-operations.en.md).
  The reason for placing them by overwriting is in [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md) (both after placing and after deleting, Azure returns stale content for about 30 minutes).

## 7. Budgets

A monthly budget is placed on each platform subscription. The amounts are `budgets` in `config/settings.yaml` (in the billing currency).

| Notification | Condition |
|:--|:--|
| Forecast | The forecast for the end of the month exceeds 100% of the budget |
| Actual | Actual costs exceed 80% and 100% of the budget |

- The recipient is `contacts.platform_alerts`.
- A budget only notifies; it stops neither billing nor resources.
- The start date of a budget is the first day of the month in which it was created. Azure does not accept budgets whose start date is a past month.
  After creation, the start date is excluded from Terraform's differences.
- All budgets are created by the `management` stack. On the connectivity subscription (and the identity subscription, if there is one),
  the identity of this stack is given only permission to handle budgets (chapter 8).
- The budget of the subscription of the always-on part is created by the `bootstrap` stack, only when an amount is written in `budgets.control_plane`.
  The notifications are the same as above. The costs of the portal and the state storage continue even when the platform is destroyed, so the budget is kept too.
- Budgets of vended subscriptions are created from the landing zone definitions.

## 8. Identities and permissions

The `management` stack is applied with the CI identity `management`. Its roles are assigned by the `bootstrap` stack
(the list is in "Identities and permissions" of [DES-002](DES-002-control-plane.en.md)).

- Owner on the management and security subscriptions, Cost Management Contributor on the connectivity subscription (and the identity subscription, if there is one) (budgets),
  and Monitoring Contributor on the production hierarchy (diagnostic settings of management groups).
- It is Owner because enabling "sensitive data discovery" of Defender for Cloud needs permission to assign roles
  ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).
- It registers the resource providers written in `resource_providers` in `config/stacks.yaml`
  ([ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md)).

## 9. Destroy and redeploy

The list of what is deleted and what remains is in [OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md).

- The per-subscription settings (chapter 6) are deleted. The paid Defender for Cloud plans are put back to the free tier.
- Policies are destroyed first. This stack is destroyed after the policy that denies deleting the identity for the monitoring agent is gone.
- The workspace remains in a recoverable state for 14 days after deletion (Azure soft delete). Recreating it with the same name brings it back with its logs.
  The pipeline does not delete it in an unrecoverable way (permanent deletion), so that audit logs are not lost when the platform is rebuilt.
- The log export destination (the `log-archive` stack) is normally not destroyed. A destroy with "Also delete what normally stays" selected deletes it.
  However, once the retention setting is locked, exported logs cannot be deleted until the period has passed.

## 10. Tests

The live specs are in `tests/spec/test_management.py`. What they check, and how it maps to the requirements, is in
[chapter 9 of the requirements document](../requirements/REQ-001-requirements.en.md) (generated).

## 11. Open decisions

None.
