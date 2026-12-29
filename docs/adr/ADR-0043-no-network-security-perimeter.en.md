---
id: ADR-0043
title: Do not put the platform's PaaS inside a Network Security Perimeter
status: approved
updated: 2026-12-29
source_hash: "166ea54b55a8"
---

# ADR-0043: Do not put the platform's PaaS inside a Network Security Perimeter

## Context

A toggle `network_security_perimeter`, which puts the platform's PaaS (workspaces, storage) inside a Network Security Perimeter (NSP), had been
placed as a part not yet built (planned to be on in `production`).
Before building it, we checked on Learn, for each PaaS of the platform, whether it works with NSP (2026-12).

| Platform PaaS | How it is used | Relation to NSP |
|:--|:--|:--|
| Operations log workspace | Receives Entra ID audit logs and sign-in logs (the tenant's diagnostic settings) | The destination of the tenant's diagnostic settings must be outside the NSP (a limitation of NSP for Azure Monitor) |
| Operations log workspace | Receives the diagnostic settings of all resources and the activity logs of the subscriptions | Only resources that support NSP and are in the same NSP can send to a destination inside an NSP. Most resources do not support it |
| Operations log workspace | Receives the results of Traffic Analytics (`production`) | They cannot be ingested into a workspace inside an NSP (Network Watcher FAQ) |
| Security workspace | Microsoft Sentinel | A workspace with Sentinel enabled does not support NSP (analytics rules stop) |
| Flow log storage | Network Watcher writes to it through the trusted services exception | In enforced mode, the trusted services exception does not work |
| Export destination storage | The operations log workspace exports tables to it | Export works only if the workspace and the storage are in the same NSP. As above, the workspace cannot be put in one |

For every PaaS, enforced mode (which denies access not in the rules) stops the platform's logging.
Transition mode (where access not in the rules is decided by the resource's firewall settings) does not stop it,
but adds nothing to the current protection (it only collects access logs).

## Decision

- Do not put the platform's PaaS inside an NSP. Remove the toggle `network_security_perimeter` (and also remove the requirement FR-SEC-04).
- Protect the platform's PaaS as it is now.
  - Storage has public access disabled, with trusted services as the only exception (the reason is kept with a resource-level exemption;
    [ADR-0041](ADR-0041-flow-logs.en.md), [ADR-0042](ADR-0042-log-archive.en.md)). Shared keys are forbidden.
  - Workspaces keep ingestion and query public, and are protected with Entra ID authentication and RBAC (to receive diagnostic settings from anywhere).
- The mechanism that makes parts not yet built unselectable (`x-planned` in the toggle definitions) is removed, because no item uses it any more
  ([ADR-0035](ADR-0035-toggles-can-be-changed-one-by-one.en.md)). Future parts add their toggle when they are built.
- Using NSP for PaaS in vended subscriptions is not stopped (users can create it in their own subscription).
  The AI services and the Databricks service created by the platform each enclose only their own storage ([ADR-0053](ADR-0053-ai-service.en.md),
  [ADR-0055](ADR-0055-databricks-service.en.md); they are not involved in logging).

## Reasons

- If a part with nothing to put inside it is kept, an item that does nothing even when `production` is chosen stays in the portal and the documents.
- Entra ID logs, Sentinel, Traffic Analytics, and immutable export are all in the requirements. There is no reason to remove them for NSP.
- Placing it in transition mode only would add diagnostic settings for the access logs and the cost of ingesting them, while denying nothing.

## Consequences

- Public ingestion and query of the workspaces remain (protected only with Entra ID authentication and RBAC).
- If Microsoft removes the limitations (the destination of the tenant's diagnostic settings, Sentinel, Traffic Analytics), this decision will be reviewed.

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Put the operations log workspace and the two storage accounts inside an NSP in enforced mode | Entra ID logs, diagnostic settings, Traffic Analytics, and flow logs stop |
| Put them inside an NSP in transition mode and only collect access logs | It denies nothing. Only the cost and the effort of looking increase |
| Split the audit logs into a separate workspace for the NSP | Entra ID logs (the tenant's diagnostic settings) cannot be sent inside an NSP. There would be more workspaces, and investigations would be split |
| Put the always-on part (the state storage, the portal's storage and Key Vault) inside an NSP with subscription-level inbound rules | GitHub Actions gets managed identity tokens with federated credentials. Whether those tokens match the rules cannot be checked, and if they do not, every pipeline stops. For now, keys are disabled, and these are protected with Entra ID authentication and RBAC per stack |
