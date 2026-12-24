---
id: ADR-0029
title: Terraform places the per-subscription settings, instead of policy remediation
status: approved
updated: 2026-12-20
source_hash: "19a55405bce0"
---

# ADR-0029: Terraform places the per-subscription settings, instead of policy remediation

## Context

Some settings should be placed once in every subscription, the same in each.

- The setting that sends the activity log (the record of operations in the subscription) to the destination of the operations logs
- Service Health notifications (outages on the Azure side, planned maintenance, advisories)
- The Defender for Cloud plans and notification recipients (decided in [ADR-0016](ADR-0016-defender-for-cloud.en.md))

The ALZ library places these with policy remediation (`Deploy-AzActivity-Log`, `Deploy-SvcHealth-BuiltIn`).
This approach had the same problems as with Defender for Cloud.

- What is placed does not show in the plan.
- What remediation creates is not in the Terraform state. It remains even when the platform is destroyed or a vending is cancelled.
  What remained could only be removed by hand.
- Existing subscriptions do not get it until a remediation task is run.
- Notices about a vended subscription do not reach its owner (the only recipient is the platform team).

## Decision

- Terraform places the per-subscription settings (`modules/subscription-settings`).
  The module is called once per subscription.
- It is called by the stack responsible for that subscription: `management` for the management and security subscriptions,
  `connectivity` for the connectivity subscription, and `landing-zones` for vended subscriptions.
- ALZ assignments that do the same thing are not assigned (`removed_assignments` in `config/policy.yaml`).
- There is no difference between profiles. The same things are placed in both `free` and `production`. None of them cost money.

| Setting | Content | Recipients |
|:--|:--|:--|
| Sending the activity log | Diagnostic setting `to-<workspace name>`. Sends every category to the operations log workspace | None |
| Service Health notifications | In the resource group `rg-<root_id>-service-health-<region>`, one recipient (action group) and one alert rule. Not narrowed by the type of notice | For platform subscriptions, the platform team (`contacts.platform_alerts`). For vended subscriptions, their owner |
| Defender for Cloud | [ADR-0016](ADR-0016-defender-for-cloud.en.md) | The platform security team, and the owner of the vending |

- The destination workspace is in the management subscription. To set it as the destination from another subscription,
  permissions on the workspace are needed. The `connectivity` and `vending` identities are given, on the management subscription, a role with only the operations needed for that
  (`<root_id>-log-destination`: reading the workspace and setting it as a destination).
  They cannot read the logs in the workspace.
- All of these are removed when the platform is destroyed and when a vending is cancelled.
- The setting that sends the activity log is handled with an "overwrite to place" operation and a "delete" operation (the same as the Defender for Cloud notification recipients).
  Terraform is not made to read the current state. The reason is in "Azure returns old content" below.

### Azure returns old content

After a diagnostic setting of a subscription is placed, deleted or changed, Azure can return the old content for a while.
Measurements in the live environment showed the following.

- On the Azure side there are many endpoints that receive requests (several per region). The diagnostic settings of the same subscription
  can look different depending on the endpoint. A placed setting can be returned as "not there", and a deleted setting as "there".
- The mismatch cleared about 30 minutes after the last create, change or delete.
- When a setting with a different name and the same destination is placed through an endpoint that still shows old content, it is refused with "the destination is already in use".
  Overwriting with the same name is not refused.
- A delete takes effect even through an endpoint where the setting looks "not there".
- When a setting was deleted 2 seconds after it was placed, the deleted setting still appeared on some endpoints after an hour.
  Deleting it again removed it from every endpoint. Terraform does not delete right after placing.
- Which endpoint receives a request cannot be chosen (Microsoft recommends using the endpoint that does not specify a region).

If it is written as an ordinary resource (`azapi_resource`), Terraform reads "does it already exist" before creating, and reads again after creating.
When it is recreated right after a delete, old content is returned and it fails, wrongly reporting "already exists".
This happens when the platform is destroyed and deployed again right away. Placing it with an overwrite does not read, so it does not fail.

## Reasons

- What is placed shows in the plan. If the Service Health notifications are changed or deleted by hand,
  the next plan shows it as a difference, and the daily run puts them back.
- Nothing is left to remove by hand after the platform is destroyed.
- A vended subscription gets them in the same run that vends it. There is no waiting for remediation.
- Service Health notices reach the people who use the subscription.
  The platform team receives only those for the platform subscriptions. If it also received those for vended subscriptions,
  the same notice would arrive as many times as there are vendings.
- Where settings are placed is gathered into one module, the same one as Defender for Cloud.
  This module shows what is placed in a subscription.

## Consequences

- Alert rules must be placed inside the subscription they watch, so each subscription
  gets one more resource group.
- The `connectivity` and `vending` identities can read the shared keys of the operations log workspace (the operations for setting it as a destination
  include this). With the shared keys, logs can be written to the workspace. They cannot be read.
- In vended subscriptions, the user is Owner, so they can change or delete these settings.
- Settings placed with an overwrite (the setting that sends the activity log, and the Defender for Cloud plans and notification recipients) do not show as differences in the plan
  even if they are changed or deleted. They are not put back automatically. The daily live spec finds it and opens a failure issue.
  To place them again, open a pull request that raises the re-placement number (`placement`) in `modules/subscription-settings/main.tf` by one.
  Every subscription gets them placed again in the next run.
- Users are not prevented from deleting them. Stopping operations by an Owner needs a deny assignment or a deny policy per setting.
  Azure lets only mechanisms such as deployment stacks create deny assignments. For these settings, a deny policy
  is evaluated late (the 30 minutes above), and it cannot express plans that differ per vending. The daily live spec finds deletions.
- For the setting that sends the activity log, the live spec rechecks at intervals for up to 35 minutes
  (while old content is returned, what was placed can look absent and what was deleted can look present).
  Usually it finishes without waiting. If it still does not match after 35 minutes, the test fails.
- In a subscription that already has a diagnostic setting sending to the same workspace, creation fails
  (a subscription cannot have two settings with the same destination). Delete the earlier setting first.
