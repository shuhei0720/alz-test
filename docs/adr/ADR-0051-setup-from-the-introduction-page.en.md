---
id: ADR-0051
title: Start the initial setup from the public introduction page, and run it in GitHub Actions of the user's repository
status: approved
updated: 2026-12-24
source_hash: "f1af734f02fd"
---

# ADR-0051: Start the initial setup from the public introduction page, and run it in GitHub Actions of the user's repository

## Context

The always-on part (the top-level management groups, the CI identities, the place for the state, and the portal) is created with a person's permissions before the pipelines can run (seeding).
In [ADR-0050](ADR-0050-setup-from-a-button.en.md), the "Deploy to Azure" button in the README put a throw-away setup app in Azure, and the setup went on in its screens.
In real use, this had the following problems.

- On the screen that the button opens, the validation of the template stopped with `Authorization_RequestDenied`. The template also creates the app registration for signing in.
  It could be created with the Azure CLI, but not from the Azure portal.
- An ARM template and Bicep were needed only for the initial setup. Everything else is written in Terraform and Python.
- The introduction page was inside the portal, so people who had not created a portal yet could not see it.

## Decision

Put the introduction page and the setup screens on GitHub Pages. The screens are static files only, with no server.
The work is done by the workflow "Setup", which the user runs in their own repository.

```mermaid
flowchart LR
    subgraph browser["The user's browser"]
        site["Introduction page<br>Setup screens"]
        microsoft["Microsoft page<br>Enter the code"]
    end
    subgraph repository["The user's repository"]
        mail["Two branches<br>Encrypted messages"]
        setup["Workflow Setup<br>Seeding, commit"]
        pipeline["Pipelines"]
    end
    site <--> mail
    mail <--> setup
    microsoft --> setup
    setup --> azure["Azure and Entra ID<br>Always-on part"]
    setup --> pipeline
    pipeline --> portal["Portal"]
```

### Separate the screens from the work

- The introduction page is on the author's GitHub Pages. It only shows the screens, creates the GitHub App, and connects to the user's repository.
  It never receives an Azure token.
- Only "Setup", which runs in the user's repository, changes Azure and Entra ID. The code is the one in the user's repository.
  It runs the same code as `alzkit seed`, so the commands create the same things.

### Sign in by entering a code

"Setup" shows a code (device code), and the person enters it on a Microsoft page. No app registration is created. It uses the same
public Microsoft client as the Azure CLI. The tokens stay only in the memory of the run, are never written to the log, and are gone when the run ends.

### Encrypt the messages with the page

The page and the run are not connected directly. They exchange messages by putting one file on each of two branches of the repository (`setup/to-run` and `setup/to-page`),
and delete the branches at the end. Anyone can read the branches of a public repository, so both sides create a key pair on the spot, exchange only the public keys,
and encrypt the content (ECDH P-256, HKDF-SHA256, AES-256-GCM).

To let people continue after closing the page, the key of the page and the key of the GitHub App stay in the browser until the setup ends (24 hours at most).
The page can only communicate with GitHub (Content Security Policy).

### Hold the powerful permission only during the work

Some of the work needs the Owner role at the very top of the tenant (`/`). It is granted with the same operation as "Access management for Azure resources" of a Global Administrator
(`elevateAccess`), and removed as soon as seeding and importing the key of the GitHub App are done. It is not held while waiting for the pipelines.
It is also removed when the work fails or the run is canceled (if the run ends before it is removed, the next run removes it). Permissions that the person already had are not removed.
The assignments that the setup created are recognized by their name and description.

### Protect `main` with a throwaway GitHub App

Protecting `main` needs the permission to administer the repository (`administration: write`). The GitHub App of the portal does not get it,
so that a hijacked portal cannot remove the protection ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).
Saving a rules file and importing it on GitHub's screen was a lot of work, especially on a phone.

The introduction site therefore has a page for this (`protect.html`). The person creates and installs a separate GitHub App that has this permission,
and the page removes the App from the repository once the rules are set. The key stays only in that tab and is thrown away at the end. The portal touches neither the App nor its key.
This comes after the setup because "Setup" could not write the settings to `main` if it were protected earlier.

