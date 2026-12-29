---
id: OPS-001
title: Initial setup procedure
status: approved
updated: 2026-12-29
source_hash: "c22ee354ee52"
---

# Initial setup procedure

How to create the portal and the base of the pipelines (the always-on part) in a tenant that has nothing yet. It is done once, at the beginning.
What is created and its design are in [DES-002](../design/DES-002-control-plane.en.md). Why it is done on screens is in
[ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md).

There are two ways. What gets built is the same.

| Way | When it fits |
|:--|:--|
| **On screens** (1 to 5 below) | The first setup. No local tools are needed |
| With commands ("With commands" further down) | When your company blocks signing in with a code (step 2), and for running it again after a settings change |

## What you need

| What is needed | How to check |
|:--|:--|
| A Global Administrator account | "Roles & admins" in the Entra admin center |
| Four active subscriptions (next section) | "Subscriptions" in the Azure portal |
| A GitHub account (an owner of the organization, if the repository belongs to an organization) | |

### Number of subscriptions

At least four (portal and pipelines, management, connectivity, security). One for identity (domain controllers and other identity infrastructure)
is not needed if there is nothing to put there.

A billing account has a limit on how many subscriptions it can hold (it differs by agreement type. In the Microsoft Customer Agreement
environment where this platform was verified, the limit was reached at five). Once it is reached, vending cannot create new subscriptions
(`SubscriptionCountReachedLimit`). In that case, vend to existing subscriptions, or ask Azure support to raise the limit.

## On screens

![The setup screens: connect GitHub, sign in, choose the settings and run, and the portal is created](../../portal/public/media/setup.en.gif)

