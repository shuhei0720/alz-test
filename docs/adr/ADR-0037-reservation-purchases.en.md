---
id: ADR-0037
title: Reservation purchases are written in the landing zone definition and bought by a dedicated stack after approval
status: approved
updated: 2026-12-19
source_hash: "a8e33eae914a"
---

# ADR-0037: Reservation purchases are written in the landing zone definition and bought by a dedicated stack after approval

## Context

We want users to be able to buy, by request, reservations (reserved instances) used in their vended subscriptions.
Once a platform administrator approves, the purchase is made without a person's hands.

Reservations behave differently from other resources.

- They are a transaction that cannot be undone. Deleting one after buying it does not stop the payments (returns go
  through an Azure procedure and have a limit).
- The amounts are large. A single one can be hundreds of thousands of yen.
- The billing subscription and the scope can be chosen. If the vended subscription is the billing subscription and
  the reservation applies only there, the cost goes to the users of that subscription.

We checked the following live (2026-12-19, chapter 8 of the requirements).

- Getting a quote (`Microsoft.Capacity/calculatePrice`) and purchasing are possible only with the built-in Owner or
  Reservation Purchaser role assigned **directly** on the billing subscription. With Owner inherited from the top
  level, even the quote was refused.
  A custom role cannot replace them (Azure checks for the built-in roles).
- `Microsoft.Capacity` and `Microsoft.BillingBenefits` must be registered.
- The reservation catalog can be read with Reader on the subscription. Multiplying the retail price, in the billing
  currency, of the meter listed in the catalog by the quantity gave a difference from the quote of 0.012% or less
  (virtual machines, SQL Database, Fabric capacity, provisioned throughput of Foundry models, Defender for Cloud
  pre-purchase).
  The list price (USD) in the catalog is a placeholder (USD 1) for provisioned throughput and cannot be used.
- There are many reservation types besides virtual machines. Fabric capacity (`FabricCapacity`), provisioned
  throughput (`OpenAIPTU`, which also has a one-month term), Defender for Cloud pre-purchase (`MDC`) and others are
  not in the documented list of types, but the catalog and the quote handle them. Some types do not take a region.
- For savings plans, the purchase validation returned `InvalidSubscriptionId` even with the Savings plan Purchaser
  role assigned directly, so it could not be confirmed.

The identities that can change Azure only trust the apply jobs of `terraform.yaml`, which run the content of `main`
([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)). Purchases cannot be made from a Python job.

## Decision

- **Where it is written**: `purchases` in the landing zone definition (`config/landing-zones/<name>.yaml`). Write
  the type, SKU, region, quantity, term, billing plan and reason. The request goes through a pull request and
  approval (merge), like other changes to the definition.
- **What buys it**: The `purchases` stack buys by creating a reservation order alias
  (`Microsoft.BillingBenefits/reservationOrderAliases`). It runs once per vending, and its state is also split per
  vending.
  - The alias name is `<root_id>-<vending>-<item>`. Even if it is recreated with the same name, Azure does not buy
    twice.
  - The billing subscription and the scope are only that vending's subscription. There is no automatic renewal.
  - For virtual machines, the reservation also applies to other sizes in the same series (the same as the Azure
    default).
- **Types handled**: The 19 types checked with the catalog and the quote (`schemas/landing-zone.schema.json`). The
  schema separates the types that take a region from those that do not (Cosmos DB, Databricks, Data Explorer,
  Defender for Cloud).
  Sentinel pre-purchase is not handled (Sentinel is on the platform, not in vendings).
- **Identity that buys**: A dedicated identity (`purchasing`). The vending stack assigns the Reservation Purchaser
  role directly, only on subscriptions that have purchases. The vending identity can read the purchasing identity
  for this purpose only.
  - The identity that can buy reservations was separated from vending. vending is Owner of the subscription and could
    also buy reservations, but there is no purchase on its code path. Purchases go only through the single path that
    passes the limit check.
- **Pipeline**: After the vending stack, the `purchases` stack runs only for vendings that have purchases.
  This applies to both the platform pipeline and the vending pipeline.
- **No changes, no removal**: An item, once written, cannot be changed or removed. The plan checks
  (`tests/plan/test_purchases.py`) refuse any change other than creation. To buy more, add a new item. Returns and
  exchanges are done by a platform administrator in the Azure portal.
- **Limit**: There is a limit on the total of new purchases in one request (`purchases` in the platform settings).
  The plan checks confirm it.
  - In the plan of a pull request (read-only identity), no quote can be obtained, so the comparison uses an estimate
    from the retail price.
    Terms and billing plans that cannot be chosen for that SKU are also checked against the catalog and refused.
  - In the plan just before apply (purchasing identity), the comparison uses Azure's quote. If it is over the limit,
    the run stops before apply.
  - If the quote's currency differs from the currency in the settings, the run stops.
- **Not destroyed**: Even when the platform is destroyed, the `purchases` stack is not destroyed (`destroy: never` in
  `config/stacks.yaml`). Its state is also kept.
  This is so that a recreated platform does not count reservations already bought as new purchases.
- **Savings plans are not requestable for now**. We wait until the purchase validation passes (chapter 8 of the
  requirements).

## Results

- Users can buy reservations through the same request flow as other changes. The cost goes to that subscription.
- Before approval, the estimated amount appears in the pull request checks. After approval, the limit is checked
  again with Azure's quote before buying.
- The Reservation Purchaser role remains on subscriptions that have purchases. Purchase items cannot be removed, so
  there is no time to remove the role.
- The pipeline cannot check the reservations that were bought. The role that reads reservations can only be assigned
  at tenant scope.
  apply waits until the purchase finishes, and fails if it fails.

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Buy from a Python job after approval | Only the apply jobs of `terraform.yaml` can use the identities that change Azure (ADR-0034). Making an exception widens the scope of trust |
| Buy in the vending stack (vending identity) | Destroying the platform or cancelling the vending deletes it together with the state. Recreating it counts purchases twice. The limit check would also be mixed into the whole vending plan |
| Assign one Reservation Purchaser role at a higher level of the hierarchy | Azure does not allow purchases with an inherited role (confirmed live) |
| Check the limit only with the estimate from the retail price | The error is small, but it is not Azure's price. It is checked again with Azure's quote just before buying |
| Multiply the catalog list price (USD) by the exchange rate of the retail price | The list price of provisioned throughput is a placeholder, so the magnitude is wrong. The retail price of the meter can be looked up directly in the billing currency |
| A platform administrator buys in the Azure portal | A person's hands are needed after approval. The record of the request and the record of what was bought are separated |
