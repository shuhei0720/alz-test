---
id: ADR-0015
title: Allocate the platform cost in proportion to each user's cost
status: approved
updated: 2026-12-18
source_hash: "585d26cbaf21"
---

# ADR-0015: Allocate the platform cost in proportion to each user's cost

## Context

The cost of the platform, such as the hub network, the log platform and the portal, is incurred for all users.
If users look only at the cost of their own subscription, it looks lower than what is actually being spent.

## Decision

- Each month, the total platform cost P is divided among the vended subscriptions in proportion to their cost.

  ```text
  Allocated amount for subscription i = P × (cost of i) ÷ (total cost of all vended subscriptions)
  ```

- P is the total actual cost of the platform subscriptions (those in the configuration) and the subscription for
  the always-on part.
  The cost of ingesting logs collected from users' subscriptions is also included in P.
  It is not divided separately by ingestion volume (to keep a single formula).
- In a month where the total cost of all subscriptions is 0, P is divided equally by the number of vended
  subscriptions.
  In a month with no vended subscriptions, nothing is allocated, and the screen shows "Not allocated".
- A subscription with a negative cost (a month where refunds or credits exceed the cost) is counted as 0.
- Amounts are rounded to the smallest unit of the currency. So that the rounded total equals P, one unit at a time
  is added in order of the largest remainder.
- During the month, the same calculation is made with the actual cost so far, and shown as "Estimate". The previous
  month is calculated in the same way with the previous month's actual cost.
- The results are not stored. They are calculated each time they are shown, from the copy of the costs read from
  Azure. The current month and the previous month can be viewed.
- The portal does the calculation. Users are shown the formula, the breakdown of P (by subscription and by
  service), and their own share.

## Reasons

- If we assume that users who use more also use more of the platform, making the allocation proportional to cost is
  the easiest to explain.
- Cost allocation rules in Cost Management are not used. Their percentages are fixed when they are created and do
  not change unless updated by hand.
  Making them proportional to each month's cost would mean recreating them every month, and creating them needs
  administrator permissions on the billing account.
- For subscriptions billed under a Microsoft Customer Agreement, costs cannot be queried per management group.
  The costs are totaled per subscription anyway, so calculating from that result is enough.

## Consequences

- For a few days after the month changes, the amount for the previous month can move slightly as Azure's totals
  catch up.
- Allocated amounts for months before the previous month cannot be viewed in the portal. Keeping the monthly amounts
  will be considered once scheduled notifications can run.
- The allocation is not reflected in invoices. Internal settlement is out of scope; the portal only goes as far as
  showing the allocated amounts.
- While usage is low, the amount allocated to each subscription is larger than its own usage.
- Even if a part of the platform is used only by certain users, its cost is allocated to everyone.
- The ingestion cost of users who send many logs is also allocated to everyone. To keep the difference from growing,
  the logs collected centrally are limited to the types needed for audit and security (detailed application logs
  are kept by users in their own workspaces).
