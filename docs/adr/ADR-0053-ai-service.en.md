---
id: ADR-0053
title: Build a complete set of AI services from the landing zone definition. Share one in the company, and place dedicated ones where needed
status: approved
updated: 2026-12-27
source_hash: "7f00175d6534"
---

# ADR-0053: Build a complete set of AI services from the landing zone definition. Share one in the company, and place dedicated ones where needed

## Context

Until now, what the platform prepared for AI was only the network container and the guardrails
([ADR-0012](ADR-0012-ai-workloads.en.md), [ADR-0045](ADR-0045-ai-workload-network.en.md)).
Foundry, the stores for conversations, search, keys and the private entry points were built by users. All of them have
many settings and also hit the guardrails, so it takes time to start using them, and the result differs depending on
who built it.

The Microsoft AI landing zone shows this set (Foundry, AI Search, Cosmos DB, storage, Key Vault, the AI gateway of
API Management, Container Registry and monitoring) arranged in a private network configuration.
We want to hand over something that is ready to use just by choosing it in a request. If every team has its own set,
it costs money even when nobody uses it.

## Decision

### Placement

- When `services.ai` is written in a landing zone definition, the platform builds the whole set in `rg-<name>-ai` of
  that subscription (`modules/ai-service`).
  It goes into a `corp` landing zone that has a VNet for AI workloads (`networks.<region>.ai: true`).
- The one with `shared: true` is the AI service shared by the company. Only one can exist. One without it is dedicated
  to that landing zone. The contents are the same.
- The teams that use it are written in the team definition (`ai` in `config/teams/<name>.yaml`) for the shared one, and
  in the landing zone definition (`services.ai.users`) for a dedicated one. Teams without a subscription can use the
  shared one too.
- The landing zone stack (`landing-zones`) builds it together with the other settings. No stack and no pipeline is
  added.

### Contents

| Part | How it is built |
|:--|:--|
| Microsoft Foundry | Standard setup. Agents run inside `snet-agents`. Conversations, files and indexes are kept in the three stores below (not in the places shared by Microsoft) |
| Cosmos DB | Conversations and agent definitions. Serverless. Can be restored to any point in the last 30 days |
| Storage | Files. Zone redundant |
| AI Search | Indexes. Two units of Basic (the minimum with an SLA for reads) |
| Key Vault | Encryption key only for this set. Rotated automatically every year |
| Log Analytics, Application Insights | Operational logs and records of what agents do |
| API Management (can be left out) | AI gateway. Standard v2 |
| Container Registry (can be left out) | Place for the containers of agents and apps. Premium |

- The only entry points are private endpoints. Keys, admin accounts and anonymous access are all turned off. Only
  Entra ID roles are used.
- All stored data is encrypted with the key in the Key Vault above.
- The platform keeps the settings of the parts it created (changes made outside are put back on the next run). It does
  not touch what teams add (agents, indexes, model deployments and so on).
- Models are written by name in the definition. The version is not written; it is left to the Azure default. Where the
  data is processed (the world, Asia Pacific, or inside the region) can be chosen.

### Separation by team

- Each team gets one Foundry project. The group of its members gets only Foundry User on its own project and read
  access to the account. Conversations, files and agents are visible only inside the project.
- A monthly cost limit is set for each team. When it is reached, Azure blocks the model calls of that team until the
  next month (the cost limit of Foundry, in preview).
- Apps call the models through the AI gateway (API Management). No keys are handed out; apps call with a managed
  identity or an app registration. The gateway decides the team from the caller's identity and sends the call to the
  project of that team, so the calls of apps and of agents are counted against the same limit.
  To keep one team from using up the capacity per minute, each team is limited to half of it.
- Agents built in the Foundry portal do not go through the AI gateway. They call the models directly inside Foundry.
  The same limit applies.
- In the container registry, a team can read and write only names that start with `<team>/`.

### Use from other places in the company

- In a configuration with a firewall, the platform adds a rule that allows HTTPS from inside the company (private
  addresses) to the names of the AI entry points. Who can use them is decided by Entra ID roles.
- Spokes are not connected to each other, so without a firewall the service cannot be used from apps in other landing
  zones. For that reason, the shared one can be placed only in a configuration with a firewall.

### Building containers

- Images are built on ordinary GitHub runners, stored in the GitHub registry (ghcr.io) and then imported into
  Container Registry (`az acr import`). Container Registry itself fetches the image, so no runner inside the private
  network is needed. The `GITHUB_TOKEN`, which works only during the workflow, is enough to read the GitHub registry.
