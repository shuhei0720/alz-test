---
id: DES-005
title: Detailed design (network)
status: approved
updated: 2026-12-29
source_hash: "ba5959c096af"
---

# Detailed design (network)

The design of address management, the hub VNets, the connection of hubs and spokes, the organization-wide deny rules, the DNS zones for Private Link, flow logs,
and the hub parts of `production` (firewall, routing, gateways, Bastion, DNS Private Resolver, DDoS protection).
The `connectivity` stack creates them in the connectivity subscription. The overall approach is in [DES-001](DES-001-architecture.en.md),
identities and permissions are in [DES-002](DES-002-control-plane.en.md), and policies are in [DES-003](DES-003-governance.en.md).

Chapters 1 to 7 cover what is created on either profile. The parts only for `production` are in chapter 8, and the differences per profile are in chapter 9.

## 1. Structure

```mermaid
flowchart TB
  subgraph CONN[Connectivity subscription]
    subgraph RG1[rg-alz-network-jpe]
      AVNM[avnm-alz<br>Network management]
      POOL[Address pools<br>Region → purpose]
      HUB1[vnet-alz-hub-jpe]
    end
    subgraph RG2[rg-alz-network-jpw]
      HUB2[vnet-alz-hub-jpw]
    end
    subgraph RG3[rg-alz-dns-jpe]
      DNS[70 Private DNS zones]
    end
  end
  subgraph LZ[Vended subscriptions]
    S1[corp spokes]
    S2[online spokes]
  end
  POOL -. Allocates addresses .-> HUB1 & HUB2 & S1 & S2
  AVNM -- Connects --> S1
  S1 <-- Peering --> HUB1
  AVNM -- Applies deny rules --> S1 & S2
  POL[Policies] -. Registers private endpoint records .-> DNS
  S1 -. Links for name resolution .-> DNS
```

| Thing | Name | Location |
|:--|:--|:--|
| Resource group (network) | `rg-<root_id>-network-<short name of the region>` | Connectivity subscription. One per region |
| Network management (AVNM) | `avnm-<root_id>` | Resource group of the primary region |
| Pool (region) | `ipam-<root_id>-<short name>` | AVNM |
| Pool (purpose) | `ipam-<root_id>-<short name>-platform`, `…-landingzones` | Same as above |
| Hub VNet | `vnet-<root_id>-hub-<short name>` | Resource group of each region |
| Groups that hold spokes | `ng-<root_id>-corp-<short name>`, `ng-<root_id>-online-<short name>` | AVNM |
| Connectivity configuration | `cc-<root_id>-hub-and-spoke-<short name>` | Same as above |
| Security admin configuration | `sac-<root_id>`, with the rule collection `rc-<root_id>-baseline` | Same as above |
| Resource group (DNS) | `rg-<root_id>-dns-<short name of the primary region>` | Connectivity subscription |
| Firewall, firewall policy | `afw-<root_id>-<short name>`, `afwp-<root_id>-<short name>-<SKU in lowercase>` | Resource group of each region (`production`) |
| Routing configuration | `rtc-<root_id>`, with the rule collection `rc-<root_id>-to-firewall-<short name>` | AVNM (`production`) |
| Gateways | `vgw-<root_id>-er-<short name>`, `vgw-<root_id>-vpn-<short name>`, route table of GatewaySubnet `rt-<root_id>-gateway-<short name>` | Resource group of each region (`production`) |
| Bastion | `bas-<root_id>-<short name>` | Same as above |
| DNS Private Resolver | `dnspr-<root_id>-<short name>`, forwarding ruleset `dnsfrs-<root_id>-<short name>` | Same as above |
| DDoS protection plan | `ddos-<root_id>-<short name of the primary region>` (when `ddos_protection` is `network`) | Resource group of the primary region |

Names and IDs follow from the naming rules. The vending and policy stacks build IDs with the same rules and use them.

The scope managed by AVNM is the top-level management group of the production hierarchy. VNets of vended subscriptions are included too.
To use a management group as a scope, `Microsoft.Network` must be registered on that management group.
Seeding registers it ([ADR-0023](../adr/ADR-0023-resource-providers-declared-per-stack.en.md), [OPS-001](../operations/OPS-001-initial-setup.en.md)).

## 2. Address management

The only address ledger is the IPAM of AVNM. Allocated addresses are written neither in settings files nor in spreadsheets
([ADR-0005](../adr/ADR-0005-network-manager.en.md)).

The settings hold only the range of each region and reservations of ranges used outside Azure (`regions.<name>.address_space` and `reservations`
in `config/settings.yaml`).
How the pools are divided follows from them.

| Pool | How the range is decided | Example in this environment (Japan East) |
|:--|:--|:--|
| Region | `address_space` | `10.10.0.0/16` |
| For the platform (`platform`) | The first sixteenth of the region's range | `10.10.0.0/20` |
| For vending (`landingzones`) | The second half of the region's range | `10.10.128.0/17` |

- There is no parent pool for all regions. With only one region, the parent and the child would have the same range, and Azure refuses that.
- The rest (in the example, from `10.10.16.0/20` to `10.10.127.255`) is left free. It is used when a purpose is added.
- The side that creates a VNet specifies only the pool and the size. IPAM decides the addresses. The hub takes
  1,024 addresses (/22) from the platform pool.
