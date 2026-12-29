---
id: LRN-004
title: Network
status: approved
updated: 2026-12-29
summary: AVNM and IPAM, hub and spoke, DNS, production parts, VNet growth, and detaching before removing parts
minutes: 40
source_hash: "cf8752ca6da0"
---

# Network

This chapter covers the network of the platform: how addresses are handed out, how hubs and spokes are connected, name resolution, and the parts that exist only in `production`.
The network is the base of much of the work, such as vending, policy, and firewall opening requests.
You learn which setting lives in which stack, and what moves when you change it, together with where it is in the code.

## What you will learn in this chapter

- Explain how AVNM (Azure Virtual Network Manager) and IPAM manage addresses and connections
- Explain how name resolution in a spoke changes with and without the firewall, and for a VNet for AI workloads
- Know where the code for the firewall, routing, gateways, Bastion, and DDoS protection is, and which toggles control them
- Explain how VNets grow, and why detaching is needed before parts are removed
- Know which file to change when you change common rules, reservations, DNS forwarding rules, and similar settings

Prerequisites: LRN-001 (Overview and philosophy), [LRN-002 (Management groups and policy)](LRN-002-management-groups-and-policy.en.md). The main design is in [DES-005](../design/DES-005-network.en.md).

## 1. The overall map

First, let's agree on the terms.

| Term | Meaning |
|:--|:--|
| Hub | A VNet in the connectivity subscription, one for each region. Platform parts (such as the firewall) are placed in it |
| Spoke | A VNet that vending creates in a user's subscription. One for each region |
| AVNM | An Azure service that manages many VNets together. Here it holds addresses, connections, routes, and deny rules |
| IPAM | The address management feature of AVNM. It assigns addresses from pools so that they do not overlap |
| Pool | A block of addresses. Two levels: region → purpose |

```mermaid
flowchart TB
  subgraph CONN[Connectivity subscription]
    AVNM[Network management<br>AVNM]
    POOL[Address pools]
    HUB[Hub VNet<br>per region]
    DNS[Private DNS zones<br>70]
    FW[Firewall and others<br>production parts]
  end
  subgraph LZ[Vended subscriptions]
    CORP[corp spokes]
    ONL[online spokes]
  end
  POOL -. addresses .-> HUB
  POOL -. addresses .-> CORP
  POOL -. addresses .-> ONL
  AVNM -- peering --> CORP
  CORP <--> HUB
  HUB --- FW
  AVNM -- deny rules --> ONL
  CORP -. name resolution .-> DNS
```

The stacks that create them are as follows. The order is `connectivity` → `policy` → `landing-zones` ([config/stacks.yaml](../../config/stacks.yaml)).

| Stack | What it creates | Main files |
|:--|:--|:--|
| `connectivity` | AVNM, pools, reservations, groups, connectivity configurations, deny rules, hub VNets, Private DNS zones, `production` parts | `main.tf`, `network-manager.tf`, `dns.tf`, and `hub.tf` in [stacks/connectivity/](../../stacks/connectivity/main.tf) |
| `policy` | Denying addresses outside IPAM, registering records in the zones, linking users' zones to the hubs, exemptions for the hub subnets | `modules/policy/hub-links.tf`, `modules/policy/hub-exemptions.tf`, and others |
| `landing-zones` | Spoke VNets, subnets, route tables, group membership, DNS links, firewall rules | [stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf), `firewall.tf`, `dns.tf` |

Names and IDs are built from the naming rules by [modules/config](../../modules/config/main.tf). The vending and policy stacks build IDs with the same rules,
so they do not read the state of the connectivity stack.

## 2. Network management (AVNM)

AVNM manages the following four things. This was decided in [ADR-0005](../adr/ADR-0005-network-manager.en.md).

| Feature | Use |
|:--|:--|
| IPAM | Assigns VNet addresses from pools |
| Connectivity configuration | Connects hubs and spokes |
| Routing configuration | Points the default route of spokes at the firewall (only when there is a firewall) |
| Security admin rules | Has organization-wide denies evaluated before NSGs |

If you build this from individual resources, every new spoke requires finding free addresses, creating peerings in both directions, and adding the common denies to its NSG.
With AVNM, adding a spoke does not change the hub side, and the common denies stay even when a user changes the NSG.

The scope that AVNM manages is the top management group of the production hierarchy.

```hcl
  body = {
    properties = {
      description                 = "Hub-and-spoke connections, spoke routes, organization-wide deny rules, address pools"
      networkManagerScopes        = { managementGroups = [local.root_group_id] }
      networkManagerScopeAccesses = ["Connectivity", "Routing", "SecurityAdmin"]
    }
  }
```

(Lines 32 to 38 of [stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf). The `description` value is in Japanese in the file.)

- `Routing` is included in both profiles. It costs nothing, and it saves changing the AVNM itself every time a toggle changes.
- To use a management group as the scope, `Microsoft.Network` must be registered on that management group. Seeding registers it.

### Committing configurations

An AVNM configuration has no effect just by being created. It takes effect only after it is committed (`commit`) to the regions.

