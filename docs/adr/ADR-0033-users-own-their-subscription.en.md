---
id: ADR-0033
title: Users are given Owner of the subscription, and what users create is not put in the state
status: approved
updated: 2026-12-29
source_hash: "a0d46b659606"
---

# ADR-0033: Users are given Owner of the subscription, and what users create is not put in the state

## Context

We decide how much permission to give users in vended subscriptions.
Given Owner, users can do the following.

- Assign roles themselves. Assignments can be made without going through a request.
- Delete the VNet that the platform created.
- Remove the roles of the identity for vending (vending).

There is also an option to restrict this: add to Contributor a "role that can only assign roles", limited to the roles that can be given,
and protect what the platform created with a policy that denies deletion.

## Decision

- Users (the group of people responsible) are given Owner of the subscription.
  In `access` of the landing zone definition, Owner, Contributor or Reader can be chosen.
- Only what the platform created is put in the state.

| Category | Target | When a user changes it |
|:--|:--|:--|
| Kept managed by the platform | Placement in the management group, the role assignments written in the definition, budgets, Defender for Cloud, sending the activity log, service health notifications, membership in network groups, Private DNS zone links, the size, DNS servers and tags of the VNet, the route table attached to the platform's subnets | The daily run puts it back as defined. To change it, make a request |
| Created only at first and handed over | VNet, subnets, NSG (except what is in the row above) | Not put back. Users add subnets and NSG rules |
| The user's | Resources that users create, role assignments that users added | The platform does not touch them. Not put in the state |

- The boundaries that users cannot cross are decided by policies assigned to management groups. They are not narrowed by permissions.

## Reasons

- To make it self-service. If every grant of permissions needed a request, users would wait, and approvals by platform administrators would increase (NFR-OPS-07).
- A subscription is the unit left to users. Users decide what happens inside it, and the rules are enforced by policies.
- Policies are on management groups, and the Owner of a subscription cannot change them.
  Creating an exemption needs a permission on the assignment itself (`exempt/action`).
- If users' resources were put in the state, every change by a user would become a difference from the platform. The platform looks only at what it created.

## Consequences

- Users can grant permissions without going through a request. Who was given what cannot be known without looking at the Azure role assignments.
- Users can delete the VNet that the platform created. If deleted, it is recreated on the next run, but the addresses may change.
- Users can remove Owner from the identity for vending. If removed, the run of that vending fails, and an issue reports it.
- Users can create exemptions themselves for assignments they placed on their own subscription (including those that Defender for Cloud places automatically).
  They cannot create exemptions from the policies of the platform (assignments on management groups).

## What we confirmed

- That "the Owner of a subscription cannot create exemptions from management group policies" was confirmed in the live environment (2026-12-18).
  With an identity that only has Owner of a vended subscription, trying to create an exemption targeting a management group assignment
  is rejected with `LinkedAuthorizationFailed` (no `exempt/action` on the assignment).
- Exemptions are written in the landing zone definition and requested (3.8 of [DES-003](../design/DES-003-governance.en.md)).
  For each vending, the live specs check that the people who use it have no role on the management group other than Reader.