- `address_space` must be private addresses, between /8 and /20 in size, and must not overlap between regions.
  The validation of the settings checks this.
- Ranges used outside Azure (on-premises and so on) should not be put in the region's range if possible. Ranges that do end up in it are
  reserved ("Reservations" below).
- The range of a region is not changed after deployment. It cannot be shrunk while allocations remain in the pools.
  Requests in the portal also do not allow changing the range of a deployed region (10.6 of [DES-007](DES-007-portal.en.md)).
- The usage and free space of each pool, and the allocated VNets, can be seen in "IP addresses" in the portal
  (9.3 of [DES-007](DES-007-portal.en.md)). The description of a pool (such as "for vending in japaneast (spokes)") becomes its name on the screen.

### Reservations

When a range used outside Azure falls in the range of a region, that range is reserved so that it is not allocated to VNets (FR-PRT-28).
Reservations are written in `reservations` in `config/settings.yaml` (name, range, purpose), and the `connectivity` stack
creates them as static allocations of IPAM (`staticCidrs`). Both adding and removing them is done with the portal request "Address reservation and release".

| Where the reserved range falls | Pool it is put in |
|:--|:--|
| The range for vending | The vending pool |
| The range for the platform | The platform pool |
| The rest, neither of the above | The region pool |

- The pool is decided from the range. The person making the request does not choose it.
- What the validation of the settings checks: names do not overlap; the range is in the range of exactly one region; it does not contain a whole purpose pool
  (if it would, write it as ranges split so that each fits in one of them); reservations do not overlap each other.
- What was confirmed in the live environment: static allocations can be placed in the region pool too, as long as they are in the rest of the range not divided into purpose pools.
  Azure rejects ranges that overlap a purpose pool. A range can be rewritten without recreating it. Reservations count as "allocated" in the pool.
- IPAM rejects, at apply, a reservation that overlaps a range already allocated to a VNet. The portal looks at the current free space when the request is submitted,
  and reports this in advance.

### Denying addresses not from the pools

In users' subscriptions (under `landingzones`: `corp` and `online`), the policy `Deny-VNet-Without-Ipam` denies VNets that took addresses
from anywhere other than the pools (FR-NET-03). Addresses not in the ledger cannot be created.

| What is denied | Reason |
|:--|:--|
| A VNet with addresses written by hand | It is not in the ledger. It overlaps other VNets or on-premises |
| A VNet that took addresses from a pool that is not the platform's AVNM | Users can create an AVNM and pools in their own subscription. Taking from those would give any addresses they like |
| A VNet that adds addresses written by hand to addresses taken from a pool | The added part is not in the ledger |

- Users have no permission to use the platform pools. Only vending can create VNets, so VNets are added by request.
  Changes such as subnets, NSGs and DNS settings can still be made by users themselves (they are not denied as long as the VNet addresses do not change).
- It is not assigned to `sandbox`. Those are not connected to anything else, so overlapping addresses cause no trouble.
- It is not assigned to the platform subscriptions (under `platform`) either. The code takes the hub from the platform pool.
- The live specs confirm the deny by asking Azure without creating a VNet (policy pre-evaluation).

## 3. Connecting hubs and spokes

Vending creates spoke VNets and puts them in the group matching where they are vended (chapter 7 of [DES-006](DES-006-vending.en.md)).

| Group | What it holds | Connection with the hub | Organization-wide deny rules |
|:--|:--|:--|:--|
| `ng-<root_id>-corp-<short name>` | VNets of `corp` vendings in that region | Connected | Applied |
| `ng-<root_id>-online-<short name>` | VNets of `online` vendings in that region | Not connected | Applied |

- Deployed configurations take effect automatically on VNets in the groups. AVNM creates peerings on both sides.
  Adding spokes does not change this stack.
- Membership is decided explicitly by vending (static membership). Adding them automatically with a policy is not used.
  Only vending creates spokes, so which group to put a spoke in is decided when it is created.
- The connection is hub and spoke per region. Spokes are not connected to each other directly.
  They are not connected to hubs in other regions either (regions do not depend on each other).
- When hub gateways are placed (toggles `expressroute_gateway`, `vpn_gateway`), spokes are set to use them
  (`useHubGateway` of the connectivity configuration).
- AVNM deletes peerings created by hand on spokes (`deleteExistingPeering`). Only AVNM decides connections.

There is no firewall on `free`. `corp` spokes are connected to the hub, but become a closed network without an exit
to the internet (FR-NET-14). The request page shows this. On `production`, spoke traffic goes through
the firewall (8.3).

## 4. Organization-wide deny rules

Connections from the internet to management ports are denied in all spokes. They are applied as AVNM security admin rules, so
even if users allow them in an NSG, these take effect first.

| Rule | Protocol | Port |
|:--|:--|:--|
| `deny-ssh-from-internet` | TCP | 22 |
| `deny-rdp-from-internet` | All | 3389 |
| `deny-winrm-from-internet` | TCP | 5985, 5986 |
| `deny-smb-from-internet` | TCP | 445 |