- A commit passes "the list of configurations that take effect in this region", and the list you pass becomes the target state as is.
- `azapi_resource_action.commit` commits the connectivity and security admin configurations to all regions. When a configuration or rule changes, it is replaced and the commit runs again (`replace_triggered_by`).
- The routing configuration is committed separately by `routing_commit` (only when there is a firewall).
- On destroy, `uncommit` commits an empty list to remove the configurations. Without it, the configurations cannot be deleted.

## 3. Address management (IPAM)

### 3.1 How the pools are divided

The only ledger of addresses is the IPAM of AVNM. Assigned addresses are not written in settings files or spreadsheets.
The settings contain only the range of each region (`regions.<name>.address_space` in `config/settings.yaml`) and the reservations.

| Pool | Name | How the range is set | Example in this environment (Japan East) |
|:--|:--|:--|:--|
| Region | `ipam-<root_id>-<short name>` | `address_space` | `10.10.0.0/16` |
| Platform | `ipam-<root_id>-<short name>-platform` | The first sixteenth | `10.10.0.0/20` |
| Vending | `ipam-<root_id>-<short name>-landingzones` | The second half | `10.10.128.0/17` |

The formulas are in `ipam_pools` in [modules/config/main.tf](../../modules/config/main.tf) (`cidrsubnet(region.address_space, 4, 0)` and `cidrsubnet(region.address_space, 1, 1)`).
The rest (from `10.10.16.0/20` to `10.10.127.255` in the example) is kept free for adding purposes later.

The side that creates a VNet writes only the pool and the size. The hub takes 1,024 addresses (/22) from the platform pool.

```hcl
  body = {
    properties = {
      addressSpace = {
        ipamPoolPrefixAllocations = [{
          numberOfIpAddresses = "1024"
          pool                = { id = azapi_resource.purpose_pool["${each.key}/platform"].id }
        }]
      }
    }
  }
```

(Lines 80 to 89 of [stacks/connectivity/main.tf](../../stacks/connectivity/main.tf))

The range of a region is not changed after deployment. A pool cannot shrink while it still has allocations, and the portal requests do not allow the change either.

### 3.2 Reservations

When a range used outside Azure (offices or on-premises) falls inside the range of a region, reserve it so that it is not assigned to a VNet.
Reservations are written in `reservations` of `config/settings.yaml` (name, range, purpose), and the `connectivity` stack creates them as static IPAM allocations (`staticCidrs`).
The pool they go into is decided by the range (the narrowest pool that contains it; `reservation_pool_ids` in `modules/config`).
This environment has a sample reservation `onprem-sample` (`10.10.252.0/22`), which goes into the vending pool.

Both adding and removing a reservation are done with the portal request "Address reservation and release". Anyone can submit it.

### 3.3 Denying addresses outside the pools

In `corp` and `online`, the policy `Deny-VNet-Without-Ipam` denies VNets that take addresses from outside the pools.
This covers VNets with handwritten addresses, VNets that take addresses from an AVNM pool that is not the platform's, and VNets that add handwritten addresses to pool addresses.
Users do not have permission to use the platform pools, so VNets are added through requests. Users can change subnets and NSGs themselves.

The usage and free space of each pool, and the assigned VNets, are shown in "IP addresses" in the portal. The numbers are read from Azure each time you open it.

![Viewing how the pools are used and how much is free on the IP addresses screen](../../portal/public/media/addresses.en.gif)

## 4. Hub and spoke

### 4.1 Hub VNets

The hub of each region is `vnet-<root_id>-hub-<short name>` in `rg-<root_id>-network-<short name>`.
In `free`, it is a VNet without subnets. When you place `production` parts, the subnets for those parts are created (7.1).

The body of the VNet is not rewritten after it is created (`ignore_changes = [body, tags]`), because rewriting the body would delete the subnets that it does not list.
The association with the DDoS protection plan is done by policy.
Only the tags keep being written, through the tags API (`hub_tags` in `stacks/connectivity/main.tf`). When the tags in the settings change, they reach the hub VNet and the GatewaySubnet route table without the body being rewritten.

### 4.2 How they are connected

Vending creates spokes and puts them in the group for their destination (static membership).

| Group | What it holds | Connection to the hub | Organization-wide deny rules |
|:--|:--|:--|:--|
| `ng-<root_id>-corp-<short name>` | The `corp` VNets of that region | Connected | Applied |
| `ng-<root_id>-online-<short name>` | The `online` VNets of that region | Not connected | Applied |

The connectivity configuration `cc-<root_id>-hub-and-spoke-<short name>` connects the `corp` group of each region to its hub.

```hcl
      connectivityTopology = "HubAndSpoke"
      hubs = [{
        resourceId   = azapi_resource.hub[each.key].id
        resourceType = "Microsoft.Network/virtualNetworks"
      }]
      appliesToGroups = [{
        networkGroupId    = azapi_resource.spoke_group["${each.key}/corp"].id
        groupConnectivity = "None"
        # If the hub has a gateway, let the spokes use it.
        useHubGateway = local.gateway ? "True" : "False"
        isGlobal      = "False"
      }]
      isGlobal              = "False"
      deleteExistingPeering = "True"
```

(Lines 156 to 169 of [stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf). The comment is in Japanese in the file.)

