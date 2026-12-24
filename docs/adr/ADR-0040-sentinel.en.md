---
id: ADR-0040
title: Enable Microsoft Sentinel on a dedicated workspace in the security subscription, and send it only free logs and Entra ID logs
status: approved
updated: 2026-12-21
source_hash: "3f995c4096ac"
---

# ADR-0040: Enable Microsoft Sentinel on a dedicated workspace in the security subscription, and send it only free logs and Entra ID logs

## Context

In `production`, security is monitored with Microsoft Sentinel (FR-SEC-01 in the
[requirements](../requirements/REQ-001-requirements.en.md)).
It is not used in `free` (toggle `sentinel`).

- Sentinel is charged on **all** data ingested into the workspace where it is enabled. If it is enabled on the
  operations log workspace, Sentinel charges also apply to logs that are not used for security monitoring, such as
  virtual machine performance and diagnostic logs.
- Ingesting the activity log and Defender for Cloud alerts costs nothing, even in Sentinel.
- Organizations that start using Sentinel use it in the Defender portal (Sentinel in the Azure portal is moving to
  the Defender portal).
  In the Defender portal, Defender for Cloud alerts arrive through the Defender XDR integration, and no workspace
  data connector is needed.
- The operations log workspace is used by platform administrators and users for investigation (read with
  resource permissions). Security monitoring is done by the security staff with separate permissions.

## Decision

- Sentinel is enabled on a dedicated workspace in the security subscription, `law-<root_id>-sentinel-<region>`
  (resource group `rg-<root_id>-security-<region>`). The `management` stack creates it.
- Only the following logs are sent to it.

| Log | How it is sent | Sentinel ingestion cost |
|:--|:--|:--|
| Activity log (all subscriptions) | Diagnostic setting per subscription `to-law-<root_id>-sentinel-<region>` (`modules/subscription-settings`) | None |
| Records of operations on management groups | Diagnostic setting per management group (same name) | None |
| Entra ID audit logs and sign-in logs | Tenant-wide diagnostic setting (same name). Put in place by the `management` stack | Yes |
| Defender for Cloud alerts | Defender portal integration (not sent to the workspace) | None |

- The settings that send logs to the operations log workspace stay as they are. Disabling Sentinel does not affect
  investigation with the operations logs.
- Analytics retention is 90 days. On a workspace with Sentinel enabled, retention up to 90 days costs nothing.
  Long-term retention is done in the operations log workspace (365 days).
- Analytics rules start from the one Azure puts in place when Sentinel is enabled (Fusion). Other rules and Content
  hub solutions are chosen by the security staff in the Defender portal (they are not kept in Terraform).

## Results

- In `free`, nothing is created. In `production`, the Sentinel charge depends only on the volume of Entra ID logs.
- After enabling Sentinel, connect the workspace in the Defender portal ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
  The setting that sends Entra ID logs is put in place in the same deployment (at first seeding did this; on 2026-12-24 it was moved to the `management` stack,
  to remove the extra seeding run after the destination exists, and the gap when it is forgotten).
- Disabling Sentinel removes the workspace and the settings that send logs to it (subscriptions, management groups, and Entra ID).

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Enable Sentinel on the operations log workspace | Sentinel charges would also apply to operational logs (performance, diagnostic logs) |
| Add the Defender for Cloud data connector (per subscription, or per tenant) | In the Defender portal, alerts arrive from Defender XDR, so it is not needed. Adding it would bring in the same alerts twice |
| Keep analytics rules in Terraform | The templates are tied to the version of the Content hub solution, and updates could not be kept up with. The security staff choose them |