To add a rule, add it to `denied_from_internet` in `stacks/connectivity/network-manager.tf`.
They are not applied to hubs (only parts of the platform are placed in hubs).

## 5. Deploying configurations

AVNM configurations do not take effect just by being created. They take effect only when deployed to a region.

- A deployment is an operation that passes "the list of configurations to be in effect in this region", and the list passed becomes the target state as it is.
  During apply, the connectivity configuration and the security admin configuration are deployed to all regions.
- When configurations or rules change, the deployment is done again (Terraform recreates the deployment operation).
- On deletion, an empty list is deployed first to remove the configurations. Without removing them, the configurations cannot be deleted.
- On `production`, the routing configuration (8.3) is deployed in the same way.
- All connectivity configurations are deployed to all regions. A configuration takes effect only on VNets in its groups,
  and the groups are split per region, so the result is the same. This needs fewer definitions than splitting deployments per region.
- A region is removed (deleted from `regions` in the settings) only by destroying and redeploying the platform. Deleting the
  configurations and network groups of a removed region needs its deployment removed first and the deployments to the remaining
  regions redone, and one apply cannot keep this order. A plan check refuses plans that delete configurations or network groups
  when the run is not a destroy (`tests/plan/test_destroy_guard.py`; not even the destroy allowlist lets it through).
  A destroy removes the deployments of all regions first, so it has no such ordering problem.

The operation that reads the deployment status cannot be called with Reader permissions (the live specs run with a Reader identity).
That the configurations are in effect is confirmed by the vending live specs, through the state of the peerings.
To check it locally, run the following with Network Contributor permissions or higher.

```bash
az rest --method post \
  --url "https://management.azure.com<AVNM ID>/listDeploymentStatus?api-version=2026-03-01" \
  --body '{"regions": ["japaneast", "japanwest"], "deploymentTypes": ["Connectivity", "SecurityAdmin", "Routing"]}'
```

## 6. Private DNS zones

The zones used for name resolution of private endpoints (`privatelink.*`) are created only once, as one set (70 zones).

- Records of private endpoints created in `corp` are registered in these zones by a policy (`Deploy-Private-DNS-Zones`)
  (those of the AI services created by the platform do not wait for the policy; the vending stack registers them as it creates them).
  Users do not create the zones (in `corp`, a policy denies their creation).
- The list of zones is the same as the zones that policy registers into. The live specs check that they match.
  When the ALZ library is upgraded and the targets of the policy change, the test fails, so align the list in `config/private-dns-zones.yaml`
  (the list is also used by the vending stack to link spokes to the zones, and to check the names of custom zones).
- Zones whose names include a region name (4 zones, such as AKS and Azure Backup) are created only for the primary region (the same rule as the policy).
- The remediation identity of the policy is assigned a role that writes to the zones, targeting the DNS resource group
  (the `policy` stack; [DES-003](DES-003-governance.en.md) 3.5). For this reason, the policies are applied after this stack.

Name resolution from spokes differs by profile.

| | Where the zones are linked | DNS of the spokes |
|:--|:--|:--|
| With a firewall (`production`) | Hubs | The DNS proxy of the firewall |
| Without a firewall (`free`) | Spokes (vending links them) | Azure default DNS |
| VNets for AI workloads (either profile) | That VNet (vending links it) | Azure default DNS. If there is a DNS Private Resolver, the forwarding ruleset is linked too ([ADR-0045](../adr/ADR-0045-ai-workload-network.en.md)) |

For both kinds of link, fallback to the internet is enabled
([ADR-0006](../adr/ADR-0006-dns-internet-fallback.en.md)). On `free`, the zones are not linked to hubs (there is no part that resolves names).

### 6.1 Private DNS zones in users' subscriptions

In users' subscriptions (under `landingzones`), only zones that services create per cluster or per server can be placed
(FR-NET-15; [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md)). The policy `Deny-Spoke-Dns-Zones` denies the others.

| Service | Names of zones that can be placed | Examples of denied names |
|:--|:--|:--|
| AKS private cluster | `<name>.privatelink.<region>.azmk8s.io`, `<name>.private.<region>.azmk8s.io` | `privatelink.japaneast.azmk8s.io`, `hcp.japaneast.azmk8s.io` |
| PostgreSQL flexible server | `<server>.private.postgres.database.azure.com` | `private.postgres.database.azure.com`, `<server>.postgres.database.azure.com` |
| MySQL flexible server | `<server>.private.mysql.database.azure.com` | `private.mysql.database.azure.com` |

- When `--private-dns-zone` is omitted (system), AKS creates a zone per cluster in the node resource group.
- PostgreSQL and MySQL create a zone per server when VNet integration is chosen in the Azure portal or the CLI.
  When creating them with Terraform or Bicep, use names of the form above.
- Zones in users' subscriptions are linked to the hub VNet of their region by the policy `Deploy-Hub-Dns-Link-<short name>`
  (FR-NET-16). One assignment per hub. The name of the link is the name of the hub VNet.
  Fallback to the internet is enabled. The link is added a few minutes after the zone is created. Zones that existed before get it through the daily remediation.