- Spokes are not connected to each other directly (`groupConnectivity = "None"`). They are not connected to the hubs of other regions either.
- When there is a gateway, spokes use the hub's gateway (`useHubGateway`).
- AVNM deletes peerings that were created on a spoke by hand (`deleteExistingPeering`). Only AVNM decides connections.
- `sandbox` VNets are not put in any group.

`free` has no firewall, so a `corp` spoke, even though it is connected to the hub, is a closed network with no exit to the internet.

### 4.3 Organization-wide deny rules

Connections from the internet to management ports are denied in all spokes. These are AVNM security admin rules, so they take effect first even if a user allows the traffic in an NSG.

```hcl
  # Ports not accepted from the internet. This deny takes effect first even if an NSG allows them.
  # To add one, add it here. Priorities start at 100 in the order of the key names (rdp, smb, ssh, winrm).
  denied_from_internet = {
    ssh   = { protocol = "Tcp", ports = ["22"] }
    rdp   = { protocol = "Any", ports = ["3389"] }
    winrm = { protocol = "Tcp", ports = ["5985", "5986"] }
    smb   = { protocol = "Tcp", ports = ["445"] }
  }
```

(Lines 15 to 22 of [stacks/connectivity/network-manager.tf](../../stacks/connectivity/network-manager.tf))

The rule names are `deny-<key>-from-internet`. Priorities start at 100 in the alphabetical order of the keys (Terraform `keys` returns names in sorted order). All of them are deny rules, so the order does not change the result. They are not applied to the hubs.

### 4.4 Spoke VNets

Spokes are created by [stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf). The landing zone definition contains only the size and the subnets.

```yaml
networks:
  japaneast:
    size: 22
    subnets:
    - name: snet-app
      size: 26
    - name: snet-data
      size: 27
    - name: snet-batch
      size: 24
    - name: snet-test
      size: 24
```

(From `config/landing-zones/sales-portal.yaml`. Requests rewrite this file, so it is neither linked nor pinned to line numbers. In this sample, `japanwest` also has a VNet for AI workloads.)

| Item | Name | After creation |
|:--|:--|:--|
| Resource group | `rg-<vending>-network-<short name>` | The platform owns it |
| VNet | `vnet-<vending>-<short name>` | The body is left to the user. The size and the DNS servers are owned by the platform (`azapi_update_resource.network`): the DNS proxy for `corp` with a firewall, the Azure default otherwise |
| NSG | `nsg-<vending>-<short name>` (no rules). Placed for every VNet, even without platform subnets | Left to the user |
| Subnets | `subnets` in the definition. Taken from IPAM by size only, with default outbound access disabled | Left to the user |
| Route table | `rt-<vending>-<short name>`. Created regardless of the profile and attached to the platform's subnets | The platform owns which route table is attached. Users may add routes |
| Group membership | `<vending>-<short name>` | The platform owns it |
| Tags | The `tags` of the settings, on the VNet, NSG and route table | The platform owns them (`azapi_update_resource.tags`. An API that writes only tags, so the body is not rewritten) |

The route table is created regardless of the profile because, if it were created only in `production`, switching back to `free` could not delete a route table that is in use, and the apply would stop.
Also, subnets without a route table are denied by a guardrail (`Deny-Subnet-Without-Udr` in `Enforce-GR-Network0`) even in `free`.

A VNet is put in the group only after its contents (subnets, route table, DNS links) are created. When they were added at the same time, AVNM could not change the VNet and the membership ended in a failed state.
That is why the `depends_on` of `azapi_resource.member` lists them.

## 5. Growing a VNet

A vended VNet can be grown with a request (make the `size` number in the definition smaller). It cannot be shrunk. This was decided in [ADR-0046](../adr/ADR-0046-vnet-growth.en.md).

| Mechanism | Description |
|:--|:--|
| Subnet ranges | The platform does not calculate ranges. It writes only the size, as an allocation from the same pool as the VNet, and lets Azure choose |
| How it grows | `azapi_update_resource.network` rewrites the number of addresses in the allocation. Azure grows the range in place or adds a separate range (so there can be two or more ranges) |
| What uses the ranges | IP groups (firewall rules) and the GatewaySubnet routes use all ranges after growth |
| Order | Grow the VNet first, then create subnets (IPAM denies a subnet that falls in the added space if it is created first) |
| Peering with the hub | After growing, sync the hub-side peering (`azapi_update_resource.hub_peering_sync`). AVNM does not sync hub-and-spoke peerings (it syncs automatically only for mesh), so without the sync, the hub cannot reach the added space |

The GatewaySubnet routes split the ranges into blocks of "the size at vending" and write one route per block. `terraform_data.network_unit` remembers the size at vending.
The keys of `for_each` must be known at plan time. If you split by blocks, the count depends only on the size in the definition (4 when vended at /24 and grown to /22).
If the ranges cannot be split that way, the precondition in `stacks/landing-zones/firewall.tf` stops the apply.

The update sends the ranges (`addressPrefixes`) as empty (`sensitive_body`). Otherwise the read-only allocated ranges are not written back and only the ranges remain,
which `Deny-VNet-Without-Ipam` denies.

## 6. Name resolution (DNS)

### 6.1 Zones for Private Link

