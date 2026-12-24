---
id: ADR-0046
title: Let IPAM choose subnet ranges, and let vended VNets be enlarged through a request
status: approved
updated: 2026-12-21
source_hash: "1adbebf62acf"
---

# ADR-0046: Let IPAM choose subnet ranges, and let vended VNets be enlarged through a request

## Context

The size of a vended VNet could not be changed after it was created ([DES-006](../design/DES-006-vending.en.md) chapter 2).
Users who ran out of addresses could only ask a platform administrator, which added operational work.

The subnets the platform creates were carved out in order from the start of the VNet range (Terraform's `cidrsubnets`). This way of carving
assumes the VNet has one range and its start does not change. There was also a rule that new subnets are added at the end of the list.

What was checked in the live environment (a test AVNM and pool were created in the always-on part's subscription and deleted after the checks, 2026-12-20).

| What was checked | Result |
|:--|:--|
| Increase the number of addresses of a VNet's IPAM allocation (16 → 32, the neighboring range is free) | It grew in place (/28 → /27) |
| The same, 32 → 64 (the neighboring range is used by another VNet, with subnets) | The original /27 was kept and a separate /27 was added (two ranges; the subnets stayed as they were) |
| Give a VNet two allocations from the same pool | Denied with `CannotHaveDuplicatePoolIds` |
| Write on a subnet an allocation from the same pool as the VNet (only the number of addresses) | Azure chooses a range from the free space in the VNet. In a VNet with two ranges, subnets go into both the added range and the free space of the original range |
| When there is a subnet whose range was set by hand | Free space is chosen so that they do not overlap |
| The total number of addresses of the IPAM subnets exceeds that of the VNet | Denied with `SubnetNumberOfIpAddressesLargerThanVnet` |
| A VNet with a number of addresses that is not a power of 2 (100) | It became /25 (128 addresses) |

## Decision

- The platform does not calculate ranges for the subnets it creates. They are written as allocations from the same pool as the VNet, with only the size, and Azure chooses the range.
  Order no longer matters, and the rule "add at the end" is removed. Whether they fit is checked with the total of the sizes
- The size of a VNet (`networks.<region>.size`) can be enlarged through a request. It cannot be reduced (the portal request prevents it)
- Enlarging is done by the update of the VNet itself (`azapi_update_resource.network`), which rewrites the number of addresses of the allocation. The DNS servers are held by the same update.
  The ranges (`addressPrefixes`) are sent empty (so that the read-only allocated ranges are not written back and denied by policy; the same method verified for DNS servers)
- When enlarged, the VNet range either grows while staying one range, or becomes two or more. Everything that uses the ranges uses all of them
  - IP groups (the sources and destinations of firewall rules) include all the ranges
  - The GatewaySubnet routes split the ranges into blocks of the size at the time of vending and write one route each.
    The size at the time of vending is remembered by `terraform_data.network_unit` (it changes only when recreated)
- The ranges after enlarging are read from the result of the update. Routes and IP groups get the enlarged ranges in the same apply
- In the apply, the VNet is enlarged first, and then the subnets are created (if a subnet that goes into the added part is created first, IPAM denies it; verified in the live environment)
- After enlarging, the hub-side peering is synced (`azapi_update_resource.hub_peering_sync`, written back with `syncRemoteAddressSpace=true`).
  AVNM does not sync hub-and-spoke peerings (it syncs automatically only for mesh; the AVNM FAQ on Microsoft Learn). Without the sync,
  the hub-side peering keeps the range before enlarging (`LocalNotInSync`), and the hub (firewall, gateway, on-premises) cannot reach
  the added part. Only `corp` VNets enlarged since vending are synced. AVNM decides the name of the peering, so it is found among the
  peerings of the hub VNet as the one whose remote is that VNet. It is recreated and synced again each time the VNet is enlarged.
  When there is no peering yet (right after moving an enlarged `online` VNet to `corp`, for example), it is skipped instead of
  stopping the apply. The peering AVNM creates later is created with the enlarged range

### Why routes are split into blocks

Route keys must be known at plan time (`for_each`). How many ranges there are after enlarging is decided by Azure,
so it is not known at plan time. Splitting by blocks of the size at the time of vending makes the number depend only on the size in the definition
(vended as /24 and enlarged to /22 gives 4). Azure either adds the extra part as ranges aligned to the original size or grows in place,
so the ranges can always be split into these blocks (if they cannot, a precondition on the routes stops the apply).

The block routes are as long as or longer than the peering routes (one per VNet range), so the routes in the route table win.
Traffic from on-premises also goes through the firewall to the enlarged ranges. From the firewall onward, it arrives over the peering routes
(after the peering is synced; until then, the hub has no route to the added part).

## Alternatives not chosen

| Option | Why it was not chosen |
|:--|:--|
| Keep carving subnets, and let users use the enlarged range | Subnets created by the platform would not go into the enlarged range. Adding subnets is the purpose of most enlargements |
| Enlarge only when the neighboring range is free (keep one range) | Pools are allocated packed from the start, so the neighbor is usually in use. It could hardly ever be enlarged |
| Add the extra part as a second allocation | Azure denies it (`CannotHaveDuplicatePoolIds`) |
| Write a route per range | The number of ranges is known only after the apply, so it cannot be a `for_each` key. Routes would be missing until the next apply |
| Write the GatewaySubnet routes with the AVNM routing configuration | The destination can only be a range or a service tag. It does not follow changes to the VNet ranges (Microsoft Learn, UDR management in AVNM) |

## Consequences

- The GatewaySubnet routes of an enlarged VNet increase by the number of blocks (16 for /24 → /20). The limit for a route table is 400
- It cannot be reduced. To give back unused ranges, recreate it as a different VNet (work for a platform administrator)
- The subnet ranges are not determined by the definition. The actual ranges are shown on the IP address screen of the portal or in Azure
- Existing subnets (created by calculating ranges) stay as they are. They are not recreated
- When the pool is fragmented and Azure adds a range smaller than a block, a precondition on the routes stops the apply. A platform administrator checks the ranges and fixes it
- The vending identity can read and write the peerings of the connectivity subscription (needed for the sync; `vending_network` in bootstrap).
  This permission could also change the settings of other hub peerings. The vending identity only syncs the peerings of enlarged VNets,
  and writes the settings back as it read them
- If a VNet is enlarged right after vending, AVNM may not have created the peering yet. Then the sync is skipped and done in the next run (the peering AVNM creates later is created with the enlarged range). The live spec confirms the peering is in sync
- The first apply that brings an existing VNet under this mechanism does not enlarge it. The first apply remembers the size at the time of vending
  (`terraform_data.network_unit`) as the size in the definition at that point. If it is enlarged in the same apply, the enlarged size is remembered,
  and when Azure adds a separate range, the route blocks do not match. For sales-portal, a pull request that changed only a comment in the definition was used to remember the size first, and then it was enlarged

## Live verification (2026-12-20, production)

The japaneast VNet of sales-portal was enlarged from /24 to /23, and a /24 subnet (`snet-batch`) was added.

| What was checked | Result |
|:--|:--|
| VNet range | The neighboring range was free, so it grew in place (`10.10.128.0/24` → `10.10.128.0/23`) |
| Added subnet | It went into the enlarged part (`10.10.129.0/24`). The two existing subnets stayed as they were |
| GatewaySubnet routes | `sales-portal-jpe` (`10.10.128.0/24`) and `sales-portal-jpe-1` (`10.10.129.0/24`). Both point to the firewall |
| Order in the apply | At first, the subnet was created before the VNet update, and IPAM denied it (`CannotCompletePrefixAssignmentForSubnet`). It was fixed to create it after enlarging the VNet |
| Live spec | Passed (the ranges match the IPAM allocation, the subnets do not overlap within the ranges, the routes cover all the ranges) |

## Live verification (2026-12-21, free)

Through a portal request (261221-df34), the japaneast VNet of sales-portal was enlarged from /23 to /22, and a /24 subnet (`snet-test`) was added.

| What was checked | Result |
|:--|:--|
| VNet range | It grew in place (`10.10.248.0/23` → `10.10.248.0/22`). The added subnet is `10.10.250.0/24` |
| Peering (the sync was not in place yet) | The hub side stayed `LocalNotInSync` and the spoke side `RemoteNotInSync`, unchanged after 7 minutes. The effective range on the hub side stayed /23. The check on 2026-12-20 did not look at this |
| Syncing the hub-side peering (`az network vnet peering sync`) | Both sides became `FullyInSync`. The effective range on the hub side became /22. The other settings (such as allowing forwarded traffic) stayed as they were |
| The same sync with Terraform (`azapi_update_resource`, `syncRemoteAddressSpace=true`) | The write-back went through, the settings did not change, and the next plan had no changes |
