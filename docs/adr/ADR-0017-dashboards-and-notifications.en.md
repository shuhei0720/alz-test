---
id: ADR-0017
title: The portal builds the cost and compliance dashboards and the scheduled notifications by reading Azure
status: approved
updated: 2026-12-19
source_hash: "5f5f79fc2d0e"
---

# ADR-0017: The portal builds the cost and compliance dashboards and the scheduled notifications by reading Azure

## Context

Users would see costs, Azure Advisor recommendations, Defender for Cloud recommendations, and policy non-compliance
each on a different screen. It is hard to tell which ones matter and what to do.
Users who do not come to look are not told about high-risk states.

## Decision

- The portal's managed identity reads Azure Resource Graph (recommendations, scores, policy states, Advisor) and
  Cost Management (costs). Its right is Reader on the top-level management group (already used for the architecture diagram and for permission checks).
  On the subscription of the always-on part, which is outside the hierarchy, only Cost Management Reader is added (to count it in the platform's costs).
  It has no role that can change anything.
- A user is shown only the subscriptions on which that user has a role.
  The portal decides this from Azure role assignments (the same method as [ADR-0011](ADR-0011-agent-read-scope.en.md)).
- Results are reused. Costs are read in the background when a screen needs them, kept in a table, and used for 6 hours.
  Recommendations and non-compliance are kept in memory for 10 minutes (not stored).
- Each item shows the steps to fix it.
  - Defender for Cloud and Advisor: the description and remediation steps that the item has
  - Policy: the description of the definition, the non-compliance message of the assignment, and a link to the document on what to do that the platform provides
- On a schedule (weekly or daily, by setting; weekly by default), high-risk items are grouped by subscription and
  shown in the portal's "Notices".
  - Targets: unresolved Defender for Cloud recommendations with severity "High", and non-compliance with policies marked "important" in the settings
  - Items that are new since the last run are marked and shown first
  - Each run records the secure score (used to show its trend)
- When turned on in the settings, the same content is also sent by email (off by default). The recipient is the owner in the landing zone definition for
  vended subscriptions, and the security contact for platform subscriptions. One email is sent per recipient, and nothing is sent when there are no items.
- Email is sent with Azure Communication Services. It uses an Azure managed domain and authenticates with the portal's managed identity
  (key authentication is turned off). The portal's identity is given a custom role that has only read and write on the Communication Services resource used for sending
  (Azure decides the right to send by write on that resource. Before building it, we checked in the live environment that Reader is refused and that these two are enough to send).
- Aggregation and notification run as a scheduled job (a Container Apps job) in the same environment as the portal. Platform administrators can
  run it right away from the screen, and can also send a test email.

## Reasons

- Costs, recommendations, and non-compliance can be shown in one place, together with what to do about them.
- No dedicated analytics platform or always-running part is needed. Only APIs that Azure provides for free are read.
- Because stored results are used, the query limits of Cost Management are rarely hit, and the screens are fast.
  Costs are kept in a table because the portal stops while it is not used, and what is in memory is lost.
- No dedicated custom role is made for reading. The portal already has Reader for the architecture diagram and permission checks,
  and narrowing it would not change what it can read.
- Email can be sent without a Microsoft 365 license, is billed only for what is used, and costs nothing just to keep
  ([ADR-0018](ADR-0018-cost-efficiency.en.md)). Sending from Microsoft 365 (Exchange Online) needs
  a license and settings for each mailbox.
- Notices are the main channel and email is an extra. Even if an email does not arrive (spam filtering, sending limits), opening the portal shows it.

## Consequences

- Scheduled notifications are not immediate. Immediate notification of high-severity alerts is handled by the email notifications of Defender for Cloud.
- An Azure managed domain can send only 5 emails per minute and 10 per hour (this cannot be raised).
  With many recipients, one run takes a long time to finish sending, and what cannot be sent within 3 hours is not sent in that run (this is kept in the run's record).
  Organizations with more than a few dozen recipients should switch to a custom domain (this platform has not built that yet).
- Costs can be up to 6 hours late. The cost data on the Azure side also takes time to show up.
- After nobody has looked for a while, costs show "Aggregating" for about a minute before they appear
  (Azure throttles queries, so subscriptions are read one at a time). Once the scheduled job exists, it will read them in advance.
- Reader is wider than what the cost and compliance views need (it can read resource settings and also search logs). The portal uses neither.
  It can only read, not change. When the role without log search ([ADR-0011](ADR-0011-agent-read-scope.en.md)) is made,
  the portal's identity will also be switched to that role.
- Azure's descriptions and steps (Defender for Cloud recommendations, policies) are read and shown in the language of
  the screen. Text that Azure does not have in that language (such as Japanese for Advisor recommendations) is shown in
  English as it is ([DES-007](../design/DES-007-portal.en.md) 9.2,
  [ADR-0048](ADR-0048-bilingual-documents-and-portal.en.md)).
- The secure score trend can only be shown from the day the scheduled notifications started (Azure does not return past scores).
- Email from an Azure managed domain cannot change its sender (`DoNotReply@<…>.azurecomm.net`), and may be judged as spam.
- Microsoft has announced that Communication Services will end on September 30, 2028 (announced in September 2026). Before then,
  the sender will be switched to Microsoft 365 (Exchange Online) or something else. Sending is in one place, `src/alzportal/mail.py`, and
  notices do not depend on the sender.