- The hub on `free` has no part that resolves names, so linking does not make the names resolvable. It is kept in the same form as `production`
  (it costs nothing).
- Two zones with the same name cannot be linked to one VNet. If a zone is created in advance with the name of a server, the zone of a server
  created later cannot be linked to the hub (the remediation fails, and it shows as noncompliant).

### 6.2 Custom Private DNS zones

Zones with other names (such as `app.sales.internal`) are written in `private_dns_zones` of the landing zone definition and requested (FR-NET-17;
[ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md)).

| Item | Content |
|:--|:--|
| Location | `rg-<root_id>-dns-custom-<short name>` in the connectivity subscription. The connectivity stack creates it. The vending stack creates the zones |
| Links | All hub VNets (`hub-<short name>`) and the VNet of that vending (`<vending>-<short name>`). No auto-registration |
| Permissions of the people who use it | Owners and Contributors get `<root_id>-dns-records` (creating, changing and deleting A, AAAA, CNAME, MX, PTR, SRV and TXT records). Readers get Reader. Assigned per zone |
| Tags | `landing_zone` (the name of the vending). The ledger in the portal reads the owner from it |
| Deletion | Cannot be deleted by request. A platform administrator writes it in `config/destroy-allowlist.yaml`, then removes it from the definition. The records are deleted too |

Naming rules (checked by `alzkit validate`; the request form in the portal uses the same rules):

- Names must be under a suffix written in the platform setting `custom_dns_suffixes` (the default is `internal`). The suffix must be a domain the organization owns,
  or a name not used on the internet. If a zone with a name used on the internet is linked to the hub,
  that name can no longer be resolved from any VNet.
- Names that overlap other zones cannot be created. Not only the same name, but also names where one is under the other (`sales.internal` and
  `app.sales.internal`) count as overlapping. The other zones compared are the platform's zones for Private Link and the custom zones of other vendings.
- Names that contain `privatelink` cannot be created. They cannot be created for `sandbox` vendings (they are not connected to the hub).

Permissions are limited to inside the resource group of the location (chapter 4 of [DES-002](DES-002-control-plane.en.md)).

- In that resource group, vending has a role that creates zones and links (`<root_id>-vending-dns`), and permission to assign
  roles. It can assign only the record role and Reader (narrowed by conditions).
- These two are granted by the connectivity identity after it creates the resource group. The connectivity identity is Owner of this subscription, so
  this cannot be narrowed on the Azure side. The plan checks confirm that these two are all that is passed to vending.
- Links to hub VNets are created with `Microsoft.Network/virtualNetworks/join/action` of vending's role on the connectivity subscription
  (`<root_id>-vending-network`).

The cost is USD 0.10 to 0.50 per zone per month (the price per tier in chapter 11; charged to the connectivity subscription, and allocated as a platform cost).

## 7. Flow logs

VNet flow logs are taken on all VNets (hubs and vended spokes), regardless of the profile
([ADR-0041](../adr/ADR-0041-flow-logs.en.md)). NSG flow logs are retired on 2027-09-30 and can no longer be created, so they are not used.

| Thing | Name | Location | Stack that creates it |
|:--|:--|:--|:--|
| Destination storage | `st<root_id>fl<short name><6 characters>` | The operations log resource group (management subscription). One per region | `management` |
| Hub flow log | `fl-vnet-<root_id>-hub-<short name>` | `NetworkWatcher_<region>` in `NetworkWatcherRG` of the connectivity subscription | `connectivity` |
| Spoke flow log | `fl-vnet-<vending>-<short name>` | `NetworkWatcher_<region>` in `NetworkWatcherRG` of the vended subscription | `landing-zones` |

- The format is version 2 (JSON). The destination is storage in the same region as the VNet (an Azure constraint).
- The last 6 characters of the storage name are decided from the ID of the management subscription (storage names are globally unique).
- Azure creates Network Watcher automatically when a VNet is created. Right after creation it may not exist yet, so the operation is retried (chapter 12).
  Network Watcher and its resource group belong to Azure, so the platform neither creates nor deletes them.
- Records are deleted after 90 days. They are deleted by one lifecycle management rule of the storage; the retention setting of each flow log is not used.
- The spoke VNet itself is left to users, but the platform keeps owning its flow log. If deleted, it comes back in the next deployment.

### 7.1 Storage

It meets the storage guardrail (`Enforce-GR-Storage0`) except for one item.

| Setting | Value | Reason |
|:--|:--|:--|
| Public access | Disabled | Guardrail (Modify). Network Watcher writes as a trusted Azure service |
| Firewall exception | Trusted Azure services (`AzureServices`) | Without it, the storage cannot be specified as the destination (`StorageCannotBeReached`). The guardrail denies this exception, so only in the operations log resource group, that one policy is exempted (3.8 of [DES-003](DES-003-governance.en.md)) |
| Resource instance rules | Not declared by Terraform | "Sensitive data discovery" of Defender for Cloud adds a rule for its own scanner. The live specs confirm that the scanner is the only target ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)) |
| Shared keys | Forbidden | If Network Watcher cannot write with keys, it writes with tokens |
| Encryption | Infrastructure encryption on. Service keys are Microsoft-managed | Guardrail |
| Key expiry | 90 days | Guardrail. Keys are not used |
| Soft delete of containers | 7 days | Guardrail |
| Redundancy | LRS | They are records for investigation; losing them in a region outage does not stop the platform |

