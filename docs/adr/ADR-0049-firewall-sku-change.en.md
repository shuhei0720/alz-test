---
id: ADR-0049
title: Change the firewall SKU by creating the policy again
status: approved
updated: 2026-12-22
source_hash: "2bf73151cbce"
---

# ADR-0049: Change the firewall SKU by creating the policy again

## Context

The Azure Firewall SKU (`Standard`, `Premium`) is chosen with the toggle `firewall_sku` (8.2 of [DES-005](../design/DES-005-network.en.md)).
Until now, the name of the policy was the same whatever the SKU (`afwp-<root_id>-<short name>`), and changing the SKU updated the SKU of the same policy and of the firewall, each on its own.

- A policy made for a higher SKU cannot be attached to a firewall of a lower SKU (Microsoft documentation).
- The firewall refers to the policy, so Terraform updates the policy first. Raising `Standard` to `Premium` leaves a
  `Premium` policy attached to a `Standard` firewall, which is refused.
- Under the policy there are the common rules (made by the connectivity stack) and the rules of each landing zone (made by the vending stack).
  The pipeline runs the vending stack after the connectivity stack ([DES-002](../design/DES-002-control-plane.en.md)).

## Decision

- The name of the policy carries the SKU (`afwp-<root_id>-<short name>-<SKU in lowercase>`). Both `alzkit.naming` and `modules/config` make the name with the same expression.
- Changing the SKU changes the name, and Terraform creates the policy again. The policy and the common rules are created first, and the old ones are deleted after (`create_before_destroy`). One run goes in this order.
  1. Connectivity stack: create the policy of the new SKU and the common rules in it
  2. Connectivity stack: switch the SKU and the policy of the firewall in one update
  3. Connectivity stack: delete the old common rules and the old policy. The rules of each landing zone are deleted together with the old policy
  4. Vending stack: create the rules of each landing zone in the new policy (the old ones in the state drop out on refresh as gone)
- The rules of each landing zone do not work from 2 to 4 (up to about 35 minutes). This is written on the
  composition screen (the description in `schemas/toggles.schema.json`) and in the documents (8.2 of [DES-005](../design/DES-005-network.en.md), "Apply changes" in [OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md)).
- The destroy guard (the plan check) stops the deletion of the firewall, but not the recreation of the policy and the rule collection groups. Switching the SKU is an update of the firewall, not a deletion.

## Checks in the live environment

| Date | What was checked | Result |
|:--|:--|:--|
| 2026-12-21 | Create two rule collection groups in a policy (`Standard`) not attached to a firewall, and delete the policy | Deleted without refusal. The groups were deleted with it |
| 2026-12-22 | Turn the firewall on (`Standard`, two hubs, one landing zone) | The policies were created in 12 to 13 seconds, and the firewalls in 7 min 27 s and 9 min 6 s |
| 2026-12-22 | `Standard` → `Premium` (same setup) | The firewalls were not recreated. The SKU and the policy were switched in one update (20 min 51 s and 20 min 53 s). The old policies were deleted without refusal. The vending stack in the same run created the rules of the landing zone in the new policy (4 min 13 s) |
| 2026-12-22 | `Premium` → `Standard` (same setup) | Going down went through the same way. The update of the firewalls took 19 min 9 s and 19 min 11 s, and creating the rules of the landing zone took 3 min 7 s |
| 2026-12-22 | Turn the firewall off (same setup) | The rules of the landing zone were detached first ([ADR-0047](ADR-0047-detach-before-removal.en.md), 2 min 33 s), then the firewalls (8 min 5 s and 9 min 48 s), the public IP addresses and the policies were deleted in this order. Nothing was left |

The time the rules of the landing zone were missing from the new policy, counted from the start of the update of the firewall, was 32 min 37 s going up and 29 min 53 s going down.

| Part | Time |
|:--|:--|
| Update of the firewall (2 in the decision) | 19 to 21 minutes |
| The rest of the connectivity stack, the policy and team stacks, and the plan of the vending stack | About 7 minutes |
| Creating the rules of each landing zone (4 in the decision) | 3 to 4 minutes |

- When during the update the firewall starts to use the new policy cannot be seen from outside Azure. So the time was counted the long way (from the start of the update). If the switch happens at the end of the update, the traffic stops for 10 to 12 minutes.
- The Microsoft documentation says a SKU change "typically completes within a few minutes", but it took about 20 minutes on real resources. When this decision was written, the time was estimated as "a few minutes to about 20 minutes". It was corrected to "up to about 35 minutes" to match the measurement.

## Options considered

| Option | What it is | Why it was not chosen |
|:--|:--|:--|
| Change the SKU of the same policy (until now) | Update the policy and the firewall, each on its own | Refused when raising the SKU |
| Create the rules of each landing zone also in the new policy before the switch | Put the same rules in the old and new policies, then switch. Nothing stops | The vending stack runs after the connectivity stack, so the change has to be split into two runs, with the state in between held in the settings. More steps and more state |
| Destroy and deploy the platform again to change the SKU | Change it by rebuilding | All traffic stops, and it takes long |

## Consequences

- In a run that changes the SKU, the traffic allowed by the rules of each landing zone stops for up to about 35 minutes. The traffic allowed by the common rules does not stop.
- The first apply after this change creates the existing policy (whose name has no SKU) again. As when the SKU changes, the rules of each landing zone stop for a while.