The zones used to resolve Private Endpoint names (`privatelink.*` and others) are created only once, in `rg-<root_id>-dns-<short name>` of the connectivity subscription (70 zones).
The list is in [config/private-dns-zones.yaml](../../config/private-dns-zones.yaml). The 4 zones whose names include a region are created only for the primary region.

- The policy `Deploy-Private-DNS-Zones` registers the records of Private Endpoints created in `corp` in these zones.
- The list is kept the same as the zones that the policy registers into. The live spec checks that they match, so when an ALZ library update makes them differ, update this list.
- The zones are created by [stacks/connectivity/dns.tf](../../stacks/connectivity/dns.tf).

### 6.2 How spokes resolve names

Name resolution from a spoke depends on whether there is a firewall and whether the VNet is for AI workloads.

| Case | DNS servers of the spoke | Where the zones are linked |
|:--|:--|:--|
| With a firewall (`production`), ordinary `corp` | The DNS proxy of the firewall in that region | The hub (`hub-<short name>`) |
| Without a firewall (`free`), `corp` | Azure default | The spoke (`<vending>-<short name>`) |
| VNet for AI workloads (`corp`) | Azure default (even with a firewall) | The spoke |
| `online` | Azure default (the platform keeps writing it) | Not linked |

On the vending side, the condition is the following line.

```hcl
  # Without a firewall, corp spokes link directly to the zones to resolve names.
  # Names that are not in a zone are sent to internet DNS (fallback).
  # VNets for AI workloads keep the Azure default DNS even with a firewall, so they are linked the same way.
  dns_links = merge([
    for region, network in local.networks : {
      for zone in module.config.private_dns_zone_names : "${region}/${zone}" => {
        region = region
        zone   = zone
      }
    } if local.corp && (!local.toggles.firewall || network.ai)
  ]...)
```

(Lines 49 to 59 of [stacks/landing-zones/network.tf](../../stacks/landing-zones/network.tf))

`azapi_update_resource.network` writes the DNS servers on every run, for both `corp` and `online`. If a user changes them, the next run puts them back.
The IP of the firewall is derived from the hub range with the same formula, without reading the firewall (7.2).

### 6.3 Fallback to the internet

Zone links enable fallback to the internet (`resolutionPolicy = "NxDomainRedirect"`). This was decided in [ADR-0006](../adr/ADR-0006-dns-internet-fallback.en.md).
When a `privatelink.*` zone is linked, names that have no record in the zone can no longer be resolved. For example, connecting through the public endpoint to storage on which another tenant has a Private Endpoint fails.
With fallback, names that are not in the zone are resolved again with public DNS. Whether traffic is allowed is decided by the firewall and policy, not by name resolution.

In exchange, when a record is not registered, the name resolves to a public IP, and traffic meant to stay private may go to the public endpoint. That is why the live spec checks that records are registered and resolve to private IPs.

### 6.4 Users' zones and custom zones

Only zones that services create for each cluster or server can be placed in users' subscriptions. This was decided in [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md).

| Kind | Where | Created by | Link to the hubs |
|:--|:--|:--|:--|
| Zones that services create (per-cluster or per-server names of AKS, PostgreSQL, MySQL) | The user's subscription | The service | The policy `Deploy-Hub-Dns-Link-<short name>` (one per hub; [modules/policy/hub-links.tf](../../modules/policy/hub-links.tf)) |
| Custom zones (such as `sales-portal.internal`) | `rg-<root_id>-dns-custom-<short name>` in the connectivity subscription | The vending stack ([stacks/landing-zones/dns.tf](../../stacks/landing-zones/dns.tf)) | All hubs and the VNets of that vending |
| Other zones | Not allowed (denied by the policy `Deny-Spoke-Dns-Zones`) | - | - |

If users could link zones with any name to the hubs, they could redirect other people's names or internet names to their own records. This prevents that.
`alzkit validate` checks the names of custom zones ([src/alzkit/dns.py](../../src/alzkit/dns.py)).

- They must be under one of the suffixes in the platform setting `custom_dns_suffixes` (`internal` in this environment)
- They must not overlap other zones (names in a parent-child relation also count as overlapping)
- They must not contain `privatelink`

> **Try it**: In `config/landing-zones/sales-portal.yaml`, change `sales-portal.internal` in `private_dns_zones` to `sales-portal.example.com`, and run `uv run alzkit validate`.
> It fails with an error (in Japanese) saying that the name must be under one of: internal. After checking, restore it with `git checkout -- config`.

### 6.5 DNS Private Resolver

The toggle `dns_private_resolver` places a DNS Private Resolver (`dnspr-<root_id>-<short name>`) in the hub. It is used for name resolution with on-premises, and as the upstream of the firewall's DNS proxy.

| Part | Description |
|:--|:--|
| Inbound endpoint `in` (`snet-dns-in`) | Queried by on-premises and by the firewall's DNS proxy |
| Outbound endpoint `out` (`snet-dns-out`) | Sends names that match a forwarding rule to DNS servers on-premises or elsewhere |
| Forwarding ruleset `dnsfrs-<root_id>-<short name>` | `dns_forwarding_rules` in `config/settings.yaml` (name, domain, DNS servers). The same ruleset is created in every region. None are written in this environment yet |

