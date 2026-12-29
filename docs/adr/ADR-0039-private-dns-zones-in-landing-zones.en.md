---
id: ADR-0039
title: Users' subscriptions hold only the Private DNS zones that services create; the platform creates other zones in the connectivity subscription
status: approved
updated: 2026-12-29
source_hash: "2fa40f1b5a53"
---

# ADR-0039: Users' subscriptions hold only the Private DNS zones that services create; the platform creates other zones in the connectivity subscription

## Context

When a Private DNS zone is linked to a hub, it decides where its names resolve for every network that uses the hub's DNS (the firewall's DNS proxy).
If users could create zones with any name and link them to the hub, they could redirect other people's names (servers of other
teams, or internet names) to their own records.

On the other hand, some services cannot be used without creating zones. AKS private clusters and PostgreSQL and MySQL flexible servers
(VNet integration) create their own zone for each cluster or server. Users also want zones for internal names (`app.contoso.internal` and so on).

There are constraints.

- Azure Policy cannot see who is trying to create something. It cannot be written to allow only what the platform pipeline creates and to
  deny what users create.
- An exemption cannot be put on a resource that does not exist yet (`ResourceNotFound`; checked in the live environment on 2026-12-19).
  If it is put on a resource group, users can create zones with any name inside it.
- Users can become Owner of their own subscription ([ADR-0033](ADR-0033-users-own-their-subscription.en.md)).
  They can delete assignments and exemptions placed on the subscription.
- The "does it already exist" check of DeployIfNotExists is met when any one of the related resources matches.
  One assignment cannot check that "every hub has a link".

## Decision

- In users' subscriptions (under `landingzones`), deny Private DNS zones. Only names of the form that services create for each cluster or
  server are allowed.
  - AKS: `<per-cluster name>.privatelink.<region>.azmk8s.io`, `<per-cluster name>.private.<region>.azmk8s.io`
  - PostgreSQL: `<server>.private.postgres.database.azure.com`
  - MySQL: `<server>.private.mysql.database.azure.com`

  Names for a whole service (`privatelink.japaneast.azmk8s.io`, `private.postgres.database.azure.com`, and so on) are not allowed,
  because once linked to the hub they could change where the names of other people's clusters and servers resolve.
- Zones in users' subscriptions are linked to the VNets of all hubs by a policy (DeployIfNotExists).
  There is one assignment per hub (region). The number of hubs changes with the settings, so `modules/policy` creates them, not the library.
- Zones with other names (custom zones) are requested by writing them in the landing zone definition (`private_dns_zones`). The platform
  creates them in a dedicated resource group of the connectivity subscription (`rg-<root_id>-dns-custom-<short name>`), and links them to all hubs and
  to the VNet of that landing zone. Of the people who use the landing zone, Owners and Contributors get a role that can handle only the records of that zone
  (`<root_id>-dns-records`), and Readers get Reader. They cannot delete the zone or change its links.
- These custom zone names are refused (`alzkit validate`; the request form of the portal checks with the same rules):
  - Names that are not under a suffix written in the platform settings (`custom_dns_suffixes`). A suffix is a domain the organization owns, or a name
    that is not used on the internet (`internal`). If a zone with a name used on the internet is linked to the hub,
    that name can no longer be resolved from any VNet
  - Names that are the same as another zone, contain another zone, or are contained in another zone (the platform's Private Link
    zones in `config/private-dns-zones.yaml`, and the custom zones of other landing zones)
  - Names that contain `privatelink`
- Rights are limited to the resource group where the zones are placed.
  - The vending identity (vending) has, on that resource group, a role to create zones and links (`<root_id>-vending-dns`), and
    the right to assign roles. It can assign only the records role and Reader (limited by a condition)
  - These two are given by the connectivity identity (connectivity) after it creates the resource group. The resource group is created after
    bootstrap, so bootstrap cannot give them directly. The connectivity identity can give them because it is Owner of the connectivity subscription
    (at first it used a permission whose assignee and roles were limited by a condition. For why it is Owner, see
    [ADR-0016](ADR-0016-defender-for-cloud.en.md))
  - For the links to the hub VNets, the operation that makes a VNet the target of a link (`Microsoft.Network/virtualNetworks/join/action`) is added
    to vending's role in the connectivity subscription (`<root_id>-vending-network`)
- Custom zones cannot be removed by a request. To remove one, a platform administrator writes it in `config/destroy-allowlist.yaml` and then
  removes it from the definition (removing a zone also removes its records).

## Results

- Users cannot create zones in their own subscription that disturb name resolution in the hub. Custom zones go through a request and
  approval by a platform administrator, and are checked for overlapping names.
- The cost of custom zones (USD 0.10 to 0.50 per zone per month, depending on the number of zones in the connectivity subscription)
  falls on the connectivity subscription. It is allocated as a platform cost
  ([ADR-0015](ADR-0015-platform-cost-allocation.en.md)).
- Users can change the records themselves at any time with the Azure portal or the CLI (no request is needed).
- The connectivity identity can pass the right to assign roles to vending. The condition on the passed right (which roles can be assigned) is
  written by the connectivity stack and checked by the plan checks.
- It is possible to create a zone with a name that a service would create, in advance (create a zone with the name of a server that does not exist yet, and link it to the hub).
  When that server is created later, a zone with the same name cannot be linked to the hub, and remediation fails. This shows up as policy non-compliance.
- In clusters that make the AKS node resource group read-only (`restrictionLevel: ReadOnly`),
  the policy cannot create links. This shows up as non-compliance.

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Place custom zones in users' subscriptions too, and pass the list of allowed names to the policy | The list becomes a parameter of one assignment. When the pipelines of different landing zones rewrite it at the same time, one change is lost. With an assignment for each landing zone, the limit on assignments per management group (200) is reached, and the vending identity needs the right to write management group assignments (which would let it remove guardrails) |
| Create a platform resource group in users' subscriptions and put an exemption on it | Inside it, users can create zones with any name. The policy that creates links would link those to the hub too |
| Also deny the zones that services create, and make everything a request | AKS and others create their own zones when they are created. Denying them means they cannot be created, or there are more steps |
| Give vending, on the whole connectivity subscription, the right to create zones and the right to assign the records role | Rights are passed in only one step, but vending could also delete the platform's Private Link zones and pass rights on their records to people |
| Do not restrict custom zone names by suffix (only refuse overlaps) | If a zone with a name like `microsoftonline.com` is created and linked to the hub, sign-in names can no longer be resolved from any VNet. It would rely on approval alone |
| Create the links to the hubs for all hubs with one assignment | It cannot check that "every hub has a link". Adding a hub does not fix zones that already have a link |
