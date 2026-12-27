---
id: ADR-0054
title: Build a set of data services with Microsoft Fabric. Share one capacity in the company, and separate places by team
status: approved
updated: 2026-12-27
source_hash: "6a2cc2b8c054"
---

# ADR-0054: Build a set of data services with Microsoft Fabric. Share one capacity in the company, and separate places by team

## Context

Going from collecting data to transforming it, analysing it and turning it into reports takes several services:
ingestion, storage, compute for transformation, a data warehouse and reports. When users put them together one by one,
it takes a long time to start, and everyone connects them differently.

As with the AI services ([ADR-0053](ADR-0053-ai-service.en.md)), we want to hand over something ready to use, just by
choosing it in a request. If every team had its own, the cost of the hours nobody uses it would multiply by the number
of teams.

## Decision

### Placement

- The center is Microsoft Fabric. Ingestion (Data Factory), storage (OneLake), transformation (notebooks), data
  warehouses and reports (Power BI) all run on one capacity (an amount of compute).
- When `services.data` is written in the landing zone definition, the platform creates a capacity in `rg-<name>-data`
  of that subscription and one workspace for each team (`modules/data-service`). It needs no VNet, so it can go into
  both `corp` and `online`.
- The one with `shared: true` is shared by the company. Only one can exist. The teams that use it are decided by
  `data: true` in the team definition. One without it is dedicated to that landing zone, and the teams are written in
  `services.data.users`. This is the same form as the AI services.
- No stack and no pipeline is added. The landing zone stack builds it together with the other settings.

### Separation by team

- Only the group of the team is the administrator of its workspace. Other teams cannot see it.
- What is made inside (lakehouses, notebooks, reports and so on) belongs to the team. The platform does not create or
  touch it.
- A team that has started cannot stop with a request. The data inside would be deleted, so a platform administrator
  does it after confirming that it may be deleted.

### Running hours

- The capacity is charged while it runs. When a start time and a stop time on weekdays are written, it runs only in
  those hours (Logic Apps start and stop it with a managed identity that can change only the capacity). The stop runs
  every day, so a capacity started by hand on a weekend also stops on that day.
- While the capacity is stopped, workspaces cannot be created and the size cannot be changed. So when a request is
  applied, and only when it is stopped and needs to run, the platform starts it and puts it back afterwards
  (`alzkit capacity wake` / `sleep`).

### How it is built

- Workspaces and their roles cannot be created with Azure Resource Manager. They are created with Microsoft's `fabric`
  provider. It signs in with GitHub OIDC like everything else, so no keys are needed.
- The identity used for the plan of a pull request is a Reader in Azure and cannot read inside Fabric (reading needs a
  role that can also write). So for landing zones that already have the data services, the plan compares the state with
  the definition. The real resources are read again when the change is applied after approval.

## Reasons

- Fabric is the current successor of the analytics services in Azure (Azure Synapse Analytics and others). Everything
  runs with one contract and one capacity, and there is nothing to put together.
- Teams share the compute, so it can start with a small capacity, and only the size needs to change, with a request,
  when it is not enough.
- The places are separate for each team, so data does not mix even though the capacity is shared.

## Consequences

- Fabric is a SaaS and does not go inside a VNet. Who can use it is decided by Entra ID sign-in and roles. The feature
  that limits it to a private network (private links for a workspace) needs a large capacity and a setting for the whole
  tenant, so it is not in the first version.
- In a new tenant, a Fabric administrator has to allow service principals to create workspaces once, in the Fabric
  settings. An API exists, but it needs the rights of a Fabric administrator, which are too strong to give to the
  pipeline. The page of the first request in the company shows the command as a preparation before approval.
- With a capacity smaller than F64, the people who view reports also need a Power BI Pro license.
- The size of the capacity is shared by the teams that use it at the same time. When one team uses too much, other
  teams can become slower. Teams with work that must not stop choose a dedicated one.
- A new subscription has a small limit on the capacity it can use (up to F16 in a real environment). When it is not
  enough, the run stops before creating anything and shows how to fix it.
- When the capacity is already in the state that the start or stop would bring, the run of the Logic App shows
  "Failed". This does no harm.

## Alternatives considered

| Option | Why it was not chosen |
|:--|:--|
| Combine storage, Data Factory, Databricks and Power BI | Many parts, and each needs connections, roles and private network settings. It is hard to hand over ready to use |
| Azure Synapse Analytics | New features go into Fabric. There is no reason to start with it now |
| Place one capacity for each team | The cost multiplies by the number of teams, even when nobody uses it. A dedicated one can be chosen where it is needed |
| The platform also creates lakehouses and so on | How to divide them depends on the use. While the capacity is stopped, Terraform can also take what is inside as deleted |
| Always run the capacity | Even F2 costs about 49,000 yen a month. Running only from 9:00 to 18:00 on weekdays costs about 13,000 yen. Always running can also be chosen |
| Create workspaces with a script that calls the REST API | Neither the state nor the checks on differences can be used |