### 7.2 Traffic Analytics

The toggle `traffic_analytics` (enabled on `production`) analyzes flow logs with Traffic Analytics.

- Data is sent to the operations log workspace every 60 minutes (every 10 minutes costs 1.5 times as much).
- Azure creates a data collection rule and a data collection endpoint (names start with `NWTA-`; no tags) in the resource group of the workspace.
  They remain even when it is disabled (they cost nothing). When the platform is destroyed, they are deleted together with the resource group.
- Data cannot be ingested into a workspace inside a Network Security Perimeter. The platform does not enclose the operations log workspace in a Network Security Perimeter
  ([ADR-0043](../adr/ADR-0043-no-network-security-perimeter.en.md)).

## 8. Parts of production

Parts placed in the hub, only for `production`. Created by `stacks/connectivity/hub.tf`. Whether each is placed is decided by a toggle
(`toggles` in `config/profiles/*.yaml`) (FR-NET-12,
[ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md)).

```mermaid
flowchart LR
  subgraph HUB[Hub VNet /22]
    AFW[Azure Firewall<br>Zone redundant, DNS proxy]
    GW[ExpressRoute / VPN<br>Gateway]
    BAS[Bastion]
    RES[DNS Private Resolver<br>Inbound and outbound endpoints]
  end
  SP[corp spokes] -- Default route via AVNM routing configuration --> AFW
  SP -. DNS .-> AFW
  AFW -- Forward --> RES
  RES -- Forwarding rules --> ONP[On-premises DNS]
  ONP2[On-premises] --> GW -- Route table of GatewaySubnet --> AFW
  AFW --> INET[Internet]
  PDNS[Private DNS zones] -. Linked to the hub .- HUB
```

### 8.1 Hub subnets

Subnet ranges are cut out of the hub's range (/22) at fixed positions. Adding or removing parts does not move the ranges of other subnets.
Subnets for parts that are not placed are not created.

| Subnet | Size | Position (Japan East example) | Part |
|:--|:--|:--|:--|
| `AzureFirewallSubnet` | /26 | First (`10.10.0.0/26`) | Firewall |
| `AzureFirewallManagementSubnet` | /26 | Second (`10.10.0.64/26`) | Management NIC of the firewall |
| `GatewaySubnet` | /26 | Third (`10.10.0.128/26`) | Gateways |
| `AzureBastionSubnet` | /26 | Fourth (`10.10.0.192/26`) | Bastion |
| `snet-dns-in` | /28 | `10.10.1.0/28` | Inbound endpoint of DNS Private Resolver (delegated to `Microsoft.Network/dnsResolvers`) |
| `snet-dns-out` | /28 | `10.10.1.16/28` | Outbound endpoint of DNS Private Resolver (same as above) |

- Subnets are created as resources separate from the VNet. The VNet itself holds only the address allocation, and is not rewritten after creation
  (rewriting it would delete the child subnets. The association with the DDoS protection plan is done by a policy).
  Only the tags keep being written, through the tags API (`Microsoft.Resources/tags`), on the hub VNet and the GatewaySubnet
  route table (`hub_tags` in `stacks/connectivity/main.tf`). A change to the tags in the settings reaches them without rewriting the body.
- Subnet addresses are not taken from IPAM. A subnet that takes addresses from IPAM has its addresses in the multiple form (`addressPrefixes`),
  which cannot be used for gateways, firewalls and delegated subnets (a limitation in Learn). The hub's range itself is taken from IPAM, so it does not fall out of the ledger.
- The guardrail that denies subnets without a route table (`Deny-Subnet-Without-Udr` of `Enforce-GR-Network0`)
  applies on `free` too ([DES-003](DES-003-governance.en.md)). Hub subnets are for Azure services,
  and their routes are decided by the services and the platform, so the whole connectivity subscription is exempted (the `policy` stack; category "Mitigated").
  It is exempted before parts or regions are added, so neither adding parts with toggles nor adding a region gets hub subnets denied.
- The guardrail that denies subnets without an NSG (`Deny-Subnet-Without-NSG` of `Enforce-GR-Network0`) excludes only `GatewaySubnet`,
  the two firewall subnets, and `RouteServerSubnet`. No NSG is attached to those
  (if an NSG is attached to `GatewaySubnet`, the guardrail denies it, and Azure does not accept one for the firewall).
- `AzureBastionSubnet` gets an NSG (`nsg-<root_id>-bas-<short name>`) with the rules Bastion needs (as in the Microsoft documentation: it accepts only HTTPS from outside, and goes out to virtual machines
  only with SSH and RDP). The two subnets of DNS Private Resolver get an NSG with only the default rules
  (`nsg-<root_id>-dns-<short name>`). At first they were not attached, and they were denied in the live verification of production
  (2026-12-20). After the fix, this was confirmed with policy pre-evaluation.

### 8.2 Azure Firewall

