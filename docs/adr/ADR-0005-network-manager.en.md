---
id: ADR-0005
title: Manage the network with Azure Virtual Network Manager
status: approved
updated: 2026-12-19
source_hash: "a1ebbf64ebd3"
---

# ADR-0005: Manage the network with Azure Virtual Network Manager

## Context

If the hub and spokes are built from individual resources, the following work is needed every time a spoke is added.

- Find a free address range and write it in the configuration.
- Create peerings in both directions.
- Create a route table and associate it with the subnets.
- Put the organization-wide deny rules into the NSGs. If a user changes the NSG, they are removed.

## Decision

Azure Virtual Network Manager (AVNM) manages the following four.

| Feature | Use |
|:--|:--|
| IPAM | Allocates VNet addresses from pools. The pools are a hierarchy of root, region and purpose |
| Connectivity configuration | Connects the hub and the spokes |
| Routing configuration | Points the default route of the spokes to the firewall |
| Security admin rules | Has the organization-wide denies evaluated before the NSGs |

Vending puts spokes into network groups (static membership). VNets that took addresses from somewhere other than an IPAM pool are denied by policy.

The routing configuration is used only when a firewall is deployed. In `free`, only the connectivity configuration and the security admin rules are enabled.

## Reasons

- Address overlaps are prevented by the mechanism. The landing zone definition only needs to state the size.
- Adding a spoke does not require changing the hub side.
- Security admin rules are not removed even if a user changes the NSG.
- Deciding membership automatically with policy (dynamic membership) is not used. Only vending creates spokes,
  and which group they go into is known at the time they are created. This removes the need for policy definitions, assignments and the wait for evaluation.

## Consequences

- It costs money: about USD 15 per month for each VNet the configurations are applied to, plus a charge based on the number of addresses in use managed by IPAM
  (list prices, December 2026. [DES-005](../design/DES-005-network.en.md) chapter 11).
- AVNM is not enough for the routes of the GatewaySubnet. They need the exact prefix of each spoke,
  so they are created separately by reading the IPAM allocation results.
- Applying a configuration (deployment) is a separate operation from defining it. The apply goes as far as deploying it, and it is removed before deletion.
- To use a management group as the scope, the resource provider must be registered on that management group. Seeding does this.
- The routing configuration uses the route table attached to the subnet (`UseExisting`). Vending attaches the route table
  (subnets without a route table are denied by the guardrails, in `free` as well). AVNM adds its own routes to it.
  If a user writes a route for the same destination (`0.0.0.0/0`), AVNM does not put its route into that route table. The guide tells users not to write one,
  and a live spec confirms that the default route of the spokes points to the firewall.
- `Routing` is included in the scope access in both profiles (it costs nothing, and the AVNM itself does not have to be changed at every switch).
