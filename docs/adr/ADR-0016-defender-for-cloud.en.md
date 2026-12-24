---
id: ADR-0016
title: Terraform sets the Defender for Cloud plans and notification contacts, and exemptions are managed with requests and pull requests
status: approved
updated: 2026-12-24
source_hash: "7b039afa904a"
---

# ADR-0016: Terraform sets the Defender for Cloud plans and notification contacts, and exemptions are managed with requests and pull requests

## Context

We want users to be able to check the security state of their own subscriptions and improve it themselves.

Microsoft Defender for Cloud has free foundational capabilities (assessment of the configuration) and paid plans (threat detection and so on).
Paid plans cost money per subscription, or according to the number of protected resources.

The ALZ library sets the plans and notification contacts by policy remediation (`Deploy-MDFC-Config-H224`).
This approach had the following problems.

- What gets enabled does not show in the plan. When a library update adds a plan and its default is "enabled",
  it is enabled without anyone noticing (in fact, the plan for AI was enabled this way).
- Settings created by remediation are not in the Terraform state. They remain even after the platform is destroyed.
- The content cannot be varied per subscription.

## Decision

### Free foundational capabilities

- Used in all subscriptions. They give the assessment by the Microsoft Cloud Security Benchmark, recommendations
  and the secure score. The assessment is done by a policy assignment (`Deploy-MCSB2-Monitoring`).
- Defender for Cloud sometimes places an assignment of the same benchmark (`SecurityCenterBuiltIn`) on a subscription
  by itself. It duplicates the assessment of the management group assignment, so it is deleted (nothing is done when it does not exist).
  If there is an assignment on the management group, it is not created again (confirmed in the live environment). In vended subscriptions,
  the vending stack deletes it. In the platform subscriptions, seeding deletes it the first time, and when the platform is destroyed and
  deployed again, the `policy` stack deletes it after assigning MCSB at the top level (during destroy there is no assignment at the top level,
  so it may be created when `management` and `connectivity`, which run first, enable the plans).
  It is deleted by the identity that handles policies (governance; Resource Policy Contributor at the top-level management group).

### Paid plans and notification contacts

- Terraform sets them (`modules/subscription-settings`). Policies are not allowed to set them.
  The ALZ assignments that enable Defender for Cloud automatically are not assigned
  (`removed_assignments` in `config/policy.yaml`).
- They are set by the stack responsible for the subscription: `management` for the management and security subscriptions,
  `connectivity` for the connectivity subscription, and `landing-zones` for vended subscriptions.
- The identity that places the plans is made Owner of the subscription. The vending identity is already Owner. management is made Owner of
  the management and security subscriptions, and connectivity of the connectivity subscription (without conditions). See "Why the identity
  that places the plans is Owner" below.
- The plans enabled by default are listed in the toggle `defender_plans`.
  The same default is used for both the platform subscriptions and vended subscriptions.

  | Profile | Plans enabled by default |
  |:--|:--|
  | `free` | Only what is needed: management operations (Resource Manager) and Key Vault |
  | `production` | All |

- To change them per vending, write `defender_plans` in the landing zone definition (remove, add, or move to a higher tier).
  Like other changes, this goes through the path of request, pull request, approval and apply.
- Plans not written in the settings are not touched.
- When the platform is destroyed, a vending is canceled, or a plan is removed from the settings, that plan is put back to the free tier.
  When the platform is destroyed or a vending is canceled, the notification contact settings are also deleted.
- The notification contact is the security contact of the platform (`contacts.security` in `config/settings.yaml`).
  In vended subscriptions, they also reach the person responsible for the subscription. Alerts of severity "High" are sent by email.
  They also reach the owners of the subscription.
- In the storage plan, malware scanning on upload is disabled. It costs extra according to the amount scanned,
  and Azure creates resources in the resource group of the storage account.
- In the containers plan, all features in the plan are written. The values are the same as the Azure defaults when the plan is enabled,
  and the sensor is not used (because Defender assigns its own policy to install it into AKS).
- A plan is placed exactly as written (PUT). Reading the current value and merging before sending would send back even the
  extra settings that Azure attaches to disabled sensors in its response, and Azure rejects that (this happened in the live environment).

### Score, recommendations and exemptions

- The portal reads the score and recommendations from Azure Resource Graph and shows them.
  For each item, it shows the severity, the affected resources, the remediation steps, and the contribution to the score.
- Users can have the agent read the recommendations and score of their own subscription, and get advice on priorities and steps.
- An exemption from a recommendation is created as a policy exemption on the benchmark assignment.
  It is requested in the portal and goes through the path of pull request, approval and apply. The category (mitigated, risk accepted) and a reason are required. An expiry date is optional.
- What overlaps with ALZ assignments, and what is meaningless on this platform, is exempted by the platform as a whole
  (section 3.9 of [DES-003](../design/DES-003-governance.en.md)).
- Platform administrators can see the recommendations of all subscriptions together in the portal.
  What is accepted for the whole platform is requested from there as an exemption for the whole platform (`config/settings.yaml`).
- High-risk items that are not handled are notified to the people in charge regularly ([ADR-0017](ADR-0017-dashboards-and-notifications.en.md)).

## Reasons