| Item | Content |
|:--|:--|
| SKU | Toggle `firewall_sku` (`Standard`, `Premium`). Basic cannot be chosen because it has no DNS proxy |
| Changing the SKU | Switched in one run. The policy and the common rules for the new SKU are created first, the SKU and the policy of the firewall are switched in one update, and then the old policy is deleted. The rules of each landing zone are deleted together with the old policy, and the vending stack in the same run creates them again. In the meantime (up to about 35 minutes), the traffic those rules allow stops ([ADR-0049](../adr/ADR-0049-firewall-sku-change.en.md)) |
| Redundancy | Zones are not written. In regions with zones, Azure chooses the available zones and places it zone redundant (Microsoft documentation). If zones are written, it cannot be created in regions with capacity restrictions (in Japan East, writing zones 1 to 3 was rejected, 2026-12-20). Public IPs are placed in 1 to 3 in regions with zones |
| Private IP | The fifth address of `AzureFirewallSubnet` (the first 4 are reserved by Azure; `10.10.0.4` in the Japan East example). The vending stack derives it from the hub's range with the same formula, without reading the firewall (in the plan of a change that adds the firewall, the firewall does not exist yet). The connectivity stack checks that the IP of the created firewall is the same, and stops apply if it differs (right after creation Azure may not return the IP yet; in that case the next plan and the live specs check it) |
| Management NIC | Enabled (`AzureFirewallManagementSubnet`). It can be enabled only at creation, so it is attached from the start. Needed when the default route points to on-premises (forced tunneling) |
| Policy | One per region (`afwp-<root_id>-<short name>-<SKU in lowercase>`). All are created from the same definition (FR-NET-08). A policy of a higher SKU cannot be attached to a firewall of a lower SKU (Microsoft documentation), so the name carries the SKU and each SKU has its own policy |
| Threat intelligence | Deny (`Deny`) |
| IDPS | Only on `Premium`. Denies what it detects |
| DNS proxy | Enabled. If there is a DNS Private Resolver, queries go to its inbound endpoint. If not, to Azure default DNS |

Rules only allow. Traffic not written in the rules is denied by the firewall.

| Rule collection group | Priority | Where it is written | Who changes it |
|:--|:--|:--|:--|
| `rcg-<root_id>-common` (common rules) | 200 | `firewall_rules` in `config/settings.yaml` | Platform administrators |
| `rcg-lz-<vending>` (rules per vending) | 20000 | `firewall_rules` of the landing zone definition (a request to open ports) | Request (approved by a platform administrator) |

- The form of rules is the same for common rules and vending rules (`schemas/firewall-rules.schema.json`). There are two kinds: `application` (destination written by name;
  HTTP, HTTPS) and `network` (destination written by address or name; TCP, UDP, ICMP). The conversion into the Azure form is done by
  `modules/firewall-rules` (both rule collection groups use the same module).
- If the source of a common rule is not written, it is all spokes in that region (the vending pool).
- The source of a vending rule is only the VNet of that vending (it cannot be written). `inbound` (from on-premises and so on, to the VNet of that vending)
  has its source written, and no destination. The rule collection groups and IP groups of vendings are created by the vending stack (7.1 of [DES-006](DES-006-vending.en.md)).
- One policy can hold up to 90 rule collection groups. The common rules use one, so up to 89 vendings with rules per region.
  The validation of the settings checks this.
- Combinations of kinds and items (no addresses in `application`, `network` needs ports, and so on), how addresses and ports are written,
  and overlapping names are checked by the validation of the settings (`alzkit validate`). The request form in the portal uses the same rules.
- Only one of the policy and its rule collection groups can be changed at a time (rejected with "the parent policy is being updated"). The operation is retried (chapter 12).

The current common rules (`config/settings.yaml`) are only the 7 that any VM needs.

| Rule | For whom |
|:--|:--|
| `azure-monitor`, `guest-configuration`, `attestation`, `defender-for-endpoint` | The agents that the platform's policies and Defender for Servers put in VMs. Without them, the agents are installed but cannot report |
| `windows-update`, `windows-activation`, `time` | Windows updates, activation, time synchronization |

