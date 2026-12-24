---
id: ADR-0047
title: Before removing costly parts, the side that uses them lets go first
status: approved
updated: 2026-12-20
source_hash: "a426bcad9114"
---

# ADR-0047: Before removing costly parts, the side that uses them lets go first

## Context

Parts are created in the order connectivity stacks (hubs) → policy stack → vending stack. Later ones use earlier ones.
The pipeline always runs in this order ([DES-002](../design/DES-002-control-plane.en.md)).

When going back from `production` to `free` (when parts are turned off with toggles), the deletion order is reversed.
Unless the side that uses a part lets go first, Azure refuses to delete it. The plan of the first PR that tried to go back, and the checks after it, revealed the following.

| Part | What uses it | Stack that created it | Why deletion is refused |
|:--|:--|:--|:--|
| DDoS protection plan | The association of hub and vended VNets | Attached by a policy (Modify) | It cannot be deleted while VNets are associated (Microsoft documentation). Even if they are removed, the policy attaches them again |
| DNS Private Resolver forwarding ruleset | Links of VNets for AI workloads | Vending | It cannot be deleted while links exist (the deletion order is links → ruleset → endpoints → Resolver) |
| Firewall policy | Per-vending rule collection groups (`rcg-lz-*`) | Vending | They are children of the policy. What the vending stack would delete later is deleted first |
| ExpressRoute and VPN gateways | "Use remote gateways" on spoke peerings | Connectivity (AVNM connectivity configuration) | They sometimes cannot be deleted while peerings use them (Microsoft Q&A). Even within the connectivity stack, Terraform does not decide the order between redeploying the configuration and deleting the gateways |
| What the assignments removed by toggles (AMBA, VM Insights, and so on) create | Policies (DeployIfNotExists) create them every time a resource is created or updated | Policy | Deletion is not refused, but the assignments remain until the policy stack (after the management and connectivity stacks). In the meantime, they recreate what was cleaned up. In the first run that went back, while the connectivity stack was deleting parts, the policy recreated the AMBA alerts that the management stack had deleted |

Other parts (routes in route tables, IP groups, where DNS servers point, and so on) are deleted together with their parent, or do not block deletion.

Each identity that makes changes can write only within the scope of its own stack (chapter 4 of [DES-002](../design/DES-002-control-plane.en.md)).
The identity of the connectivity stacks has no permission to change policy assignments or the inside of vended subscriptions.
The identities that make changes trust only the jobs of `terraform.yaml` on `main` ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).

## Decision

- Before the apply of the management and connectivity stacks, the side that uses the parts lets go (`uv run alzkit detach <side>`). Each side does this with the identity that created those resources.
  This is added as jobs in the calls to the management and connectivity stacks in `terraform.yaml`
  1. `policy` (governance; the same identity as the policy stack; before the management stack and before the connectivity stacks):
     The assignments removed by toggles (those in `gated_assignments` of `config/policy.yaml` whose item is off) are
     set to not enforced (the policy stack later deletes them along with the assignments). The effect of the assignments that associate VNets with the plan is stopped.
     The single DDoS policy in `Enforce-GR-Network0` is set to `Disabled`, and the plan ID is emptied (the same value the policy stack writes later).
     `Enable-DDoS-VNET` is set to not enforced (the policy stack later deletes it along with the assignment).
     Role assignments scoped to the plan (the permission for the remediation identity to join the plan) are deleted
  2. `landing-zones` (vending; before the connectivity stacks): Vended VNets are removed from the plan. Ruleset links other than those of hubs, and
     `rcg-lz-*`, are deleted
  3. `connectivity` (connectivity; in the apply job, right before apply): When gateways are removed, a connectivity configuration in which spokes do not use the hub
     gateways (`useHubGateway` set to `False`; the same value the connectivity stack writes later) is deployed, and
     it waits until the deployment has finished in all regions. Hub VNets are removed from the plan. Removing the plan is also done when the platform is destroyed
     (deleting the hub VNets and the plan at the same time can make the deletion of the plan be refused). When the platform is destroyed,
     the policy assignments and the hub exemptions have been deleted shortly before. Until the deletion reaches all of Azure, a deny policy
     can refuse the update of the hub VNets, so a refusal is retried at intervals
- What to let go of is decided by the toggles and the actual state in Azure. When there are no parts to remove (normally), nothing is done. Running it any number of times gives the same result
- The plan job (read-only identity) shows what will be let go of (`--dry-run`). If there is nothing, the jobs that let go do not run.
  A PR also shows what will be let go of