Open the [introduction page](https://shuhei0720.github.io/alz-platform/) and press "Get started". It also works on a phone. The work continues even if you close the page.
Open it again in the same browser to see where it is (for up to 24 hours).

### 1. Connect a repository

1. Press "Create the repository on GitHub" and create your own repository. On GitHub's free plan, choose Public
   (protecting `main` and approvals before a deployment need a paid plan in a private repository). In a public repository, anyone can read the configuration files.
2. Press "Create the GitHub App". On GitHub, check the name and press "Create GitHub App". For a repository of an organization, enter the name of the organization first.
3. Press "Install on GitHub". Choose "Only select repositories", select only the repository you created and press "Install".
4. Back on the page, check the name of the repository and press "Use …". The workflow "Setup" starts in GitHub Actions of the repository.
   The page moves on in a minute or two.

The private key of the App is passed from the browser to "Setup" encrypted, and is imported into the key vault. It is left neither in the repository nor in the log.
When the setup is done, it is also deleted from the browser.

### 2. Sign in to Azure

1. Copy the code on the page, press "Open the Microsoft page" and enter it there.
2. Sign in with the Global Administrator account. "Microsoft Azure CLI" is shown (you sign in with the same Microsoft app as the Azure CLI).
3. Return to the setup page. If you can use two or more tenants, choose one.
4. If "Sign in once more" is shown, sign in again with the same account, using the new code.
   It is shown when the tenant asks for a sign-in made for that tenant (multifactor authentication, for example).
   In a tenant created with a personal Microsoft account, it is usually shown once.

If "Write the tenant" is shown, you are signed in, but the tenant to use could not be decided.
Write the name of the tenant (in the form `contoso.onmicrosoft.com`) or its ID in the open field, and press "Get a new code".
The name and the ID are in "Overview" of "Microsoft Entra ID" in the Azure portal.
To decide the tenant before you sign in, open "Use another account or another tenant" and write it in the same way.
The sign-in exists only in the memory of the "Setup" run. It is never passed to the introduction page, and is gone when the run ends.

### 3. Choose the settings

Choose the role of each subscription, the regions, the contacts, the budgets and the names. The primary region and the name prefix cannot be changed later.
Regions come from the pairs where deployment and removal have been verified (currently Japan East, with Japan West as the optional second region).
The contacts start with the address of the person who signed in. With a personal Microsoft account, the field starts empty
(the user name in the tenant is not an address that mail reaches). Write an address that mail reaches. The address is committed to the repository.
"Billing scope for new subscriptions" is already chosen if there is only one you can use. If there are two or more, you cannot
continue until you choose one. The same applies to "Domain of accounts created from the portal".
If you do not need them, choose "Do not use this". Without a billing scope, portal requests cannot create new subscriptions
and can only use ones prepared in advance. [OPS-004](OPS-004-vending.en.md) describes how to start using one later.
You can add regions and change the contacts and the budgets later on the Admin page of the portal. To change the roles of the subscriptions,
the display name of the top management group or the domain of accounts, change `config/platform.yaml` with a pull request and run seeding again
("Running again and changing settings" below).

Press "Check and continue". If there is a mistake, it is shown at the field.

### 4. Run

Press "Run". The following is done automatically.

| Step | What it does |
|:--|:--|
| Get the permissions for the work | Makes you Owner at the very top scope of the tenant, only for the duration of the work |
| Create the always-on part | Seeding (the same as the command `alzkit seed apply`) |
| Store the GitHub App key in the key vault | After this, the key in memory is no longer used |
| Remove the permissions for the work | Removes what was granted. Permissions that you already had are not removed |
| Write the settings to the repository | Puts the settings you chose and the result of seeding into `main` in one commit. If `main` is already protected, a button to create the pull request appears. Create it, and merge it once the check passes |
| Create the portal with the pipelines | Waits until the workflows "Landing zone" and "Portal" finish |
| Check that the portal responds | |

It takes about an hour in total. If it stops, the reason and the fix are shown; fix it and press "Retry". It continues from where it stopped.
If a setting is the cause, press "Change the settings". What you chose is still there.

### 5. Protect `main` and open the portal

1. Press "Protect main" (next section).
2. Press "Open the portal". The person who did the setup is the first platform administrator. Deploy the platform from the Admin page
   ([OPS-002](OPS-002-landing-zone-lifecycle.en.md)).

### Protect `main`

Press "Protect main" on the last screen of the setup or on the Admin page of the portal to open a page for this. An administrator of the repository does it.

1. Press "Start on GitHub", and press "Create GitHub App" on GitHub.
2. On the next page, choose "Only select repositories", select only this repository and press "Install".
3. "main is protected" appears. Press "Check again" on the Admin page of the portal, and it says "The initial setup is done".

This creates a throwaway GitHub App that is used only for this setting. Once it has set the rules in `.github/rulesets/main.json` of the repository,
it is removed from the repository automatically and its key is not kept. Its name stays in the list of apps on GitHub, and you can delete it with the link on the last page.
To set this up by hand, follow "To set it up by hand" on the Admin page of the portal and import the rules file on GitHub.

With `main` protected, getting a change into `main` requires a pull request and a passing check `Static checks`.
The check that limits changes the portal is involved in to the landing zone and team definitions and the settings changed in operation
(`config/settings.yaml`) only works when this is in place (10.5 of [DES-007](../design/DES-007-portal.en.md)). The portal is not given the permission to change this setting.

### Set reviewers on the GitHub environments (optional)

If you set the platform administrators as "Required reviewers" on the environments for apply (all except `plan`) under Settings → Environments
of the repository, an approval on GitHub is needed before each apply. The pipelines also work without it.

There is no need to restrict the branches that can use the identities that change Azure. The identities themselves only trust the jobs
that run the content of `main` (chapter 4 of [DES-002](../design/DES-002-control-plane.en.md)).

## With commands

You need `uv`, the Azure CLI and Owner of the tenant root (`/`) (a Global Administrator can turn on "Access management for Azure resources" under
"Properties" in Entra ID and assign it to themselves. Remove it when seeding is done).

### Write the settings

Copy this repository from the template and change two files to your own values.

| File | What to write | How to change it later |
|:--|:--|:--|
| `config/platform.yaml` | The top management group, the tenant, the subscriptions for the platform and the always-on part, the repository, whether new subscriptions can be created | Change it with a pull request and run seeding again |
| `config/settings.yaml` | Regions and address spaces, address reservations, budgets, contacts, notifications, common tags, the composition of the platform (profile and toggles) | "Admin" → "Platform settings" and "Platform configuration" in the portal (becomes a request). A pull request also works |

Delete what belongs to the original environment (on screens, this is done automatically).

- `config/seed.yaml` (the result of seeding the original environment. Seeding writes it again)
- The landing zone definitions in `config/landing-zones/` (subscriptions of the original environment)
- The team definitions in `config/teams/` (people of the original environment, and app registrations that trust the original repository)

If you do not use a subscription for identity, leave out `subscriptions` in `config/platform.yaml`, `budgets` in `config/settings.yaml` and
`subscriptions: [identity]` in `config/management-groups.yaml` for it.

The primary region (`role: primary`) cannot be changed after seeding (validation refuses settings that differ from what `config/seed.yaml` records).
Regions must be one of the pairs where deployment and removal have been verified (`VERIFIED_REGIONS` in `src/alzkit/config.py`).

### Run seeding

```bash
az login --tenant <tenant ID>
```

```bash
uv run alzkit lib generate
```

```bash
uv run alzkit validate --strict
```

```bash
uv run alzkit seed plan
```

```bash
uv run alzkit seed apply
```

`lib generate` rebuilds the definition of the hierarchy (`lib/architecture_definitions/`) from the settings you changed.
`seed plan` only reads, and lists what will be created, changed and deleted. `seed apply` takes a few minutes.
If it fails halfway, fix the cause and run it again. What is already there stays as it is.

- Platform subscriptions outside the management group hierarchy are moved directly under the top management group (`root_id`).
  Those already inside the hierarchy are not moved.
- On the first seeding, if a management group with an ID that becomes a top management group (`root_id` and
  `root_id`-canary) already exists and has contents (child management groups, subscriptions other than the platform's,
  policy assignments or custom definitions), seeding stops before it creates anything. The platform owns everything
  under its top management groups: with contents left in place, the checks of the deployment would stop at a management
  group they do not know, and the platform's policies would apply to subscriptions it does not know. An empty one is used as it is.
- If the MCSB assignment that Defender for Cloud places automatically (`SecurityCenterBuiltIn`) is still on a platform subscription,
  it is deleted ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).