- The plans to enable are in the settings, and show in the plan. Manual changes are found by the daily live specs.
- When the platform is destroyed, the plans go back to the free tier. No costs remain.
- Differences per subscription can be expressed in the landing zone definition. Users can change them with a request.
- The `free` default has two plans because their costs are small and their effect covers everything.

  | Plan | Cost estimate | Reason for making it a default |
  |:--|:--|:--|
  | Management operations | About USD 5 per month per subscription | Detects suspicious management operations (changes of permissions, mass deletion and so on). A flat rate regardless of the number of resources |
  | Key Vault | About USD 0.25 per month per vault | Detects suspicious access to secrets and keys |

  Other plans cost more as the number of protected resources grows (about USD 10 per month per storage account,
  about USD 5–15 per month per virtual machine, and so on). On `free` they are not defaults; they are enabled only in the subscriptions that need them.
- Why the identity that places the plans is Owner. When "sensitive data discovery" of the CSPM and Storage plans is enabled, Defender assigns
  roles to its scanning identity with the permissions of the identity that placed the plan. If the roles cannot be assigned, Azure accepts the
  setting, but the feature stays disabled.
  - In the verification of `production` (2026-12-20), it was enabled in the subscriptions where an Owner identity (vending, or a person) placed the
    plans, with 6 to 8 role assignments made. Where a Contributor identity (management, connectivity) placed them, no role assignment was made and it
    stayed disabled. It was enabled when a person placed the same contents again.
  - Adding only a conditioned permission to assign roles is not enough. connectivity had one, but the assignment was refused because it did not match
    the condition (assignee is vending only). The Defender identity is created when the feature is enabled, and Azure decides and changes the roles to
    assign, so they cannot be written in a condition beforehand.
  - There is also the option of not using "sensitive data discovery". The identities could stay Contributor, but it is not taken because `production`
    is the configuration that enables all protection.
- Resources whose plan is disabled appear in the recommendations of the free foundational capabilities. Users either request the plan,
  or request an exemption with a reason. This can be told apart from silently leaving it alone.
- Putting exemptions on the same path as policy exemptions keeps the reason and the expiry date in the repository, and CI can detect expiry.

## Consequences

- management and connectivity can assign roles inside the platform subscriptions they are responsible for. Only the apply jobs that run the
  contents of `main` can use these identities ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)). The scope is limited to these three
  subscriptions, which the plan checks and the live specs confirm (chapter 4 of [DES-002](../design/DES-002-control-plane.en.md)).
- The role assignments to scanning identities made by features such as "sensitive data discovery" may be left behind by Azure even after the plans
  are put back to the free tier. They are not in the platform's Terraform state.
- To examine storage accounts whose network is closed, "sensitive data discovery" adds a resource instance rule to the storage firewall that lets
  its own scanner through (`Microsoft.Security/datascanners/storageDataScanner`, one per subscription). Microsoft's documentation states this.
  In the platform, the two kinds of log storage (the flow log destination and the log export destination) are such accounts.
  - When it is added is not fixed. When the scanner was created for the first time (the feature was enabled in the subscription for the first time),
    it was added within seconds. When the scanner already existed, it was not added even after several hours (rehearsals, 2026-12-23 and 12-24).
  - The rule only lets the traffic through. Reading still needs the reader roles that Defender assigns to the scanner.
  - Terraform does not declare resource instance rules. If it declared them as empty, every apply would remove the rule that Defender added
    (the plan showed the removal). Without the rule, Defender cannot examine the storage account.
  - The live specs pass whether the rule is there or not. The only target they accept is the scanner of the same subscription in the same tenant;
    any other target fails the spec (`tests/spec/storage_checks.py`).
  - The guardrail (`Enforce-GR-Storage0`) denies targets in another tenant and targets that are not limited to one subscription.
    This rule is neither, so no exemption is needed.
- With the `free` default, threat detection for servers, storage and so on, attack path analysis, and agentless scanning are not available.
- Nothing is set on the subscription of the always-on part. It is outside the management of the platform, and it should cost nothing when there is no platform.
  How the always-on part is handled is decided in the design of the portal.
- Plans and notification contacts are set with a "put" operation (they can simply replace the settings on subscriptions that already have them).
  Manual changes do not show as a difference in the plan, and are not reverted automatically. The live specs check that the settings are as written.
  To place them again, increase the placement number (`placement`) in `modules/subscription-settings/main.tf` by one
  ([ADR-0029](ADR-0029-subscription-settings-by-terraform.en.md)).
- No setting is placed to export alerts to the log destination. Alerts are seen in the Defender for Cloud pages and in email.
  In configurations that use Sentinel, alerts reach Sentinel through the Microsoft Defender portal integration ([ADR-0040](ADR-0040-sentinel.en.md)).
- The plan for SQL Server on virtual machines (`sql_on_vm`) creates nothing in subscriptions without virtual machines
  (confirmed on the platform and vended subscriptions by enabling it for 4 hours on `production`, 2026-12-20).
  The platform does not place virtual machines. What is created when a virtual machine with SQL Server is placed (an agent and its settings)
  is created inside the user's subscription, and is treated as the user's.
- Microsoft recommends creating exemptions from the Defender for Cloud pages.
  Exemptions created through the API are also reflected in the recommendations. The assessment of the target resource becomes "Not applicable" (with the exemption as the reason),
  and it is excluded from the score calculation (confirmed in the live environment: 79 assessments as of 2026-12-20).
- Exemptions are not reflected immediately. They take the time from request to apply, plus the time for Defender for Cloud to reassess.
