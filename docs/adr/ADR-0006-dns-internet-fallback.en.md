---
id: ADR-0006
title: Enable fallback to the internet for Private DNS
status: approved
updated: 2026-12-29
source_hash: "db60919539f3"
---

# ADR-0006: Enable fallback to the internet for Private DNS

## Context

When a `privatelink.*` Private DNS zone is linked to a VNet, names that have no record in that zone can no longer be resolved.
For example, when you try to reach a storage account that another company or another tenant has put a Private Endpoint on, through its public endpoint,
name resolution fails.

When fallback is enabled on the VNet link and the zone has no record, the name is resolved again with public DNS.

## Decision

Enable fallback on every VNet that the zones are linked to. The zones are linked to the hub if there is a firewall,
and to the spoke if not ([DES-005](../design/DES-005-network.en.md) chapter 6). VNets for AI workloads are linked directly,
even if there is a firewall ([ADR-0045](ADR-0045-ai-workload-network.en.md)).

## Reasons

- Access to resources that we did not create a Private Endpoint for should not break just because a zone was linked.
- Whether traffic is allowed is decided by the firewall and policies, not by name resolution.

## Consequences

- If the DNS record of a Private Endpoint is not registered, the name resolves to a public IP.
  Traffic you think is private may go to the public endpoint.
  If public access is closed, the traffic fails, but this is hard to notice.
- For this reason, live specs check that the records are actually registered and that the names of the platform's PaaS resources resolve to private IPs.