The storage names of `guest-configuration` (`oaasguestconfig…`) differ by region (Microsoft's documentation, "Network requirements for Machine Configuration").
The names written now are for Japan East and Japan West. When you use another region, add the names for that region.
The service tag `Storage` is not used, because it reaches everyone's storage accounts.

### 8.3 Routing

Traffic from `corp` spokes goes through the firewall (FR-NET-05). The AVNM routing configuration (`rtc-<root_id>`)
distributes a default route (`0.0.0.0/0` → the private IP of the firewall) to the `corp` groups.

- The route table used is the one already attached to the spoke subnet (`routeTableUsageMode` is `UseExisting`).
  If none is attached, AVNM creates one. Vending attaches a route table to the platform's subnets regardless of the profile
  (chapter 7 of [DES-006](DES-006-vending.en.md)). Even if users add routes to the route table that vending attached, the AVNM routes remain.
- If a user writes a route to the same destination (`0.0.0.0/0`), AVNM does not put its own route in that route table (AVNM behavior).
  Traffic would then bypass the firewall, so the user guide states that no route with destination `0.0.0.0/0` should be written in the vending route table.
- BGP routes are not propagated to spokes (`disableBgpRoutePropagation`). Traffic to on-premises also goes through the firewall.
- `online` spokes are not connected to the hub, so the routing configuration is not applied to them.
- So that AVNM can handle routing in the management group of its scope, `Routing` is included in the scope accesses (`networkManagerScopeAccesses`).
  It is included on both profiles (it costs nothing, and the AVNM itself does not need to change on each switch).

When there are gateways, traffic from on-premises to spokes also goes through the firewall (FR-NET-06).
For this reason, the gateways and the DNS Private Resolver are used only together with the firewall (the configuration validation rejects other combinations).
The route tables of the spokes do not propagate the routes the gateway learned, so without the firewall no route to on-premises comes from anywhere.
The hub is linked to the Private DNS zones only when there is a firewall, so the Resolver alone cannot let on-premises resolve the names in the Private DNS zones.
A route table (`rt-<root_id>-gateway-<short name>`) is attached to `GatewaySubnet`, and the vending stack adds routes to the firewall
with the exact prefix of each spoke. This stack owns only the route table, and does not rewrite the routes in it.

### 8.4 Gateways

| Part | Toggle | SKU (regions with zones / without zones) |
|:--|:--|:--|
| ExpressRoute gateway | `expressroute_gateway` | `ErGw1AZ` / `Standard` |
| VPN gateway | `vpn_gateway` | `VpnGw2AZ` / `VpnGw2` (route-based, generation 2, with BGP) |

- This stack creates everything up to the gateways. Connections (ExpressRoute circuits, on-premises devices) need the other side's information, so
  platform administrators create them ([OPS-003](../operations/OPS-003-operations.en.md)).
- Spokes use the hub gateways through the AVNM connectivity configuration.

### 8.5 Bastion

Toggles `bastion` and `bastion_sku`. One is placed in the hub, and it reaches the VMs of the `corp` spokes connected by peering.
On `Standard` or higher, connections can be made from local SSH and RDP tools (native client).

### 8.6 DNS Private Resolver

Toggle `dns_private_resolver`. Used for name resolution with on-premises, and as the target of queries from the DNS proxy of the firewall (FR-NET-11).

| Part | Content |
|:--|:--|
| Inbound endpoint (`in`) | Queried by on-premises and by the DNS proxy of the firewall |
| Outbound endpoint (`out`) | Sends names that match the forwarding rules to DNS servers on-premises and elsewhere |
| Forwarding rules | `dns_forwarding_rules` in `config/settings.yaml` (name, domain, DNS servers). The same rules are created in all regions |

The flow of name resolution (`production`): spoke → DNS proxy of the firewall → inbound endpoint → resolved in the order of the Private DNS zones linked to the hub,
the forwarding rules, and the internet.

### 8.7 Private DNS zone links

When there is a firewall, the zones for Private Link (chapter 6) are linked to all hub VNets (`hub-<short name>`,
with fallback to the internet enabled). Name resolution of spokes goes through the DNS proxy of the firewall, so
the zones are not linked to spokes (only VNets for AI workloads are linked, by vending; the table in chapter 6).

### 8.8 DDoS protection

Toggle `ddos_protection`.

| Value | Content |
|:--|:--|
| `none` | None |
| `ip` | DDoS IP Protection. Enabled per public IP of the hub |
| `network` | Creates one DDoS Network Protection plan. Association with VNets is done by policies (`Enable-DDoS-VNET` and `Enforce-GR-Network0`) |

### 8.9 Verification in the live environment

The parts of `production` are expensive (about USD 2,560 per month for the firewall alone, in 2 regions; chapter 11).
They are not placed in the live environment all the time, and were verified as follows.

- With a local plan (empty state, `production`), that the form of every part matches the Azure API definitions (azapi validation).
- With policy pre-evaluation, that the hub subnets and parts are not denied by the guardrails.
- The firewall policy and rule collection groups were created and deleted in the live environment, to check their form and the error when they are changed at the same time.
- The `production` configuration was placed in the live environment for a few hours (2026-12-20). The firewall, the DDoS protection plan and the other parts were created in the hubs,
  the sample application was checked end to end ([OPS-005](../operations/OPS-005-end-to-end-check.en.md)), and the platform was returned to `free` ([ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)).

In Japan East, new deployments of Azure Firewall that name zones are refused (Azure Firewall known issues; naming zones 1 to 3 was refused on 2026-12-20).
Without zones, the firewall can be created (8.2). Before switching to `production`, check that the regions in use have no limit on new deployments ([OPS-003](../operations/OPS-003-operations.en.md)).

## 9. Differences by profile

| Part | `free` | `production` |
|:--|:--|:--|
| AVNM, address pools, groups, connectivity configuration, deny rules | Placed | Placed |
| Hub VNet | Placed (no subnets) | Placed (subnets for the parts) |
| Private DNS zones | Placed (not linked to hubs) | Placed (linked to hubs) |
| Azure Firewall, routing configuration | Not placed | Placed |
| Bastion, DNS Private Resolver, gateways | Not placed | Depends on toggles |
| DDoS protection | None | Depends on toggles |
| VNet flow logs | Taken | Taken |
| Traffic Analytics | Off | On (depends on toggles) |

The live specs check that the connectivity subscription has none of the parts whose toggles are disabled.

## 10. Permissions

| Identity | Scope | Role | Use |
|:--|:--|:--|:--|
| connectivity | Connectivity subscription | Owner | Creating and deleting the resources of this stack, enabling "sensitive data discovery" of Defender for Cloud ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)), and passing permissions to vending at the place for custom Private DNS zones (6.2) |
| connectivity | Top-level management group (`alz`) | `alz-network-manager-scope` | Specifies this management group as the scope of AVNM |
| connectivity | Management and security subscriptions | `alz-log-destination` | Specifies the operations log and Sentinel workspaces as the destination of the activity log of the connectivity subscription |
| connectivity | Management subscription | `alz-flow-log-destination` | Specifies the storage in the operations log resource group as the destination of hub flow logs. When Traffic Analytics is enabled, creates its data collection rule and endpoint |
| connectivity | The vending identity | Reader | Reads its object ID, for the assignments in 6.2 above |

