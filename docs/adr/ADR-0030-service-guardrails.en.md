---
id: ADR-0030
title: Enforce the service guardrails in both profiles
status: approved
updated: 2026-12-19
source_hash: "5be1cd9a44b7"
---

# ADR-0030: Enforce the service guardrails in both profiles

## Context

Of its 80 assignments, the ALZ library ships 28 with a setting that only records violations instead of denying them
(DoNotEnforce).
These are the service guardrails (the 26 `Enforce-GR-*` assignments, `Enforce-Encrypt-CMK0` and
`Enforce-Subnet-Private`), assigned to `platform` and `landingzones`. With the library defaults, these 28 stop
nothing.

They contain about 140 deny policies and about 60 automatic remediation policies. When they are enforced, users have
to use the following.

| Guardrail | What enforcement requires |
|:--|:--|
| `Enforce-Encrypt-CMK0` | Customer-managed keys for storage, virtual machine disks, databases and so on |
| `Enforce-GR-Storage0` | Shared keys disabled, network restrictions, double encryption |
| `Enforce-GR-Compute0` | Encryption at host, double encryption of disks |
| `Enforce-GR-AppServices0` | SKUs that support Private Link, traffic through the VNet |
| `Enforce-GR-ContApps0` | Environments placed inside a VNet |
| `Enforce-GR-Network0` | Route tables on subnets, private endpoints instead of service endpoints |

The remaining 52 are in effect with the library defaults. Exposed management ports, subnets without an NSG, IP
forwarding, unencrypted traffic, classic resources, Key Vault basics (`Enforce-GR-KeyVault`), and exposing internal
PaaS to the public (`Deny-Public-Endpoints` on `corp`) are among them.

At first, `free` only recorded violations. We thought that forcing users to use customer-managed keys and private
endpoints did not fit the policy of `free`, which is to keep costs down.

## Decision

- The only difference between `free` and `production` is the items that cost money (NFR-CST-07).
  Policies themselves cost nothing, so the 28 are enforced in both profiles.

| Profile | `guardrails_enforced` | Behavior |
|:--|:--|:--|
| `free` | `true` | Deny. For something that must be allowed, request an exemption |
| `production` | `true` | Same |

- The toggle `guardrails_enforced` is kept, so that when this is introduced into an environment that already has
  resources, it can start from the library defaults (record only). Add a profile file and set it to `false`.
- When it is on, every assignment that the library sets to DoNotEnforce is enforced. No list of names is kept.
  Assignments added by a library update show up in the plan.
- "Associate VNets with a DDoS protection plan" (one policy in `Enforce-GR-Network0`) is turned on only when there is
  a plan, regardless of `guardrails_enforced`. It depends on whether the costly part exists.
- "Attach a route table to subnets" (another policy in the same assignment) is turned on even without a firewall.
  At first it was turned on only when there was a firewall, because without one there is nowhere to route traffic to.
  Vending creates a route table and attaches it to subnets even without a firewall, so `free` can meet it too.
  This was revised for that reason (2026-12-20).

## Reasons

- `free` is a configuration for trying the same rules as `production` without the costly parts.
  If the rules differ, something that worked on `free` is denied on `production`. Testing would mean less.
- Guardrails that do not deny are not followed. With recording only, violations are fixed only after they have piled
  up.
- The cost increase is on the side of the resources users create; the platform cost does not change.
  For something that must be allowed, there is a way out: an exemption.
- The resources the platform creates violate none of the 28 (checked against the live compliance state on
  2026-12-18).
  The same is true of the VNets, subnets and NSGs created by vending.

## Consequences

- Even on `free`, users have to use customer-managed keys and private endpoints, or request an exemption.
  The cost of users' resources is higher than with recording only.
- For something that must be allowed, write an exemption in the landing zone definition and request it. It may or
  may not have an expiry date
  ([DES-003](../design/DES-003-governance.en.md), 3.8).
- When enforced, the automatic remediations among the 28 (about 60 policies) also act on resources that are created
  or changed.
  The settings of users' resources can be rewritten when they are created (for example, public access disabled).
- Subnets of vended VNets need a route table, even in a configuration without a firewall (vending attaches it).
  Enforcement in a configuration with the `production` parts (firewall, DDoS protection plan) was verified live on
  2026-12-20 ([DES-003](../design/DES-003-governance.en.md), 3.6).
- If the library starts shipping assignments other than the guardrails as DoNotEnforce, they are enforced too.
  This is checked in the plan of the pull request that updates the library.
