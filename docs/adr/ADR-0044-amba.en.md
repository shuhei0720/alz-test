---
id: ADR-0044
title: AMBA alerts are created by the library's policies; Terraform owns the notification recipients and the cleanup
status: approved
updated: 2026-12-21
source_hash: "876747cdf739"
---

# ADR-0044: AMBA alerts are created by the library's policies; Terraform owns the notification recipients and the cleanup

## Context

We want to tell the people in charge of the platform and the users about problems in the platform (FR-MGT-03). Microsoft publishes a set of recommended alerts,
Azure Monitor Baseline Alerts (AMBA), as a library in the same form as the ALZ library (`platform/amba`).
It contains policies (DeployIfNotExists) that create alert rules for each resource type, initiatives that group them,
and archetypes for each management group (`amba_root`, `amba_platform`, `amba_connectivity`,
`amba_identity`, `amba_management`, `amba_landing_zones`).

Alert rules cost money (metric alerts are a monthly price per monitored time series, log search alerts a monthly price per
evaluation frequency). Service health notifications are placed by Terraform in every profile
(ADR-0029).

What we learned from reading the library (2026.10.0):

| Item | Content |
|:--|:--|
| Where the rules are placed | Rules that target a whole subscription (log search, activity log, and so on; 51 rules) are placed in one resource group set by a parameter of the assignment. Per-resource metric rules (87 rules) are placed in the resource group of the target resource |
| How the rules are marked | Every rule has the tag `_deployed_by_amba`. The description starts with "AMBA-ALZ: " (the exceptions are the rule for deleting Application Insights and the service health rules) |
| When the assignment is removed | Rules created by the policies are not deleted. Even if the target resource is deleted, its metric rules remain |

Used as it is, the AMBA library does not fit in two places.

| Library assignment | What it does | What does not fit |
|:--|:--|:--|
| `Deploy-AMBA-Notification` | Creates an action group and an alert processing rule in each subscription. The recipient is one email address from a parameter of the assignment | There is only one recipient for the whole platform. Alerts from vended subscriptions should reach the person responsible for them |
| `Deploy-AMBA-Res-SvcHlth` | Creates service health alerts | Overlaps with the service health notifications that Terraform places (ADR-0029) |

## Decision

1. Reference the AMBA library with a pinned version, the same as the ALZ library (`lib/alz_library_metadata.json`).
   Its archetypes are attached to the same management groups as the ALZ ones (`config/management-groups.yaml`).
   The definitions and initiatives are placed regardless of the profile (they cost nothing).
2. The assignments that create alerts exist only when the toggle `amba` is on (`gated_assignments` in
   `config/policy.yaml`). On in `production`, off in `free`.
3. `Deploy-AMBA-Notification` and `Deploy-AMBA-Res-SvcHlth` are not assigned (`removed_assignments`).
4. The place for rules that target a whole subscription (the resource group `rg-<root_id>-amba-<short name>`) is created, when
   `amba` is on, by the common settings for each subscription (`modules/subscription-settings`).
   Its name, location, and tags are the same as the defaults of the AMBA assignments (even if the policies try to create it again, nothing changes).
5. Notifications are delivered by placing an alert processing rule `apr-<root_id>-amba` in that resource group. Its scope is the subscription,
   its condition is "the alert's description contains a description string of the AMBA rules" (the same way of telling them apart as
   "pattern alerts only" in the AMBA notification assignment), and it sends to the same action group as the service health notifications
   (the people in charge of the platform for platform subscriptions, and the person responsible for vended subscriptions).
   It does not apply to alerts that users create themselves. The strings used to tell them apart are `amba_alert_descriptions` in `modules/config`.
   The plan checks of the policy stack check that the description of each library rule contains one of them.