- The feature that builds images inside Container Registry (ACR Tasks, `az acr build`) is not used. In a private
  registry, writing the built image is refused. The mechanism for building inside a private network (agent pools) does
  not exist in the Japanese regions (confirmed in a real environment and in the documents on 2026-12-27).
- Foundry can take images from a private Container Registry and run agents from them (confirmed in a real environment
  on the same day).

### How files get through

- Files given to agents are written to the storage account by the Foundry service, from outside the network, with the
  identity of the project. If the storage account is only set to "no public access", this write is refused and files
  cannot be added (confirmed in a real environment).
- The storage account is surrounded by a network security perimeter (free of charge). Only managed identities of the
  same subscription get through. The storage account itself stays set to no public access, so no
  exemption is added.

### Records of what agents do

- The records (traces) contain the conversations. For that reason, each team has its own Application Insights, and only
  that team can see it. They are stored in one Log Analytics workspace.

### Relation to the guardrails

- There is only one exemption. Only the following two policies in `Enforce-GR-APIM0` are exempted, only in the resource
  group of the AI services.
  - "Allow only SKUs that can use a virtual network". Standard v2 of API Management is not in its list (and it cannot be
    added with a parameter). Standard v2 can use VNet integration and private endpoints, so the aim of the policy is met.
  - The automatic remediation that closes the management endpoint (`tenant/access`). Standard v2 does not have that
    endpoint. There is nothing to close, yet the remediation always fails with `MethodNotAllowedInPricingTier` and stops
    the daily run (confirmed live on 2026-12-27).

## Reasons

- Writing it in the landing zone definition means that requests, approval, checks, applying and the ledgers all work
  with the existing mechanisms.
- With sharing as the basic form, the fixed costs (search, API Management, Container Registry) are paid once in the
  company.
- Putting the limit on the project gives one place to count, even though there are two entrances (API Management and
  the Foundry portal).
- Standard v2 is the cheapest API Management SKU for production that can be used in a private network.

## Consequences

- The roles for the stores for search, conversations and files can be given only on the whole service (Foundry creates
  the containers for files with names that cannot be known beforehand). In the shared one, the identity of a project
  can technically reach what belongs to other teams. Teams that handle highly confidential data choose a dedicated one.
  The request form says so.
- The permission to import into Container Registry cannot be limited to a place (`<team>/`). In the shared one, a team
  can technically import under the name of another team (the activity log records who imported). Reading or copying the
  images of other teams is not possible.
- Placing an agent goes through the private entry point of Foundry. Ordinary GitHub runners can go as far as importing
  the image. The agent itself is placed from inside the company network.
- The cost limit takes about 15 minutes to take effect, and use in that time goes over it. It covers only OpenAI models,
  and it is written in US dollars.
- Leaving out API Management lowers the fixed cost by about 110,000 yen a month, and leaving out Container Registry by
  about 9,000 yen a month. Both can be left out in the request.
- Removing it deletes the conversations, files and indexes. For that reason, a request cannot remove the set, and the
  plan check stops the deletion unless a platform administrator allows it. The Key Vault remains for 90 days after
  deletion (at no cost). The complete
  deletion of Foundry does not finish until it releases the subnet of the agents, which can take more than 20 minutes
  (seen in a real environment).
- Everything is private, so people need the company network (VPN, ExpressRoute, or a machine behind Bastion) to use the
  Foundry portal.

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Provide only guides and samples for users | The time to start and the differences in how it is built remain |
| Always place a dedicated set for each team | The fixed cost multiplies by the number of teams, even when nobody uses it |
| Add a stack only for AI | One more pipeline, identity, state and set of checks. The landing zone stack is enough |
| Premium of API Management | It is in the policy's list, but costs about four times Standard v2 |
| Let apps use Foundry directly, without API Management | It works, but the capacity per minute cannot be limited per team. Leaving out the gateway in the request gives this form |
| Azure AI Gateway (a new service) | As of December 2026, its price is not published |
| Place a private runner | Importing images is enough. A runner needs updates and a key to register with GitHub |
| Build images inside Container Registry (ACR Tasks) | It does not work with a private registry. The mechanism that makes it work does not exist in the Japanese regions |
| Let trusted Azure services through the storage firewall | Two guardrails deny it. Exemptions would be needed |
| Write the shared AI in the company settings (`config/settings.yaml`) | The subscription it goes into, the budget and the owner would be managed separately from landing zones |
