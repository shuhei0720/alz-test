---
id: ADR-0012
title: Place AI workloads in the existing management group hierarchy
status: approved
updated: 2026-12-29
source_hash: "1a570ca0066a"
---

# ADR-0012: Place AI workloads in the existing management group hierarchy

## Context

The Microsoft AI landing zone is not separate from the platform.
It is defined as a kind of vended subscription (application landing zone) that sits on top of the platform.
What the platform side has to do is meet the network, name resolution and policy prerequisites.

## Decision

- No management group dedicated to AI is created. Internal workloads go in `corp`, internet-facing ones in `online`.
- Guardrails for AI services (OpenAI, Cognitive Services, Machine Learning) are applied.
  The models allowed for use (publisher and model ID) are decided in the settings and denied with built-in policies.
  The location of AI resources is not restricted (where data is processed is decided by the deployment type).
- Vending has an "AI" kind.
  - The VNet is /21 or larger.
  - A subnet for agents and a subnet for MCP servers are provided.
  - The platform side provides the Private DNS zones of the AI services.
  - Name resolution stays on the Azure default, and the platform's Private DNS zones are linked directly. If there is a DNS Private Resolver,
    the forwarding ruleset is linked too (revised in [ADR-0045](ADR-0045-ai-workload-network.en.md); at first, only the ruleset was linked).
- The set of AI services (Foundry, the AI gateway of API Management and so on) is built by the platform inside a landing zone that chose it in a request ([ADR-0053](ADR-0053-ai-service.en.md)).

## Reasons

- AI workloads get the same policy and network controls as other workloads. Separating the hierarchy would duplicate the policy assignments.
- Foundry Agent Service does not use the DNS settings of the VNet. Pointing the DNS of the spoke to the firewall is not enough;
  the zones or the DNS Private Resolver ruleset have to be linked to the VNet.

## Consequences

- In configurations without DNS Private Resolver, on-premises names cannot be resolved from the VNets for AI. Names in the platform's Private DNS zones can be resolved.
- AI vending uses many addresses. The size of the IPAM pools is decided with that in mind.