Name resolution in `production` goes: spoke → DNS proxy of the firewall → inbound endpoint → zones linked to the hub, forwarding rules, and the internet, in that order.

### 6.6 VNets for AI workloads

Setting `networks.<region>.ai: true` in the landing zone definition makes that VNet one for AI workloads (a setup that puts the Agent Service of Microsoft Foundry into the VNet).
This was decided in [ADR-0045](../adr/ADR-0045-ai-workload-network.en.md). It can be placed only in `corp`, and the size must be /21 or larger. It cannot be switched after creation.

- Before the user's subnets, the platform creates `snet-agents` (/24), `snet-mcp` (/26; both delegated to `Microsoft.App/environments`), `snet-pe` (/26), and `snet-gateway` (/27; the way out of the AI gateway) (`ai_network` in `modules/config`).
- The DNS servers stay at the Azure default even with a firewall. When the DNS servers are addresses inside `10.0.0.0/8`, agents may fail to resolve names (a limitation in the Microsoft documentation).
- Instead, the VNet is linked directly to the zones, and also to the forwarding ruleset if there is a DNS Private Resolver (`azapi_resource.forwarding_link`).
- With a firewall, the platform adds rules for agents to sign in to Entra ID (`ai-entra-id`, `ai-identity`), and a rule to get the base container when an agent is built from source code (`ai-code`), to the rules of that vending. As with other `corp` VNets, traffic leaves through the firewall.

## 7. Production parts

The parts that only `production` places in the hubs are created by [stacks/connectivity/hub.tf](../../stacks/connectivity/hub.tf). Each is controlled by a toggle.

| Part | Toggle | `free` | `production` |
|:--|:--|:--|:--|
| Azure Firewall and the routing configuration | `firewall`, `firewall_sku` | None | `Premium` |
| Bastion | `bastion`, `bastion_sku` | None | `Premium` |
| DNS Private Resolver | `dns_private_resolver` | None | Yes |
| ExpressRoute gateway | `expressroute_gateway` | None | Yes |
| VPN gateway | `vpn_gateway` | None | Yes |
| DDoS protection | `ddos_protection` (`none`, `ip`, `network`) | `none` | `network` |

The cost is large: the firewall alone is over 1,800 dollars a month (chapter 11 of [DES-005](../design/DES-005-network.en.md)).

### 7.1 Hub subnets

Subnet ranges are cut from fixed positions in the hub range (/22). The positions are in `hub_subnet_layout` in `modules/config`, so adding or removing a part does not move the other subnets.

| Subnet | Size | Position (Japan East example) | Part | NSG |
|:--|:--|:--|:--|:--|
| `AzureFirewallSubnet` | /26 | `10.10.0.0/26` | Firewall | None |
| `AzureFirewallManagementSubnet` | /26 | `10.10.0.64/26` | Management NIC of the firewall | None |
| `GatewaySubnet` | /26 | `10.10.0.128/26` | Gateways | None |
| `AzureBastionSubnet` | /26 | `10.10.0.192/26` | Bastion | `nsg-<root_id>-bas-<short name>` (rules Bastion needs) |
| `snet-dns-in`, `snet-dns-out` | /28 | `10.10.1.0/28`, `10.10.1.16/28` | DNS Private Resolver | `nsg-<root_id>-dns-<short name>` (default rules only) |

- Subnets for parts that are not placed are not created.
- Hub subnet addresses are not taken from IPAM, because subnets taken from IPAM cannot be used for gateways, firewalls, or delegated subnets. The hub range itself is taken from IPAM.
- The whole connectivity subscription is exempted from the guardrail that denies subnets without a route table (`hub-subnets-without-route-table` in `modules/policy/hub-exemptions.tf`). The exemption exists before any part or region is added, so neither adding parts nor adding a region gets the hub subnets denied.
- Azure accepts only one operation at a time on the same VNet. The subnets, DNS Private Resolver, firewall, gateways, and Bastion are ordered in that sequence with `depends_on`, and `locks` and retries are also used.

### 7.2 Azure Firewall

There is one firewall (`afw-<root_id>-<short name>`) and one policy (`afwp-<root_id>-<short name>-<SKU in lowercase>`) for each region. All policies are created from the same definition.

```hcl
    properties = merge(
      {
        sku = { tier = local.toggles.firewall_sku }
        # Deny destinations known to be bad by threat intelligence.
        threatIntelMode = "Deny"
        # Point spoke DNS at the firewall. It resolves the Private DNS zones linked to the hub,
        # and allows names (FQDNs) in network rules. With a DNS Private Resolver, it queries that.
        dnsSettings = {
          enableProxy = true
          servers     = local.toggles.dns_private_resolver ? [azapi_resource.resolver_inbound[each.key].output.properties.ipConfigurations[0].privateIpAddress] : []
        }
      },
      # Intrusion detection and prevention (Premium only). Deny when detected.
      local.toggles.firewall_sku == "Premium" ? { intrusionDetection = { mode = "Deny" } } : {},
    )
```

(Lines 252 to 266 of [stacks/connectivity/hub.tf](../../stacks/connectivity/hub.tf))

