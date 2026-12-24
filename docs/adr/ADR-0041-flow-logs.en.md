---
id: ADR-0041
title: Collect VNet flow logs on every VNet, regardless of the profile. The destination is per-region storage in the operations log resource group
status: approved
updated: 2026-12-24
source_hash: "3417bc65db40"
---

# ADR-0041: Collect VNet flow logs on every VNet, regardless of the profile. The destination is per-region storage in the operations log resource group

## Context

We record the traffic that passes through VNets (FR-NET-13 in the [requirements document](../requirements/REQ-001-requirements.en.md)).
In `production`, it is analyzed with Traffic Analytics (toggle `traffic_analytics`).

- NSG flow logs will be retired on 2027-09-30. New ones cannot be created. We use VNet flow logs.
- The only destination is a storage account. It is placed in the same region and the same tenant as the VNet. The subscription may differ.
- Prices (Japan East, 2026-12). VNet flow logs are free up to 5 GB per month per subscription, and USD 0.50 per GB beyond that.
  Traffic Analytics is USD 2.30 per GB processed (every 60 minutes) or USD 3.50 (every 10 minutes). There is no free allowance.
- The storage guardrail (`Enforce-GR-Storage0`; enforced on `platform` and `landingzones`)
  limits firewall exceptions to "None" only (`Deny-Storage-NetworkAclsBypass`). It turns public access off (Modify), and
  denies shared keys, IP and VNet rules, cross-tenant replication, and so on.
- Network Watcher does not allow a storage account without the firewall exception "trusted Azure services" (`AzureServices`)
  to be set as the destination (`StorageCannotBeReached`). Checked in the live environment (2026-12-19).
- Access from trusted services takes priority over other network restrictions. Even with public access turned off,
  this exception works (the limitations of storage firewalls on Microsoft Learn). We checked in the live environment that a storage account with public access off and the exception on
  can be set as the destination of flow logs.
- Network Watcher writes to storage first with a key, and if that fails, with a token (the Network Watcher FAQ on Microsoft Learn).
  It can write to storage where shared keys are forbidden.
- Traffic Analytics creates a data collection rule and a data collection endpoint
  (names start with `NWTA-`; no tags) in the resource group of the workspace. They remain even after the flow logs are deleted. Specifying the workspace needs only the resource ID
  (Azure fills in the workspace GUID and the region). Both were checked in the live environment.
- Traffic Analytics cannot ingest into a workspace inside a Network Security Perimeter (the FAQ on Microsoft Learn).

## Decision

- Flow logs are collected on every VNet (hubs and vended spokes), regardless of the profile. The format is version 2.
  Even in `free`, if the volume fits within the free allowance, the only cost is the storage charge (NFR-CST-07).
- The destination is per-region storage `st<root_id>fl<region short name><6 characters>`. The `management` stack creates it in the operations log resource group
  (`rg-<root_id>-logs-<primary region>`, management subscription).
  The last 6 characters are derived from the ID of the management subscription (storage account names must be globally unique).
  - Public access is off, shared keys are forbidden, and the only firewall exception is "trusted Azure services".
    All other guardrails are met (container soft delete for 7 days, and so on).
    The one addition accepted is the scanner rule that Defender for Cloud adds by itself ([ADR-0016](ADR-0016-defender-for-cloud.en.md)).
  - Retention is 90 days. Data is deleted with a single storage lifecycle management rule. The retention setting of flow logs is not used
    (it adds a rule per flow log and hits the limit on rules per storage account (100)).
- The `policy` stack places an exemption covering only `Deny-Storage-NetworkAclsBypass` of `Enforce-GR-Storage0`
  (category "Mitigated") on the operations log resource group. No other guardrails are removed.
- Flow log resources are placed under the Network Watcher in the same subscription as the VNet (`NetworkWatcher_<region>` in
  `NetworkWatcherRG`, which Azure creates automatically). For hubs, `connectivity` creates them; for spokes, `landing-zones` does.
- The identities that create flow logs (`connectivity` and `vending`) are given a role `<root_id>-flow-log-destination` in the management subscription, with only the operations needed to set a storage account as the destination (reading the storage account, and
  getting SAS and keys).
  Shared keys are forbidden, so the keys give no access to data. The scope is not narrowed to the operations log resource group because
  the `bootstrap` stack, which grants the role, runs before that resource group exists.
- Traffic Analytics is a toggle (off in `free`, on in `production`). It sends to the operations log workspace
  every 60 minutes (every 10 minutes costs 1.5 times as much). Only when it is on, the operations to create, change, and delete data collection rules and
  data collection endpoints are added to the role above.
- The policy in the storage guardrail that enables classic Defender for Storage per storage account
  (`Dine-Storage-Threat-Protection`; deprecated in Azure) is turned off on `platform` and `landingzones`.
  The Defender for Cloud plans are decided by the platform in Terraform (FR-SEC-02).

## Rollout order

The exemption is needed before the storage. The `policy` stack runs after the `management` stack.

| Situation | Ordering problem |
|:--|:--|
| First deploy of a new environment | None. When the storage is created, the guardrail assignments do not exist yet |
| Adding a region | None. Storage is added to the same resource group, so the exemption already exists |
| Introducing this mechanism into an environment that is already running | Yes. Finish the deploy that adds the exemption before the deploy that adds the storage (split the change into two) |

## Results

- Even in `free`, traffic records remain for every VNet. Investigation is done by reading the records in storage, or in `production`
  with Traffic Analytics (the operations log workspace).
- Even when Traffic Analytics is turned off, the `NWTA-` data collection rule and endpoint remain (they cost nothing).
  When the platform is destroyed, they are deleted together with the operations log resource group.
- The operations log workspace is not enclosed in a Network Security Perimeter (it is not compatible with Traffic Analytics;
  [ADR-0043](ADR-0043-no-network-security-perimeter.en.md)).

## Alternatives considered

| Alternative | Why it was not chosen |
|:--|:--|
| Add trusted Azure services to the guardrail parameter (allowed exceptions) | Every storage account of the platform would allow the exception |
| Create the exemption in the same `management` stack as the storage | The management identity would need permission to create exemptions. It could then remove the guardrails that apply to itself |
| Place the storage in the hub resource group of the connectivity subscription | Hub resource groups are per region, so each time a region is added, the storage would be created before the exemption. Log storage is kept together in the management subscription |
| Attach a private endpoint to the storage | Network Watcher writes as a trusted service, so it is not needed. The endpoint costs money |
| Place flow logs with a policy (DeployIfNotExists) | What remediation creates is not in the state and remains after the platform is destroyed (the same reason as [ADR-0029](ADR-0029-subscription-settings-by-terraform.en.md)) |
| Make Traffic Analytics run every 10 minutes | It costs 1.5 times as much. Every 60 minutes is enough for platform investigations |