### Create the repository from the template

- This repository is a GitHub "template". The copy is not a fork and has no link to the original (it does not take over the history and the pull requests).
- Even in a repository that was just copied, the first push to `main` starts the workflows. While the settings are not the repository's own
  (`github.repository_id` in `config/platform.yaml` differs from its number), the jobs that connect to Azure are skipped.
- "Setup" rewrites `config/platform.yaml` and `config/settings.yaml` with the values chosen on the page, removes the sample landing zones and teams,
  and puts them on `main` in one commit together with the result of seeding (`config/seed.yaml`). If `main` is protected, it puts the changes on a branch
  and asks the person to create and merge a pull request.
- When the setup is run again in the same repository, it starts from the current settings. While the always-on part remains in Azure, it refuses to change the primary region.

### Do not publish the billing scope

The billing scope for new subscriptions (the ID of an invoice section or an enrollment account) is not written in the repository. It is kept in a tag of the resource group of the state,
and `vending` reads it. The repository only says whether new subscriptions can be created (`new_subscriptions` in `config/platform.yaml`).
Seeding also gives the billing role (subscription creator) to the `vending` identity. Only an owner of the billing scope can do this; if it fails,
another scope can be chosen on the page. Azure has no way to check this beforehand.

### Delete everything with the same workflow

To delete the always-on part, start "Setup" by hand on GitHub and enter the ID of the top-level management group in `remove`. After signing in with the code in the log,
the same code as `alzkit seed remove` runs. It does not start while the platform remains.

### Leave no way into the portal without signing in

The introduction page has moved out, so the exceptions of the built-in authentication of the portal (`excludedPaths`) are removed.

## What was verified

- A code could be issued inside GitHub Actions. It is valid for 15 minutes (2026-12-24).
- From a browser on another site, a GitHub App could be created, and with that App, branches could be read and written and a workflow could be started (same day).
- With `GITHUB_TOKEN` of Actions, a branch could be created, rewritten, and deleted. Reading an unchanged file returns 304 and does not count toward the rate limit (same day).
- The identities and blueprints of the agents remain in Entra ID even after Foundry is purged. With the same sign-in as the Azure CLI, they could be deleted, first the identities and then the blueprints (same day).
  Those of agents created inside the AI services of a landing zone also remained after the services were deleted (2026-12-27). They are unused, with no permissions and no cost.
  "Remove everything" deletes them too, after checking that their Foundry no longer exists.
- `alzkit seed remove` deleted the whole always-on part of the verification tenant. It took about 30 minutes, mostly waiting for the Container Apps environment to be deleted (same day).
- There is no environment to verify billing scopes of an Enterprise Agreement. That part follows the API documentation.

## Alternatives considered

| Alternative | Why not |
|:--|:--|
| Fix the template of the button and keep the throw-away app | ARM and Bicep stay, and it can only be checked in the Azure portal |
| Sign in to Azure directly in the browser from the introduction page | The code of the author's site would hold a token with powerful permissions on the tenant. The page would also have to stay open during the hour of work |
| Have the author run one server for the setup | The author's server would receive powerful permissions on other people's tenants. It would also bring costs and responsibility |
| Put a relay service between the introduction page and the work | It would bring costs and responsibility for keeping it running. GitHub branches are enough |
| Write a procedure for running the seeding commands in Azure Cloud Shell | People would still write the settings files by hand. Cloud Shell disconnects after 20 minutes without activity |

## Consequences

- The initial setup needs no tools on the person's computer: only a browser, a Global Administrator account, and a GitHub account. It also works on a phone.
- It cannot be used in a tenant that blocks signing in with a code, for example with Conditional Access. Use the commands instead
  ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
- The code of the introduction page is the one on `main` of the author's repository. Because the page receives the key of the GitHub App, it is protected by the protection of `main`
  and by the condition of the publishing job (only `main` of the template repository).
- `setup/` (ARM and Bicep) and the package of the setup app (the release `setup`) are gone.