- The SKU is `Standard` or `Premium`. `Basic` cannot be chosen because it has no DNS proxy.
- The name of the policy carries the SKU, because a policy of a higher SKU cannot be attached to a firewall of a lower SKU. When the SKU changes, the policy of the new SKU is created first, the firewall is switched, and then the old policy is deleted. The rules of each landing zone are deleted together with the old policy and are created again by the vending stack in the same run, so they stop in the meantime (up to about 35 minutes) ([ADR-0049](../adr/ADR-0049-firewall-sku-change.en.md)).
- No zones are written. In regions with zones, Azure picks the available zones and places it zone-redundant. Writing zones makes creation fail in regions with capacity limits (it was denied in Japan East).
- The management NIC can be enabled only at creation, so it is attached from the start. It is needed to point the default route at on-premises (forced tunneling).
- The private IP is the fifth address of `AzureFirewallSubnet` (Azure reserves the first four; `10.10.0.4` in the Japan East example). The vending stack derives it with the same formula, without reading the firewall, because in the plan of the change that adds the firewall, the firewall does not exist yet. If the IP of the created firewall differs, a `postcondition` stops the apply.

### 7.3 Rules and the ledger

Only allow rules are written. Traffic that is not written is denied by the firewall.

| Rule collection group | Priority | Where it is written | Who changes it | Stack that creates it |
|:--|:--|:--|:--|:--|
| `rcg-<root_id>-common` (common rules) | 200 | `firewall_rules` in `config/settings.yaml` | Platform administrators (request "Common firewall rules") | `connectivity` |
| `rcg-lz-<vending>` (rules of a vending) | 20000 | `firewall_rules` in the landing zone definition | A user's request (firewall opening request), approved by a platform administrator | `landing-zones` |

The current common rules are only the seven that every VM needs. Four are for the agents that the platform's policies and Defender put in VMs (`azure-monitor`, `guest-configuration`, `attestation`, `defender-for-endpoint`). Three are for Windows updates, Windows activation and time synchronization (`windows-update`, `windows-activation`, `time`).

```yaml
firewall_rules:
- name: azure-monitor
  description: The Azure Monitor agent sends logs and performance data
  type: network
  protocols:
  - TCP
  addresses:
  - AzureMonitor
  ports:
  - '443'
```

(From [config/settings.yaml](../../config/settings.yaml). Requests rewrite this file, so it is not pinned to line numbers. The `description` value is in Japanese in the file.)

- Both use the same rule format ([schemas/firewall-rules.schema.json](../../schemas/firewall-rules.schema.json)). There are two types: `application` (destinations written as names; HTTP, HTTPS) and `network` (addresses or names; TCP, UDP, ICMP).
- Both are converted to the Azure format by [modules/firewall-rules](../../modules/firewall-rules/main.tf).
- When a common rule has no source, the source is the vending pool of that region. The source of a vending's rules is the IP group `ipg-<vending>-<short name>`, which holds the ranges of that vending's VNets.
- A policy can hold up to 90 rule collection groups. The common rules use one, so up to 89 vendings with rules can exist per region (`RULE_COLLECTION_GROUP_LIMIT` in [src/alzkit/firewall.py](../../src/alzkit/firewall.py)).
- `alzkit validate` checks the combinations of types and fields, how addresses and ports are written, and overlapping names. The request forms in the portal use the same rules.

The list of rules and their status are shown in "Ledger" → "Firewall" in the portal. The status is decided by whether the rule collection group is in the firewall policy (Resource Graph).

| Status | Meaning |
|:--|:--|
| In effect | It is in the firewall policy |
| To be applied | It is in the definition, but the firewall policy does not have the rule collection group yet |
| To be removed | The vending was cancelled (`removed`). The rules are removed by the next run of the vending pipeline |
| Not in effect | A setup without a firewall (`free`). It stays in the definition and takes effect when a firewall is placed |

![Viewing firewall rules and exemptions in the ledgers](../../portal/public/media/ledger.en.gif)

### 7.4 Routing

When there is a firewall, the AVNM routing configuration `rtc-<root_id>` distributes a default route (`0.0.0.0/0` → private IP of the firewall) to the `corp` groups.

- It uses the route tables attached to the spoke subnets (`routeTableUsageMode = "UseExisting"`). AVNM adds its route to `rt-<vending>-<short name>`, which vending attached.
- BGP routes are not propagated to spokes (`disableBgpRoutePropagation`). Traffic to on-premises also goes through the firewall.
- If a user writes a route to `0.0.0.0/0`, AVNM does not add its own route to that route table (an AVNM rule). Traffic would then bypass the firewall, so the user guide says not to write one, and the live spec checks it.
- It is not applied to `online` spokes.

When there is also a gateway, traffic from on-premises to spokes goes through the firewall too. The connectivity stack attaches the route table `rt-<root_id>-gateway-<short name>` to `GatewaySubnet`,
and the vending stack adds routes with the exact prefixes of each spoke (`gateway_route` in `stacks/landing-zones/firewall.tf`). This is because the AVNM routing configuration cannot follow changes in VNet ranges.

### 7.5 Gateways, Bastion, and DDoS protection

