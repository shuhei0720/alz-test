---
id: ADR-0018
title: Choose the cheaper method when it meets the same requirements
status: approved
updated: 2026-12-29
source_hash: "b280eded80f0"
---

# ADR-0018: Choose the cheaper method when it meets the same requirements

## Context

The platform and the portal keep costing money whether they are used a lot or a little.
In an environment used for learning and verification, the time it is not used is longer.

## Decision

Rules for choosing a method:

- When more than one method meets the same requirements, choose the cheaper one.
- Prefer methods whose billing stops while they are not used (pay-as-you-go, scaling to 0, free tiers).
- Make parts with fixed costs into toggles, and turn them off in `free`.
- `production` has every part, with higher SKUs (except log replication to another region and automatic backup of virtual machines,
  which cannot be used together with other features). Whether a part exists and its SKU are toggles, so
  to lower the cost, choose again item by item.

Following these rules, we decide as follows.

| Target | Decision |
|:--|:--|
| Portal | Use no parts with fixed costs. Use the Azure Container Apps consumption plan, which scales to 0 when there is no access. Scheduled processing runs as jobs |
| Portal data | Keep it in pay-as-you-go storage. Use no always-running database |
| Log ingestion | Collect the activity log (free to ingest) from all subscriptions. For resource diagnostic logs, only the audit categories are the default. Even in `production`, not everything goes into analytics tables. Logs kept only for retention go to a place with cheaper ingestion |
| Log retention | Analytics retention is 30 days (the range included in the ingestion price). Only for tables that need long-term retention, the total retention period is extended |
| Log volume | Keep the ingestion volume down by the kinds of logs collected. No daily ingestion cap is set (when it is reached, the rest of that day's logs are lost). Cost increases are noticed through budget notifications |
| Detailed monitoring | Detailed VM monitoring, Traffic Analytics, and Microsoft Sentinel are toggles. Off in `free` |
| Defender for Cloud | The free basic features are used everywhere. Of the paid plans, `free` turns on by default only the ones that are needed (Resource Manager and Key Vault); the others are turned on only in the subscriptions that need them ([ADR-0016](ADR-0016-defender-for-cloud.en.md)) |
| Network | `free` has no Azure Firewall, Bastion, gateways, or DDoS protection |
| Budgets | Set budgets on the platform subscriptions and the always-on part's subscription, and notify when spending is expected to go over |

## Reasons

- So that, in a learning and verification environment, we do not keep paying for the time it is not used.
- Most of the cost comes from always-running parts and from logs, whose cost grows with their volume. Keeping these two down first is what works.

## Consequences

- A portal scaled to 0 takes 10 to 20 seconds to start on the first access.
- With only the audit categories, the detailed logs needed to investigate a failure may not be kept. Add them one by one to the resources that need them.
- `free` has no traffic inspection, no jump host, and no on-premises connection. It cannot replace production.
