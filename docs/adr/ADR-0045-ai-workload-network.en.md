---
id: ADR-0045
title: VNets for AI workloads keep the Azure default DNS and link directly to the zones and the ruleset
status: approved
updated: 2026-12-27
source_hash: "b9eaa34e28d6"
---

# ADR-0045: VNets for AI workloads keep the Azure default DNS and link directly to the zones and the ruleset

## Context

Requirement FR-VND-06 asks for a type for AI workloads (a VNet of /21 or larger, subnets for agents and for MCP
servers, and a link to the DNS Private Resolver ruleset). The target is a configuration where the Microsoft Foundry
Agent Service is placed in the user's VNet (standard setup, private network).

Rules from Learn (Foundry Agent Service virtual networks, checked in 2026-12):

| Rule | Content |
|:--|:--|
| Agent subnet | /27 or larger (/24 recommended for production loads). Delegated to `Microsoft.App/environments`. Dedicated to one Foundry resource. Same region and same subscription as Foundry |
| DNS | If the VNet's DNS server is set to a custom address inside `10.0.0.0/8`, agents may not be able to resolve names |
| Private DNS zones | `privatelink.cognitiveservices.azure.com`, `privatelink.openai.azure.com`, `privatelink.services.ai.azure.com`, `privatelink.search.windows.net`, `privatelink.documents.azure.com` and `privatelink.blob.core.windows.net` must be resolvable |
| Firewall | Allow traffic from the agent subnet to `login.microsoftonline.com`, `<region>.login.microsoft.com`, `control-<region>.identity.azure.net` and the service tag `AzureActiveDirectory`. No TLS inspection |

In a configuration with a firewall (`production`), the `corp` VNets of this platform point their DNS servers to the
firewall's DNS proxy ([DES-006](../design/DES-006-vending.en.md), 7.1). The DNS proxy's address is in the hub's
range, that is, inside `10.0.0.0/8`, so it hits the DNS rule above.

## Decision

- `networks.<region>.ai: true` in the landing zone definition makes that VNet one for AI workloads. It can be placed
  only in `corp`, and its size is /21 or larger.
  After creation, it cannot be changed to or from an AI workload VNet (the checks and the portal's request stop it).
- The platform creates the following subnets before the user's subnets (`alzkit.naming.AI_NETWORK`).

  | Subnet | Size | Delegation |
  |:--|:--|:--|
  | `snet-agents` | /24 | `Microsoft.App/environments` (Agent Service) |
  | `snet-mcp` | /26 | `Microsoft.App/environments` (the Container Apps environment that hosts MCP servers) |
  | `snet-pe` | /26 | None (private endpoints of Foundry, AI Search, Cosmos DB, storage and so on) |
  | `snet-gateway` | /27 | `Microsoft.Web/serverFarms` (the way out from the API Management of the AI gateway to the private Foundry) |

- The DNS server of an AI workload VNet stays at the Azure default (168.63.129.16), even when there is a firewall.
  Names are resolved in the following two ways.
  - The VNet is linked directly to the platform's Private DNS zones (all of them), the same as `corp` in a
    configuration without a firewall.
  - When there is a DNS Private Resolver, the VNet is linked to the forwarding ruleset of that region,
    `dnsfrs-<root_id>-<short name>`.
    On-premises names (`dns_forwarding_rules`) can also be resolved without going through the hub.
- When there is a firewall, the platform adds the rules that allow the destinations from Learn (`ai-entra-id`,
  `ai-identity`) to that vending's rule collection.
  Users cannot write rules with the same names. The traffic itself goes through the firewall by the route table, as
  in other `corp` VNets.

## Reasons

- If DNS stays pointed at the firewall, agents may not be able to resolve names (a limitation stated in Microsoft's
  documentation).
  Fixing that by moving the hub or DNS proxy addresses outside `10.0.0.0/8` would change the design of every region.
- Both the direct links to the zones and the ruleset link work with the Azure default DNS. Only name resolution
  bypasses the DNS proxy;
  the traffic still exits through the firewall (route table), so the destination restrictions do not change.
- The platform creates the subnets with the size and delegation recommended by Microsoft. The DNS direction also
  changes, so the type is decided at creation
  (IPAM chooses the subnet ranges, [ADR-0046](ADR-0046-vnet-growth.en.md)).

## Consequences

- Name resolution in AI workload VNets does not appear in the firewall's DNS logs (names are resolved through the
  zone links and the ruleset link).
  The traffic appears in the firewall logs.
- If users change the DNS server themselves, the platform sets it back to the default on the next run (as with
  other `corp` VNets, the platform keeps writing it).
- `ai: true` alone gives only the network container. Users either create the Foundry resources, AI Search, Cosmos DB,
  storage and private endpoints themselves, or request the set of AI services and have the platform build it
  ([ADR-0053](ADR-0053-ai-service.en.md)).

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Point DNS to the firewall's DNS proxy, like other `corp` VNets | It hits the limitation in Microsoft's documentation. Even if it were confirmed to work, until the documentation is fixed it could break at any time |
| Build a separate hub for AI workloads | The hub parts (firewall, gateways, DNS Private Resolver) would come in two sets per region. The cost would double |
| Users create the subnets themselves | The delegation and size are easy to get wrong. Policies deny subnets without a route table and NSG, so there would also be more steps |
| Allow it in `online` too | `online` is not connected to the hub and has no zone links. Private Link names cannot be resolved, so it does not fit the assumptions of the standard setup |
