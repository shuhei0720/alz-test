---
id: ADR-0055
title: Build a set for Databricks with a serverless workspace. Keep the data in closed storage inside the landing zone
status: approved
updated: 2026-12-27
source_hash: "88cc0034d01f"
---

# ADR-0055: Build a set for Databricks with a serverless workspace. Keep the data in closed storage inside the landing zone

## Context

Some teams want Databricks, where the work is centered on code, for transforming large data and building machine learning
models. The data services (Microsoft Fabric, [ADR-0054](ADR-0054-data-service.en.md)) stay the standard from ingestion to
reports, and only the teams that need it should be able to choose Databricks as well.

Databricks cannot be used just by creating it. The place for data, permissions, compute and network rules each have to be
prepared, and some settings can be made only by an administrator of the company's account. Users should only have to choose
it in a request.

## Decision

### Placement

- When `services.databricks` is written in the landing zone definition, the platform creates one workspace in
  `rg-<name>-databricks` of that subscription (`modules/databricks-service`). It needs no VNet, so it can go into both
  `corp` and `online`.
- The one with `shared: true` is shared by the company. Only one can exist. The teams that use it are decided by
  `databricks: true` in the team definition. One without it is dedicated to that landing zone, and the teams are written in
  `services.databricks.users`. This is the same form as the AI services and the data services.
- Compute is serverless only. Neither virtual machines nor a VNet are created in the users' subscription.

### Place for data

- The data is kept in storage inside the landing zone. Access with keys and access from the internet are turned off, and
  the stored data is encrypted with the company's own key (`modules/encrypted-storage`, the same part as the AI services).
- A network security perimeter closes the storage. Only the compute of Databricks (a service tag) and the managed identity
  of the access connector can enter. Without both, the data cannot be read.

### Separation by team

- Each team gets one container, one catalog (the place for tables and files) and one SQL compute. Only the group of the
  team can enter.
- The size of the SQL compute is chosen in the request. It has one cluster only and stops after 5 minutes without use.
- The default place that anyone can write to (`default` in the catalog with the same name as the workspace) is changed so
  that nobody can write there. This keeps data from spreading outside the places of the teams.
- What is made inside (notebooks, tables, jobs, models and so on) belongs to the team. The platform does not create or
  touch it.
- A team that has started cannot stop with a request. The data inside would be deleted, so a platform administrator does it
  after confirming that it may be deleted.

### Network

- From the compute to the outside, only the hosts written in the request. When nothing is written, it connects to nothing.
- The screens open from anywhere (sign-in with Entra ID is needed). Tools on users' computers (Power BI Desktop, VS Code and
  so on) can connect only from the addresses of the company's internet exit written in the request. Apps (service
  principals) and the Power BI service can connect from any address.

### How it is built

- The workspace and the storage are created with `azapi`, and the settings inside with the official `databricks` provider.
  It signs in with GitHub OIDC like everything else, so no keys are needed.
- The vending identity becomes an administrator of the company's Databricks account. Only a person can do this (once per
  company). The values it needs are not known until the first workspace exists, so the pipeline waits in the middle of
  applying.

  | Order | What | Who |
  |:--|:--|:--|
  | 1 | Create the workspace | Pipeline |
  | 2 | Follow the steps on the request page: make the platform an administrator and allow its connections (the pipeline waits up to an hour) | A Global Administrator of Entra ID (with a work account) |
  | 3 | Create the rest | Pipeline |

- Until the network rules have taken effect everywhere, the same call is refused at one time and accepted at another. Waiting
  for the first success is not enough: a call was refused 3 minutes after it (confirmed live on 2026-12-27). Only when it is
  refused, the pipeline goes on from where it stopped by itself (for up to an hour).
- The identity used for the plan of a pull request cannot read inside Databricks (reading needs a role that can also write).
  For landing zones that already have the set, the plan compares the state with the definition. The real resources are read
  again when the change is applied after approval.

## Reasons

- The company's guardrail policies refuse to create virtual machines without encryption. The virtual machines for Databricks
  clusters are refused for this reason (confirmed in a real environment). With serverless, no exemption is needed, and no
  virtual machine quota is used.
- Serverless costs nothing while it is not used, and it starts in seconds.
- With the data inside the landing zone, the encryption key, the location and the handling at deletion follow the same rules
  as other data.

## Consequences

- **Databricks has no way to stop at a spending limit** (a budget only tells you). The size and the number of the SQL compute
  are fixed, so its cost per hour has a limit. Notebooks and jobs are billed for what they use. The budget notification of
  the landing zone tells you about it.
- The languages for serverless notebooks are Python and SQL only. R and Scala notebooks and the RDD API cannot be used.
- It does not connect to databases inside the company network. The part that connects them (a private network gateway) costs
  about 150,000 yen a month just to have it, so it is not included. Use the data gateway of the data services when needed.
- Fabric cannot read this storage directly, because it is closed. Power BI connects to the SQL compute of Databricks.
- A new account starts with a setting that refuses every connection through the API. So besides making the identity an
  administrator, a setting that allows its connections is also needed.
- The network rules cannot be deleted until about 2 minutes after the workspace is deleted. Terraform leaves them, and the
  pipeline deletes them at the end of a removal (`alzkit databricks remove-policies`).
- Deleted things stay in the account of the company. Creating them again under the same name must not collide with them.
  - The group of a team stays after it is deleted from Entra ID. The account cannot hold two groups with the same name, so
    before the apply, the pipeline removes the groups that are no longer in Entra ID
    (`alzkit databricks remove-gone-groups`). An apply that failed in the real environment on 2026-12-28 showed this.
  - The catalog that is created automatically with a workspace stays after the workspace is deleted. The deletion asks for
    the catalog to be deleted too. In case it still stays, the name of the workspace has a number that changes with every
    creation (the catalog gets the same name).
- The vending identity becomes an administrator of the whole Databricks account of the company. Only the apply jobs of `main`
  can use it ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Place clusters (virtual machines) in a VNet | Exemptions from the guardrail policies are needed. Users would also have to prepare a VNet, a way out and virtual machine quota |
| Keep the data in storage managed by Databricks | It cannot be encrypted with the company's own key, and it cannot be seen from inside the landing zone |
| Open it only through the private network (private endpoints) | It cannot be used outside the company network, and it costs money just to have it. Sign-in and the limit on source addresses protect it |
| One workspace for each team | Only the number grows; what is protected is the same as separating by catalog permissions. A dedicated one can be chosen when needed |
| Put a mark (a usage policy) on usage to total it by team | It needs one more permission, to see the billing of the whole account. When the cost has to be separated by team, a dedicated one can be chosen |
| The platform also does the first setup automatically | Only a person who is a Global Administrator can become the first administrator |
| Replace the data services (Fabric) with Databricks | Fabric, where everything up to reports is in one place, is easier to start with. Only the teams that need it add Databricks |