| Part | Name | Description |
|:--|:--|:--|
| ExpressRoute gateway | `vgw-<root_id>-er-<short name>` | `ErGw1AZ` in regions with zones, `Standard` in regions without |
| VPN gateway | `vgw-<root_id>-vpn-<short name>` | `VpnGw2AZ` or `VpnGw2`. Route-based, generation 2, with BGP |
| Bastion | `bas-<root_id>-<short name>` | One per hub. Except with `Basic`, you can connect from local SSH or RDP tools (`enableTunneling`) |
| DDoS protection | `ddos-<root_id>-<primary short name>` (with `network`) | `network` creates one plan, and policy (`Enable-DDoS-VNET`, `Enforce-GR-Network0`) associates VNets with it. `ip` enables it on each public IP of the hubs |

Gateway connections (ExpressRoute circuits, on-premises devices) need information about the other side, so this stack does not create them. Platform administrators create them ([OPS-003](../operations/OPS-003-operations.en.md)).

### 7.6 How to change them

Parts are requested by profile or by item from "Change platform configuration" in "Administration" in the portal (chapter 12 of LRN-003).
They are not created in Azure right away; the pipeline creates them after approval. Because they cost a lot, they are not always kept in the live environment. Their shape is checked with a local plan and a policy pre-check, and the `production` configuration was also placed in the live environment for just a few hours and checked (section 8.9 of DES-005).
In Japan East, new Azure Firewall deployments that specify zones are refused. This platform does not write zones, so it can create one. Before you switch to `production`, check that the regions you use have no restriction on new deployments (OPS-003).

## 8. Letting go before removing parts (detach)

Parts are created in the order `connectivity` → `policy` → `landing-zones`, and later ones use earlier ones. Removal goes the other way: unless the side that uses a part lets go first, Azure refuses to delete it.
The pipeline always runs in creation order, so only when there are parts to remove, the side that uses them is made to let go first. This was decided in [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md).

```mermaid
flowchart LR
  PLAN[plan job<br>shows with --dry-run] --> POL[detach policy<br>stop enforcing]
  POL --> LZD[detach landing-zones<br>remove VNets and rcg-lz]
  LZD --> CON[detach connectivity<br>remove hub VNets]
  CON --> APPLY[apply of the connectivity stack<br>delete parts]
```

| Part | What uses it | Side that lets go | What it does |
|:--|:--|:--|:--|
| DDoS protection plan | Associations of hub and vending VNets | `policy`, `landing-zones`, `connectivity` | Stops the effect of the policy that associates them, then removes the VNets from the plan |
| Forwarding ruleset of the DNS Private Resolver | Links of VNets for AI workloads | `landing-zones` | Deletes the links |
| Firewall policy | Rule collection groups of vendings (`rcg-lz-*`) | `landing-zones` | Deletes the groups |
| Gateways | "Use the hub's gateway" on spoke peerings | `connectivity` | Commits the connectivity configuration with `useHubGateway` set to `False` and waits until it finishes in all regions |
| Assignments removed by a toggle (such as AMBA) | What the policy would recreate | `policy` | Stops enforcing (before the `management` stack) |

- The code is in [src/alzkit/detach.py](../../src/alzkit/detach.py) (`uv run alzkit detach policy|landing-zones|connectivity`). Each runs with the identity that created those resources.
- The plan job of `.github/workflows/terraform.yaml` shows what will be let go with `--dry-run --github-output`, and the `detach-policy` and `detach-landing-zones` jobs run only when there is something. `connectivity` is the "Detach hub networks" step in the apply job of the connectivity stack.
- What to let go is decided by the toggles and the actual state in Azure. When no part is being removed (the usual case), it does nothing, and running it any number of times gives the same result.
- Until the policy change has spread, a VNet that is removed gets associated again. It retries every 60 seconds, for up to 30 minutes.

## 9. Not used: Network Security Perimeter

The platform PaaS resources (workspaces, storage) are not enclosed in a Network Security Perimeter. This was decided in [ADR-0043](../adr/ADR-0043-no-network-security-perimeter.en.md).
In enforced mode, Entra ID logs, diagnostic settings of all resources, Traffic Analytics, flow logs, and the export stop. In transition mode, nothing is denied, and only the cost and the effort of watching it increase.
Storage has public access disabled and shared keys forbidden, and workspaces are protected with Entra ID authentication and RBAC (chapters 2 and 8 of LRN-003).
Users are not prevented from using it for PaaS in their own vended subscriptions.
The exception is the storage of the AI services and the Databricks service that the platform creates in a landing zone. Some services use its public endpoint, so it is enclosed in a perimeter that lets only the chosen parties through
([modules/encrypted-storage/perimeter.tf](../../modules/encrypted-storage/perimeter.tf)).

## 10. Quick reference for changes

| What you want to change | Where to change it | How to check |
|:--|:--|:--|
| Add an organization-wide deny rule | `denied_from_internet` in `stacks/connectivity/network-manager.tf` | The plan of the PR |
| Common firewall rules | `firewall_rules` in `config/settings.yaml` (request "Common firewall rules") | `uv run alzkit validate` |
| Firewall rules of a vending | `firewall_rules` in the landing zone definition (firewall opening request) | Same as above, and "Firewall" in the ledgers |
| Address reservations | `reservations` in `config/settings.yaml` (request "Address reservation and release") | Same as above, and "IP addresses" in the portal |
| VNet size and subnets | `networks` in the landing zone definition (request "VNet vending and expansion") | Same as above |
| Custom DNS zones | `private_dns_zones` in the landing zone definition | Same as above, and "DNS zones" in the ledgers |
| DNS forwarding rules | `dns_forwarding_rules` in `config/settings.yaml` | Same as above |
| The list of zones for Private Link | `config/private-dns-zones.yaml` | `uv run alzkit validate --strict`, live spec |
| `production` parts | Toggles ("Change platform configuration" in the portal) | The plan of the PR, and the list of what will be let go |

