---
id: ADR-0050
title: Do the initial setup with a throw-away app that a README button creates
status: superseded
superseded_by: ADR-0051
updated: 2026-12-24
source_hash: "66fb3eef2204"
---

# ADR-0050: Do the initial setup with a throw-away app that a README button creates

## Context

The always-on part (the top management group, the CI identities, the place for state, the portal) is built with a person's
permissions before the pipelines can run (seeding). Until now the steps were: install `uv` and the Azure CLI locally, edit
`config/` by hand, run `alzkit seed apply`, open a pull request with the file it wrote, and create the GitHub App in the portal.

- For someone who wants to use this repository in their own environment, that is many steps, and it is easy to get stuck before the first screen appears.
- The second half (the GitHub App, changing settings) can be done on the portal's screens; only the first half was commands.
- The portal does not exist yet at that point, so the setup screens cannot live in the portal.

## Decision

Put a "Deploy to Azure" button in the README. It opens the custom deployment page of Azure, which creates one small **setup app**.
Everything else is done on the screens of that app.

```mermaid
flowchart LR
    button["Button in the README"] --> azure["Azure page<br>press Create"]
    azure --> app["Setup app<br>rg-alz-setup"]
    app --> github["GitHub<br>repository and App"]
    app --> settings["Basic settings"]
    github --> run["Run<br>seed, commit, pipelines"]
    settings --> run
    run --> portal["Portal"]
    portal --> delete["Delete the setup app"]
```

### Throw it away afterwards

- The app lives in its own resource group (`rg-alz-setup`). Once the portal is up, a button on its screen deletes the app itself together with the resource group,
  and the app registration used for signing in.
- Seeding inside the app runs the same code as `alzkit seed`. What gets built is the same from the screens and from the commands.

### Only the person who created it can use it

- Signing in uses the Entra ID authorization code flow (PKCE). Anyone whose object ID differs from the person who pressed the button is refused.
- No client secret is created. The app registration trusts the managed identity of the setup app (a federated identity credential).
- The tokens of the person who signed in are kept only in the memory of the app. They are never written to a file or a log. If the app restarts, sign in again.
- Azure and Microsoft Graph are changed with the permissions of the person who signed in (delegated). The managed identity of the setup app itself only has
  the permission to delete its own resource group, and a permission to import the GitHub App key for the moment of the import.

### Strong permissions only while they are needed

Some of the work needs Owner at the very top scope of the tenant (`/`). The app grants it with the same operation as "Access management for Azure resources"
of a global administrator (`elevateAccess`), and removes it as soon as seeding and the import of the GitHub App key are done. It is not held while waiting for the pipelines.
It is also removed when something fails halfway; "Retry" continues from granting it. Permissions that the person already had are not removed.
The app recognizes the assignments it made by their name and description, so it can remove them at the end of the continued work even after a restart.

### Create the repository from a template

- This repository is a GitHub "template". People get an unconnected copy, not a fork (the history and pull requests of the original are not carried over).
- Workflows also run on the first push to `main` of a fresh copy. While the settings are not its own yet
  (`github.repository_id` in `config/platform.yaml` differs from the ID of the repository), the jobs that connect to Azure are skipped.
- The setup app rewrites `config/platform.yaml` and `config/settings.yaml` with the values chosen on the screens, removes the sample landing zones and teams, and puts them
  into `main` in one commit together with the result of seeding (`config/seed.yaml`). If `main` is protected, it puts the change on a branch and asks the person who signed in
  to create and merge the pull request. The app does not create it, because a pull request of the GitHub App may only change the files of requests (`.github/workflows/ci.yaml`).
- When someone repeats the setup with their own repository, it starts from the current settings. While the always-on part is still in Azure, it refuses to change the primary region.

### Keep the package in a GitHub release

The setup app runs on a public Python image and downloads its package (built the same way as the archive used to deploy the portal) from the release `setup` when it starts.
The portal pipeline of `main` builds the package, and only in the template repository. There is no additional place to build and keep container images.

### Do not publish the billing scope

The billing scope for new subscriptions (the ID of an invoice section or an enrollment account) is not written in the repository. It is kept in a tag of the resource group for state,
where `vending` reads it. The repository only says whether new subscriptions can be created (`new_subscriptions` in `config/platform.yaml`).
Seeding also grants the billing role (subscription creator) to the `vending` identity, and writes the tag only after that succeeded.
Only the owner of a billing scope can grant it; otherwise another one can be chosen on the screen. Azure has no way to check this beforehand.

### Remove everything from the same screens

The always-on part can be removed with the same app. Pressing the button in a tenant that already has a portal shows "Delete everything".
It runs `alzkit seed remove`. It does not start while the platform remains. The resource group for state, which holds the notes (tags), is deleted last so that an interrupted removal can be continued.

## What was verified

- The same things as the template of the button (Container Apps, a managed identity, an app registration, a federated identity credential) were created in the verification tenant in about 3 minutes (2026-12-23).
- One sign-in gave tokens for both Azure and Microsoft Graph (same day).
- A managed identity with Contributor at the scope `/providers/Microsoft.aadiam` could create the diagnostic setting for the Entra ID logs. Monitoring Contributor was refused (same day).
- `alzkit seed remove` deleted the whole always-on part of the verification tenant. It took about 30 minutes, mostly waiting for the Container Apps environment (2026-12-24).
- The identities of the agents and their blueprints stayed in Entra ID after Foundry was purged. The identities are deleted first, then the blueprints. `AgentIdentity.DeleteRestore.All` and `AgentIdentityBlueprint.DeleteRestore.All` were enough (same day).
- The pipeline identities cannot see the billing accounts, which is why seeding keeps the billing scope instead of the settings (2026-12-23).
- There is no environment to verify the billing scope of an Enterprise Agreement. It is built according to the API documentation.

## Alternatives considered

| Alternative | Why it was not chosen |
|:--|:--|
| A guide that runs the seeding commands in Azure Cloud Shell | The settings files would still be written by hand. Cloud Shell disconnects after 20 minutes without input |
| Build the whole always-on part with the template of the button | Some role assignments, the settings of management groups, the tenant settings and the GitHub side cannot be built with a template. The same things as in seeding would be written twice in two languages |
| One public site with the setup screens | The author's site would receive strong permissions to other people's tenants. It would also cost money and carry responsibility to keep running |
| Deploy the portal first and put the setup screens in it | A path with strong permissions that can change the tenant would stay in the portal |
| Create a client secret for the setup app in the template | It breaks the rule of having no secrets ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)). Trusting the managed identity is enough |

## Consequences

- No local tools are needed for the initial setup. A browser, a global administrator account and a GitHub account are enough.
- Seeding with commands stays, for running it again after a settings change and for when the screens cannot be used ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
- The screens and code of the setup app are added (`src/alzsetup/`, `portal/src/setup/`, `setup/`). Seeding, the GitHub App and the parts of the screens are those of `alzkit` and the portal.
- The Bicep extension for Microsoft Graph is used (`setup/`). Its version is pinned in `setup/bicepconfig.json`.