The parts of `production` can also be created with these permissions. The rule collection groups per vending and the routes of GatewaySubnet
are created by the vending identity ([DES-006](DES-006-vending.en.md)).

To specify a management group as the scope of AVNM, "write virtual networks" must be
allowed on that management group. The `bootstrap` stack creates a role with only this operation and grants it
(chapter 4 of [DES-002](DES-002-control-plane.en.md)).
The registration of `Microsoft.Network` on the top-level management group is done by seeding (with a person's permissions), not by a CI identity.

The kinds of resources that may be handled are written in `config/stacks.yaml`, and if the plan contains anything else, the check fails.
Deploying AVNM configurations (`commit`) passes the check as an operation on a declared kind.

## 11. Cost

What costs money on `free` (list prices of December 2026; check against the actual bill).

| Thing | Price | Estimate for this configuration |
|:--|:--|:--|
| Private DNS zones | USD 0.50 per zone per month for the first 25, USD 0.10 after that | About USD 17 per month for 70 zones |
| AVNM | USD 0.02 per hour per VNet with a deployed configuration (about USD 15 per month) | About USD 15 per month per spoke. Whether hubs without spokes are counted is to be checked on the bill |
| IPAM | USD 0.00027 per hour per IP address in use in VNets tied to the pools | About USD 0.2 per month per NIC |
| VNets, peering | VNets are free. Peering costs according to the amount of data transferred | Almost 0 |
| VNet flow logs | Free up to 5 GB per month per subscription. USD 0.50 per GB beyond that. Storage costs the storage price | The traffic of verification fits within the free grant |

While the platform is destroyed, nothing is charged.

What `production` adds (list prices in Japan East; checked with the Azure pricing API in December 2026). The toggle page
shows, for each toggle, what costs money (`x-cost`).

| Thing | Price | Estimate for 2 regions |
|:--|:--|:--|
| Azure Firewall | Standard USD 1.25 per hour per instance, Premium USD 1.75. USD 0.016 per GB of data processed | About USD 2,560 per month on Premium + data |
| VPN gateway (VpnGw2AZ) | USD 0.54 per hour per gateway | About USD 790 per month |
| ExpressRoute gateway (ErGw1AZ) | USD 0.361 per hour per gateway | About USD 530 per month (circuits are separate) |
| Bastion | Basic USD 0.19 per hour per host, Standard USD 0.29, Premium USD 0.45 | About USD 660 per month on Premium |
| DNS Private Resolver | A monthly price per inbound and outbound endpoint | 4 endpoints |
| DDoS protection | Network Protection USD 4.03 per hour per plan (about USD 2,940 per month). IP Protection USD 0.27 per hour per public IP | Depends on the number of parts |

## 12. Handling temporary errors

So that one apply runs to the end, errors that go away after waiting are retried.

| What happens | Handling |
|:--|:--|
| When pools with the same parent are created at the same time, one is rejected with "precondition failed" (412) | Retry the creation of the pool |
| Reading a DNS zone right after creation returns "not found" (404). Without a retry, the zone exists but is not in the state | Retry the creation of the zone |
| Deleting AVNM right after deleting a pool is rejected with "children remain" (409) | Retry the deletion of AVNM |
| A resource provider just registered, or a resource group just created, cannot be used yet | Retry |
| Changing the firewall policy and its rule collection groups at the same time is rejected with "the parent policy is being updated" | Retry |
| Creating subnets and parts of the same VNet at the same time is rejected with "another operation is in progress" | Order them as subnets, DNS Private Resolver, firewall, gateways, Bastion, and also retry |
| Right after a VNet is created, the Network Watcher that Azure creates automatically does not exist yet ("the parent resource does not exist") | Retry the creation of the flow log |

## 13. Tests

The live specs are in `tests/spec/test_connectivity.py`. The match between the list of zones and the policy is in `tests/spec/test_policy.py`.
What they check, and how it maps to the requirements, is in [chapter 9 of the requirements document](../requirements/REQ-001-requirements.en.md) (generated).