- What is shown as "every run" (registering resource providers on the top management group) is requested every time, because there is no way
  to read the registration state. Requesting it repeatedly gives the same result.
- The app registration for signing in to the portal gets tenant-wide consent for the permissions that signing in needs
  (`openid`, `profile`, `email`) (chapter 12 of [DES-007](../design/DES-007-portal.en.md)).
- To create new subscriptions through vending, pass the billing scope once, the first time, with `--billing-scope <ID>`
  ([OPS-004](OPS-004-vending.en.md)).

### Commit the result and run the pipelines

`config/seed.yaml` is written. It holds IDs, a host name and the region of the always-on part. None of them are secret.
Open a pull request with it, the settings and the rebuilt files in `lib/`, and merge it into `main`.

The merge starts the workflows "Landing zone" and "Portal". The `bootstrap` stack creates the places for the state of the other stacks and
the role assignments, and the portal is deployed. The stacks of the platform are only planned until the platform is deployed; nothing is created.
The URL of the portal is `portal_hostname` in `config/seed.yaml` (`uv run alzkit ci portal-url` also shows it).

### Create the GitHub App

The portal acts as a GitHub App to turn requests into pull requests and to start deploying and destroying the platform (7.1 of [DES-007](../design/DES-007-portal.en.md)).

1. Open the portal. The person who ran seeding is the first platform administrator. Also sign in to GitHub as the owner of the repository
   (an owner of the organization for a repository of an organization. Set `github.owner_type` in `config/platform.yaml` to `Organization` first).
2. "Admin" in the menu → "Create the App on GitHub". On GitHub, check the name and press "Create GitHub App".
   You return to the portal, which says "The GitHub App was created".
3. "Install on GitHub". On GitHub, choose "Only select repositories", select only this repository and press "Install".
4. Do "Protect `main`" above. With the GitHub CLI, the following command run by an administrator of the repository does the same.

   ```bash
   gh api -X POST repos/<owner>/<repository>/rulesets --input .github/rulesets/main.json
   ```

## What to rewrite when you publish the repository

The following links point to the original repository and environment. They do not affect how anything works.

- `README.md` and `README.ja.md` (the CI badge and the links to the introduction page)
- `SECURITY.md`, `SECURITY.ja.md`, `.github/ISSUE_TEMPLATE/config.yml` (where to report vulnerabilities)
- `portal/src/template.ts` (the URL of the introduction page, and the template that the setup screens copy)

To have the introduction page as your own too, make the repository a "template" and set the Source under Settings → Pages to "GitHub Actions".
The workflow "Portal" publishes what is on `main`.

To run the sample app (`samples/`), change the application ID in `samples/sales-portal/app.yaml` to that of the app
created in your environment ([samples/README.md](../../samples/README.md)).

## Check

If the Admin page of the portal says "The initial setup is done", it worked. To check in detail with commands:

```bash
uv run alzkit seed plan                                   # changes needed: 0
uv run pytest --live tests/spec/test_tenant.py tests/spec/test_bootstrap.py
```

## When things go wrong

| What happens | Cause and fix |
|:--|:--|
| The setup page says "Sign in once more" | It is not a failure. The tenant asks for a sign-in made for that tenant (multifactor authentication, for example). Sign in with the same account, using the new code |
| The setup page says "Write the tenant" | You are signed in, but the tenant to use could not be decided. Write the name or ID of the tenant in the open field, and press "Get a new code" (see "2. Sign in to Azure") |
| The setup page says "Could not sign in" | The name of the tenant is wrong, or your company (Conditional Access) blocks signing in with a code. If it is blocked, use "With commands" |
| The setup page says "The work ended before it finished" | There was no activity for an hour, or the run was stopped on GitHub. Press "Start again" and sign in again. What already exists in Azure is used as it is |
| You pressed "Set up another environment" by mistake | Nothing was deleted. Press "Go back to that page" on the first page (for up to 24 hours) |
| The setup page says that an earlier "Setup" is still running | One that was started in another browser is running. To continue it, open that browser. To give it up, press "Stop it and start again" |
| It stops at "Get the permissions for the work" | You are not a Global Administrator, or preparing management groups takes time. Check your role in Entra ID, wait a little and press "Retry" |
| "The permissions at the top of the tenant … are still there" appears | Press "Retry", and they are removed at the end. If you do not continue, remove them by hand: in the Azure portal, set "Access management for Azure resources" under "Properties" of Entra ID to "Yes" and reopen the portal; in "Access control (IAM)" of the management group "Tenant Root Group", delete your own "Owner" (scope `/`); finally set "Access management for Azure resources" back to "No" |
| "You cannot assign roles in the billing scope you chose" appears | You are not its owner. With "Change the settings", choose a billing scope that you own, or "Do not use this". Its owner can grant the role later with a command (`uv run alzkit seed apply --billing-scope <ID>`) |
| "The management group … already exists and is not empty" appears | A management group with the same ID as "Prefix of resource names" is already used for something else. Choose another prefix, or, under "Management groups" in the Azure portal, move its subscriptions out and delete its child management groups and policies, then retry. An empty management group is used as it is |
| Many jobs are "skipped" in a repository that was just copied | This is normal. While the settings are not its own yet, the jobs that connect to Azure are skipped |
| "Administration" shows "The state of the initial setup cannot be checked right now" | The portal cannot reach the key vault or GitHub. Right after the portal is deployed, wait a few minutes for the roles to take effect. If it continues, check that `bootstrap` in the "Landing zone" workflow succeeded (role assignments to the portal's identity) |
| "Could not create the GitHub App" is shown | More than one hour passed since you started, or you came back from a different screen. If the App was created in GitHub's Settings → Developer settings → GitHub Apps, delete it and start again |
| "The owner of the GitHub App is not the owner of the repository" is shown | You were signed in to GitHub with a different account. Delete the App that was created, sign in as the owner of the repository, and start again. For an organization's repository, check `github.owner_type` |
| "Could not import the key of the GitHub App into the key vault" is shown | The role `<root_id>-portal-signing` is not assigned to the portal's identity, or has not taken effect yet. Delete the App that was created, wait a few minutes, and start again |
| GitHub says "Name is already in use" | An App with the same name exists somewhere on GitHub. Change the name on the GitHub screen and create it (any name works) |
| "The App is not found on GitHub" is shown | The App was deleted on the GitHub side. Do "Create the GitHub App" above from the beginning. The key is replaced with a new one |
| Installed, but still at step 2 | This repository is not included in the installation. Add the repository in GitHub's Settings → Applications → the App you created → Configure |
| Protecting `main` is refused with a 403 that says "Upgrade to GitHub Pro" | The repository is private and is on GitHub's free plan. Make the repository public, or upgrade the plan |
| Protected it, but still "main is not protected" | Check that the ruleset is "Active" and that its target is the default branch. The check name is `Static checks` (the job name in `.github/workflows/ci.yaml`). Branch protection in the old style (the Branches screen) does not count |
| An apply job fails with `AADSTS7002131` | The identities that can change Azure only trust the jobs of `terraform.yaml` on `main`. Check that it was not started from a branch and that the workflow file name was not changed. If the repository's name or owner changed, fix `config/platform.yaml` and seed again |

## Running again and changing settings

Seeding can be run any number of times. Settings changed by hand go back to what they should be.
Run it again in these cases.

- You changed `config/platform.yaml` (subscriptions, repository, whether new subscriptions can be created, and so on).
  It is not needed for changes to `config/settings.yaml` (the pipeline applies them).
- What seeding creates changed (a change to `src/alzkit/seed.py` or `src/alzkit/seed_resources.py`). `seed plan` shows the difference.
  New things are created before unneeded ones are deleted. Run it before merging into `main`
  (the pipeline after the merge assumes the new permissions).

### Start using Sentinel

The toggle `sentinel` (on in `production`) creates a workspace for Sentinel, and the Entra ID logs are sent there too
([ADR-0040](../adr/ADR-0040-sentinel.en.md)). After the deployment, an administrator of the tenant opens "System → Settings → Microsoft Sentinel → Workspaces"
in the Defender portal (`security.microsoft.com`), connects the workspace `law-<root_id>-sentinel-<region>` and makes it the primary workspace.
Alerts of Defender for Cloud then become incidents in Sentinel. There is no API for this, so it is the only step done by hand.

### Removing a platform subscription

Before removing a subscription from `subscriptions` in `config/platform.yaml`, delete that subscription's budget
(`budget-<root_id>-<name>`) by hand. After it is removed, the pipeline identities lose their permissions on that
subscription, so the budget cannot be deleted and apply fails
(this happened in the live environment).

```bash
az rest --method delete \
  --url "https://management.azure.com/subscriptions/<subscription ID>/providers/Microsoft.Consumption/budgets/budget-<root_id>-<name>?api-version=2024-08-01"
```

If it was already removed first, delete the budget with the same command, then rerun the failed job.

## Delete everything

Only when you stop using it. First, destroy the platform with "Admin" → "Destroy the platform" in the portal, with "Also delete what normally stays" selected
([OPS-002](OPS-002-landing-zone-lifecycle.en.md)).

### On screens

1. On GitHub, open "Actions" → "Setup" → "Run workflow" of the repository. Enter the ID of the top-level management group (`root_id`) in `remove`
   and press "Run workflow". Leave `key` empty.
2. Open the run that started, and sign in as a Global Administrator with the URL and the code shown in the log of "Remove".
3. It takes about 30 minutes. If the platform remains, nothing is deleted, and the run ends with the names of what remains
   (if only a locked log archive remains, it is left behind and the work goes on).
   If it stops partway, the top of the run page (Annotations) shows the reason and what to do next. Fix the cause and run it again with the same input:
   what is already deleted is skipped and the work continues. Even when the run is cancelled, the permissions granted only for the work are removed before it ends.
4. On GitHub, delete the App of the portal (Settings → Developer settings → GitHub Apps → the App → Advanced → Delete).
   Delete the repository too if you do not need it. If you keep it, disable Actions (the daily runs would keep failing).

### With commands

Sign in as Owner of the tenant root (`/`) and run the following. Without `--confirm` it only lists what would be deleted and deletes nothing.
It refuses while parts of the platform (such as the log archive) are left. To go on and leave them behind, add `--leave`. If only a locked log archive
is left, it does not refuse, because no one can delete it: the archive is left behind and the work goes on.

```bash
uv run alzkit seed remove
```

```bash
uv run alzkit seed remove --confirm <root_id>
```

### What is deleted and what stays

| Deleted | Stays |
|:--|:--|
| The top management groups (`<root_id>`, `<root_id>-canary`) and the settings of management groups (kept if the place for new subscriptions points to another management group) | The subscriptions themselves (they move to the top of the tenant) and the resource provider registrations |
| The resource groups of the portal, the storage for state and the CI identities | The key vault (it stays "deleted" for 7 days. During that time the same name cannot be created again. It can be recovered) |
| Role assignments given to the CI identities and the portal, custom roles, the billing role | The default user permissions of the tenant (the original values are unknown, so they are not put back) |
| The app registration for signing in to the portal, the identities of the agents in Entra ID and their blueprints, the budget of the always-on part, and the team groups and app registrations left in the "deleted items" | `NetworkWatcherRG` (created by Azure automatically. It costs nothing) |
| | The repository and the App on GitHub |
| | A log archive whose retention is locked (`rg-<root_id>-archive-<region>`). When the retention period ends, the logs in it are deleted automatically and you can delete it in the Azure portal. To set up again in the same subscriptions before that, choose another `root_id` (the names collide) |