- Until a policy change has spread through Azure, a VNet that is removed is attached again. It retries every minute for up to 30 minutes until it stays removed
- What was let go of is removed from the state as no longer existing by the Terraform of the stacks that run later (refresh)
- What the policies created between stopping enforcement and the change spreading (AMBA alerts) is looked for and deleted every time by the apply job of management
  ([ADR-0044](ADR-0044-amba.en.md)). It is gone in the next run

## Verification in the live environment

On 2026-12-20, we went back from `production` to `free` (2 runs on main).

| Stage | Result |
|:--|:--|
| Showing what will be let go of (plan job) | Policy 8, vending 4, connectivity 3 (1 deployment of the configuration in which spokes do not use the gateways, 2 hub VNets) |
| `policy` | About 30 seconds. Stopped the DDoS Modify and deleted 4 role assignments scoped to the plan |
| `landing-zones` | About 4 minutes. `rcg-lz-sales-portal`, the ruleset links, and 2 vended VNets. The VNets were attached again until the policy change had spread, and the retries removed them |
| `connectivity` | The deployment of the connectivity configuration spread to all regions in about 1 minute, and the hub VNets were removed from the plan |
| Apply of the connectivity stacks | Deleted 222 resources (DDoS protection plan, Firewall and its policy, Bastion, gateways, DNS Private Resolver and rulesets, public IPs, and so on). None was refused |
| Apply of the management stack (2nd run) | After stopping enforcement of the 31 assignments being removed, deleted 15 AMBA alerts. They were not recreated |
| Apply of the policy stack | Deleted 140 resources (33 assignments, 102 role assignments, and so on) |
| Apply of the vending stack | Set the Defender plans that only production uses back to Free, deleted the resource group for AMBA notifications, and added 70 Private DNS zone links (to move DNS from the firewall back to the Azure default) |

Counting again after going back, none of the costly parts (DDoS protection plan, Firewall, Bastion, gateways, DNS Private Resolver, public IPs, Sentinel, AMBA alerts) remained.

What we found and what we fixed:

- The assignments removed by toggles (AMBA) recreated the deleted alerts (the last row of the table in Context). A step that sets the assignments to not enforced was added to `policy`
- Setting a Defender plan back to Free is sometimes refused temporarily (`has no access to act on behalf of the subscription`).
  The plan is set to Free. A retry succeeds, so it was added to what is retried (`modules/subscription-settings/defender.tf`, [ADR-0016](ADR-0016-defender-for-cloud.en.md))
- In a vended subscription, a route table created by AVNM (`AVNM_Managed_…`) remained, attached to no subnet and still holding a route to the deleted firewall.
  AVNM created it when we switched to production, and it was left behind after the subnets were moved to the platform route table
  (that defect was fixed; vended subnets get the platform route table from the start). It was deleted by hand, and the vending
  live spec checks that none remain. The routes AVNM added to the platform route table were deleted by AVNM when the routing configuration was removed
- In the remediation after the policy apply, a GET waiting for evaluation to complete failed with a connection reset (`Connection reset by peer`).
  Rerunning the failed job succeeded. Reads and PUT/DELETE are now retried when the connection is cut too (`src/alzkit/arm.py`)
- After switching back, the plans for the 4 flow logs kept showing a Traffic Analytics interval diff (0 → none). Once it has been enabled,
  Azure returns 0 even when no interval is sent. Now 0 is sent while it is disabled (`stacks/*/flow-logs.tf`)

## Alternatives considered

| Alternative | Why it was not chosen |
|:--|:--|
| Reverse the stage order only when going back (policy → vending → connectivity) | The pipeline would need to tell the direction of creating from the direction of removing. It cannot handle a change in which the directions mix per part (adding one and removing another) |
| The connectivity stack keeps the plan while it is in use and deletes it in the next run | It costs money until the next run (up to 1 day). It goes against "finishes in a single apply" (NFR-OPS-01) |
| Hold the VNet association in Terraform instead of a policy | The vending stack runs after the connectivity stacks, so the ordering problem remains. VNets that users create could no longer be protected |
| Add permission to write vended VNets and policy assignments to the identity of the connectivity stacks | It breaks how identities are split (least privilege per stack). It might even need permission to join things that users' subnets reference (such as NAT gateways) |

## Consequences

- While going back (from letting go until the vending stack applies the free configuration), the internet egress of vended subscriptions and
  name resolution that uses the firewall's DNS proxy stop. This is a change that deletes the firewall, so the stop cannot be avoided.
  To keep it short, letting go happens right before the apply of the connectivity stacks
- Every apply of the connectivity stacks adds a few reads to the plan job (a few seconds)