6. The identity used by log search alerts (the user-assigned managed identity `id-<root_id>-amba-<short name>`) is
   created by the management stack in the operations log resource group, and passed to the assignments as a default (AMBA's bring-your-own identity).
   The policy stack assigns "Monitoring Reader" on the top-level management group.
7. When `amba` is off, the apply job of the management stack searches, with Resource Graph, all subscriptions under the top-level management group
   for rules with the tag `_deployed_by_amba`, and deletes them
   (`alzkit amba cleanup`). What will be deleted is shown by the plan job (`--dry-run`). If any are found, the apply job runs even when Terraform has
   no differences. The right to delete is Monitoring Contributor, which the management identity has on the top-level management group.
   They are not held in the Terraform state. Until the assignments are removed, the policies create them again with the same names (this happened in the first run
   that went back to `free`). If each one were held in the state, one recreated after deletion but before the next plan would have the same ID
   as in the state, so it would be treated as already deleted and left. Searching every time means recreated ones are also deleted in the next run
8. When turning `amba` off, the AMBA assignments are made not enforced before the management stack runs (the detach in ADR-0047),
   so that they do not create rules again before the policy stack removes the assignments
9. When the platform is destroyed, the pipeline deletes all rules with the same tag before it destroys the management stack
   (`alzkit amba cleanup --destroy`, run with the management identity).
10. The audit that finds resources not managed by Terraform in the platform subscriptions (`Audit-Tag-DeployedBy`) is
    made into our own definition, and excludes resources that have a tag showing who created them (`_deployed_by_amba`).
11. When a resource is created, its alerts are created by policy evaluation (at create and update) or after the scheduled remediation
    (`alzkit policy remediate`, which targets all DeployIfNotExists assignments).
12. The scheduled remediation leaves the remediation of the AMBA assignments to the next run in subscriptions that do not have
    the AMBA location yet. The AMBA policies create the location with the same name if it does not exist. The policy stack runs before
    the vending stack, so if remediation created it first in the run that enables `amba`, the vending stack would fail with "already exists"
    when it creates the location (the run records of `production` confirmed that this order can happen, 2026-12-21). Remediation runs
    in a run after the location exists.

## Results

- In `production`, Microsoft's recommended alerts are attached to the resources of the platform subscriptions and the vended subscriptions,
  and reach the same recipients as the service health notifications. The recipients (the people in charge of the platform, the person responsible for each landing zone) are managed only in the same places as before
- When `amba` is turned off, the assignments are removed, and the rules created by the policies are deleted, either with their resource group or by the management stack.
  No cost is left behind
- Updates of the AMBA library are reported by the weekly update check (`alzkit versions check`), the same as the ALZ library.
  The plan fails when an assignment name is not in the library (`config/policy.yaml`) and when rules that the notifications cannot tell apart are added
- Live specs check the resource group and the notification settings, that the resource group and the rules do not remain when `amba` is off,
  and that no AMBA rules remain after the platform is destroyed

## Consequences

- Right after it is turned off, the assignments still exist (the policy stack runs between the management stack and the vending stacks).
  If a target resource is created or updated during that time (a few minutes), the policies may create rules.
  Rules left over are deleted by the management stack in the next run (including the daily drift detection)
- The management stack deletes at most 1000 rules at a time. The rest are deleted in the next run
- The thresholds and severities of the library's alerts are used as the library defaults (to change them, override the assignment).
  However, the alert for reaching the workspace's daily ingestion cap (`LAWDailyCapLimitPolicyEffect` in
  `Deploy-AMBA-Management`) is not created. This platform sets no cap ([DES-004](../design/DES-004-management.en.md) chapter 4)
  To stop alerts for one resource, put the tag `MonitorDisable` (value `true`) on that resource (the AMBA default)
- If users create rules with the tag `_deployed_by_amba` on their own resources, they are deleted when `amba` is off

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Use `Deploy-AMBA-Notification` as it is | The recipient would be one email address for the whole platform, and alerts would not reach the person responsible for each landing zone |
| Limit notifications to the rules in that resource group | Per-resource metric rules (87 rules) are created outside it, so they would not be delivered |
| Attach notifications to all alerts of the subscription (the AMBA default) | Alerts that users create themselves would also reach the person responsible |
| Create the alert rules with Terraform | Users create the target resources freely. Terraform would have to run every time one is created, overlapping with the policy mechanism (evaluation on create and remediation) |
| Let the policies create the resource group for the rules | Another mechanism would be needed to delete it when turned off. If Terraform owns it, the whole resource group is deleted |
| Do the cleanup when turned off in the vending stacks | For newly created subscriptions, the ID is not known at plan time, so the range to search cannot be decided |
| Exempt only the rules' resource group in platform subscriptions from the detection of unmanaged resources | Rules created outside it (for the hub firewall, the workspaces, and so on) would be detected |
| Turn AMBA on in `free` too | Most alert rules are pay-as-you-go. `free` does not spend money |