The live specs are [tests/spec/test_connectivity.py](../../tests/spec/test_connectivity.py) and [tests/spec/test_landing_zones.py](../../tests/spec/test_landing_zones.py).

## Check your understanding

```quiz
? Where is the address of a vended spoke decided?
- The address written in the landing zone definition
+ The IPAM of AVNM assigns it from the vending pool, with the size written in the definition
- A platform administrator decides it by looking at a spreadsheet ledger
> As ADR-0005 says, the only ledger of addresses is IPAM. The definition contains only the size.
> Deny-VNet-Without-Ipam denies VNets that take addresses from outside the pools.
```

```quiz
? In production, how are names resolved in an ordinary corp spoke?
+ The DNS of the VNet points at the DNS proxy of the firewall, which resolves with the zones linked to the hub
- Azure default DNS resolves with zones linked directly to the spoke
- An on-premises DNS server that the user configured resolves them
> When there is a firewall, vending points the DNS of the VNet at the private IP of the firewall, and the zones are linked to the hub.
> Direct links are used for setups without a firewall and for VNets for AI workloads.
```

```quiz
? Why does a VNet for AI workloads keep the Azure default DNS even when there is a firewall?
- Because AI services do not use name resolution
+ Because agents may fail to resolve names when the DNS servers are addresses inside 10.0.0.0/8
- Because the DNS proxy of the firewall denies AI services
> As ADR-0045 says, this is a limitation in the Microsoft documentation. Instead, the VNet is linked directly to the zones and the forwarding ruleset.
> As with other corp VNets, outbound traffic goes through the firewall by the route table.
```

```quiz
? Why are the GatewaySubnet routes written per block of the size at vending, not per range of the VNet?
- To reduce the number of routes in the route table
- Because Azure does not accept routes per range
+ Because the keys of for_each must be known at plan time, and the number of blocks depends only on the size in the definition
> How many ranges there are after growth is decided by Azure, so it is not known at plan time (ADR-0046).
> When the ranges cannot be split into blocks, a precondition stops the apply.
```

```quiz
? When you go back from production to free, what runs before the apply of the connectivity stack?
- Nothing. When the connectivity stack deletes the parts, the sides that use them are deleted together
+ Detach runs, so that the sides that use the parts (policy, landing-zones, connectivity) let go of them
- The vending stack deletes all VNets first
> As ADR-0047 says. A DDoS protection plan cannot be deleted while VNets are associated, and a gateway sometimes cannot be deleted while peerings use it.
> The plan job shows what will be let go with --dry-run, and detach runs only when there is something.
```

## Summary

- The center of the network is AVNM. IPAM hands out addresses, the connectivity configuration connects `corp` to the hubs, and security admin rules apply common denies to all spokes.
- The only ledger of addresses is IPAM. The definition contains only the size, and policy denies addresses outside the pools. VNets can be grown with a request.
- Name resolution uses the DNS proxy and hub links when there is a firewall, and spoke links when there is not. VNets for AI workloads always use direct links.
- The firewall, routing, gateways, Bastion, DNS Private Resolver, and DDoS protection are `production` parts, in `stacks/connectivity/hub.tf`.
- When parts are removed, detach runs in the pipeline so that the sides that use them let go first.

The flow of vending is covered in LRN-005 (Vending and teams), and the inside of the pipeline in LRN-006 (Pipelines and identities).

## Learn more

- [DES-005 Detailed design (network)](../design/DES-005-network.en.md): The main design for this chapter. Addresses, connections, DNS, parts, cost, and how transient errors are handled
- [ADR-0005](../adr/ADR-0005-network-manager.en.md): The decision to manage the network with AVNM
- [ADR-0006](../adr/ADR-0006-dns-internet-fallback.en.md): Internet fallback for Private DNS
- [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md): Zones that can be placed in users' subscriptions, and custom zones
- [ADR-0043](../adr/ADR-0043-no-network-security-perimeter.en.md): The decision not to enclose the platform PaaS in a Network Security Perimeter
- [ADR-0045](../adr/ADR-0045-ai-workload-network.en.md): DNS and subnets of VNets for AI workloads
- [ADR-0046](../adr/ADR-0046-vnet-growth.en.md): The decision to let IPAM choose subnet ranges so that VNets can grow
- [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md): Letting go from the using side before removing parts
- [DES-006 Detailed design (vending)](../design/DES-006-vending.en.md): Vending spoke VNets, firewall rules, and VNets for AI workloads (chapter 7)
- [DES-007 Detailed design (portal)](../design/DES-007-portal.en.md): The IP addresses screen and the ledgers (9.3, 9.6)
- [OPS-003](../operations/OPS-003-operations.en.md): Day-to-day operations such as gateway connections
