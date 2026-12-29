# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions are dates (`vYYYY.MM.DD`), because
`main` is what is deployed and a tag only marks a point people can refer to (see [MAINTAINING.md](MAINTAINING.md)).

## [Unreleased]

First public version. No version has been tagged yet.

### Added

- Management group hierarchy, Azure Landing Zones policies (with guardrails enforced), and a canary
  hierarchy that changes to the hierarchy and to policies pass first.
- Log platform (Log Analytics, Entra ID logs, archive to immutable storage), Defender for Cloud.
- Network with Azure Virtual Network Manager and IPAM, hub per region, Private DNS; Firewall (Standard or
  Premium, switchable in place), Bastion, gateways, DNS Private Resolver and DDoS Protection in the
  `production` profile.
- Subscription vending from YAML, with teams, app registrations and accounts in Entra ID; a landing zone
  type for AI workloads, VNets that can be expanded later, custom Private DNS zones, policy exemptions,
  firewall rules, and purchases of reservations, each as a request.
- AI services (Microsoft Foundry, AI Search, Cosmos DB, API Management, Container Registry; private and
  keyless), data services (Microsoft Fabric) and Databricks (serverless, with its data in closed storage),
  created by a request and ready to use. One set can be shared by the whole company, with a separate place
  for each team, or dedicated to a subscription.
- Self-service portal (FastAPI and React on Container Apps): requests that become pull requests,
  approvals, ledgers, dashboards for cost, security and compliance, IP address management, notifications,
  and three agents (configuration advice, questions, administrator investigation).
- `free` and `production` profiles, switchable per component; both verified on a live tenant.
- The portal refuses requests that the pipeline would reject (address conflicts, removing a VNet in
  use, unknown principals) before a pull request is made, and shows why a check failed.
- Initial setup from the introduction page, with no local tools; changes of this template are taken into a
  repository made from it as a pull request.
- A deploy, a destroy or a request that fails halfway waits and continues by itself, up to a limit, and the
  portal shows the reason and the next step when it stops.
- Portal and documents in Japanese and English; an introduction page with screen recordings and learning
  material for platform administrators inside the portal.
- MIT license, code of conduct, security policy, contribution and maintenance guides, issue and pull
  request templates, and this changelog.

[Unreleased]: https://github.com/shuhei0720/alz-platform/commits/main
