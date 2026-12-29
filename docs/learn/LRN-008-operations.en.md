---
id: LRN-008
title: Operations
status: approved
updated: 2026-12-29
summary: What runs by itself and what people decide, notifications, deploy and destroy, keeping current
minutes: 40
source_hash: "35869b6659a4"
---

# Operations

This platform is used through user self-service, and it is built to keep the routine work of platform administrators as small as possible.
This chapter explains, with the pipelines and the code, what runs by itself and what is left to people, what to do when a notification
arrives, what to wait for when the platform is deployed and destroyed, and how to keep the platform up to date. It also covers the reason for
each rule, so that operators can decide on their own.

## What you will learn in this chapter

- You can explain where the line is between what runs by itself and what people decide, and why
- You know what to do for each scheduled run and each kind of Issue it opens
- You can explain the order of deploying and destroying the platform, and what to wait for around them
- You know how the side that uses a part lets go before the part is removed, and when to run seeding again
- You know how to keep the ALZ library, providers, API versions, agent models and the English documents up to date

Prerequisites: LRN-001 (the big picture and the philosophy), LRN-005 (vending and teams), LRN-006 (pipelines and identities).

## 1. People's work and automatic work

The operations policy is in chapter 1 of [OPS-003](../operations/OPS-003-operations.en.md). The main points are:

- People do only what needs judgment: approving requests, responding to notifications, checking updates.
- People's operations are completed in the portal. The only thing left outside the portal is the one-time initial setup.
- Whatever a fixed procedure can handle runs by itself: deployment, remediation, drift detection, update checks, expiry warnings.
- Nothing is reported when all is well. Only failures and things that need a person's judgment are reported.
- Azure is not changed by hand. Changes are made through configuration files and PRs. What is changed by hand is put back to the configuration by the daily scheduled run.

The last rule is the foundation of operations. The source of truth for the state of Azure is the configuration in the repository; if you fix
Azure by hand, it comes back the next day. What you want to change goes into a PR, or a portal request (which becomes a PR).

The work left to people is as follows (a shortened version of the table in chapter 2 of OPS-003).

| Work | When | Where |
|:--|:--|:--|
| Approving requests and answering questions | When they arrive | The portal's Home and "Requests" |
| Responding to notifications | When they arrive | The table in chapter 3 |
| Checking updates | At most once a week | Update PRs and Issues (chapter 8) |
| Deploying and destroying the platform | When needed | The portal's "Administration" (chapter 5) |
| Changing platform settings and configuration | When needed | A request from the portal's "Administration" (LRN-009 (portal operations)) |
| Checking platform-wide recommendations | When needed | The portal's "Administration" → "See recommendations" |
| Connecting to on-premises | When adding a connection | The Azure portal. It needs the other side's details and secrets, so a person builds what lies beyond the gateway |
| Extending the retention of the log export destination | When the period required by regulation changes | It cannot be undone, so a person decides and runs it (chapter 2 of OPS-003) |
| Preparing to vend an existing subscription | At that time | Move it under the top-level management group, and assign Owner to the vending identity. The commands are shown on the request's screen |
| Taking in the template's changes | When needed | The portal's "Administration" → "Take in the template's changes" |
| Initial setup | Once, at the start | Chapter 9 |

Apart from these, there is no work to do on fixed days.

## 2. What runs by itself

### 2.1 The list

| Trigger | What runs | Workflow |
|:--|:--|:--|
| PR | Static checks, unit tests, plan, plan checks | `ci.yaml`, `landing-zone.yaml`, `vending.yaml`, `portal.yaml` |
| Merge into `main` (landing zone and team definitions) | Apply to the landing zones whose definitions changed, and live specs | `vending.yaml` |
| Merge into `main` (changes that concern the platform: stacks, settings, the validation tool, workflows and so on) | Apply to the always-on part. If the platform is deployed, apply to all stacks, remediation and live specs | `landing-zone.yaml` |
| Merge into `main` (changes that concern the portal: screens, API, documents, settings and so on) | Screen tests, building and deploying a release, checking the deployed portal | `portal.yaml` |
| Daily at 03:37 | Drift detection with an apply that puts things back to the configuration, remediation, live specs, checking exemption expiry | `landing-zone.yaml` |
| Mondays at 09:00 | Dependency update PRs (GitHub Actions, Python and npm packages, Terraform providers) | Dependabot (`.github/dependabot.yml`) |
| Mondays at 09:17 | Version checks, agent model checks, English document checks | `updates.yaml` |
| When the platform, vending or portal pipeline fails on `main` | Runs the failed jobs again, up to twice. A failed Terraform apply has already been retried up to twice inside the apply job | `retry.yaml` |
| Mondays at 10:41, and merges that change agents | Agent evaluation | `agents.yaml` |
| Mondays or daily at 08:17 (the configured frequency) | Scheduled notifications | The portal's scheduled job |
| Any time | Budget overruns and forecasts, service health, AMBA alerts | Azure (e-mail) |

Times are Japan time. While the platform is not deployed, the daily run changes nothing.

Live specs are the tests in `tests/spec/` that read the real Azure and check that it matches the configuration. Even when an apply succeeds,
they fail if values on the Azure side differ from the configuration.

### 2.2 The daily run

The daily run is the scheduled run of the platform pipeline.

```yaml
  schedule:
    - cron: "37 18 * * *" # daily at 03:37 (Japan time)
```

(Lines 60 to 61 of [.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml))

What it does is decided by `landing_zone_mode` in [src/alzkit/ci.py](../../src/alzkit/ci.py).

```python
    if event in ("push", "schedule"):
        mode = "apply" if deployed() else "plan"
    elif event == "workflow_dispatch" and action == "deploy":
        mode = "apply"
    elif event == "workflow_dispatch" and action == "destroy":
        mode = "destroy"
    else:
        mode = "plan"

    if mode != "plan" and ref != MAIN_REF:
        raise Refused(f"デプロイと削除は main からだけ実行できます（今のブランチ: {ref}）")
```

(Lines 324 to 334 of [src/alzkit/ci.py](../../src/alzkit/ci.py))

Whether the platform is deployed is decided by whether the state of the `policy` stack holds resources (`platform_deployed` in the same file).
`policy` comes just before the vendings in a deploy and just after them in a destroy. A platform whose deploy or destroy stopped part-way
does not look deployed, so the daily run only plans. Checking the stack that is deployed first would make the daily run create again a platform
whose destroy stopped part-way (that stack is destroyed last). A person decides what happens next by choosing deploy or destroy.

If the platform is deployed, the daily run applies to all stacks. If there is no drift, nothing changes. If there is drift, it puts things back
to the configuration and then opens a drift Issue. After the `policy` apply, remediation tasks run for policies that remediate automatically
(DeployIfNotExists and Modify) (`uv run alzkit policy remediate`).

```mermaid
flowchart TD
  S["Daily at 03:37"] --> D{"Is the platform deployed?"}
  D -->|No| P["Plan only"]
  D -->|Yes| A["Apply to all stacks<br/>canary hierarchy, then production, then landing zones"]
  A --> R["Remediation of auto-remediating policies"]
  R --> T["Live specs"]
  T --> I["Report<br/>Issues for failures and drift"]
  S --> X["Exemptions<br/>Issue for exemptions near expiry"]
```

### 2.3 Weekly checks

```yaml
on:
  schedule:
    - cron: "17 0 * * 1" # Mondays at 09:17 (Japan time)
  workflow_dispatch:
```

(Lines 8 to 11 of [.github/workflows/updates.yaml](../../.github/workflows/updates.yaml))

This workflow has three jobs.

| Job | Command | What it checks | Issue label |
|:--|:--|:--|:--|
| Versions | `uv run alzkit versions check` | Azure API versions in `.tf`, the ALZ and AMBA libraries, Terraform, uv, TFLint | `updates` |
| Agent models | `uv run alzkit models check` | New versions, successors, retirement plans and unit prices of agent models | `agent-models` |
| Translations | `uv run alzkit docs translations` | Documents with no English version, and outdated translations | `translations` |

For what Dependabot watches (packages and providers), Dependabot opens update PRs. It does not propose versions published less than 7 days ago
(`cooldown` in `.github/dependabot.yml`).

## 3. Issues, and what to do for each

Notifications arrive as GitHub Issues. There is one Issue per kind; its body is rewritten when the situation changes, and it closes by itself when
resolved. A shared action, [.github/actions/report/action.yaml](../../.github/actions/report/action.yaml), opens and closes them.
The body of a failure Issue contains the failed jobs, the run log, and a pointer to chapter 4 of OPS-003. You receive Issue notifications by watching the repository.

| Label | Meaning | What to do |
|:--|:--|:--|
| `landing-zone-failure` | In the platform pipeline, an apply, a remediation or a live spec failed | If it is still failing after the automatic retries, read the run log. If it is a temporary failure, rerun the failed job. If the configuration is wrong, fix it with a PR |
| `vending-failure` | In the vending pipeline, an apply or a live spec failed | The same. A landing zone that is still broken is applied again by the daily run |
| `portal-failure` | In the portal pipeline, the deployment to `main` or the check of the deployed portal failed | If it is still failing after the automatic retries, read the run log. If it is a temporary failure, rerun the failed job. If a screen test failed, fix it with a PR |
| `updates-failure` | The weekly check for updates itself failed midway | Read the run log. If it is a temporary failure, run "Updates" in Actions again |
| `landing-zone-drift` | The daily run found a difference between the configuration and Azure, and put it back | Check in the plan what had changed. Tell whoever changed it by hand to change it with a PR. If the same drift appears every day, it is a change on the Azure side, so adjust the configuration |
| `updates` | A pinned version has a newer version | Run `uv run alzkit versions update` and open a PR |
| `agent-models` | A model has a new version or a successor, retirement is near, or the unit price differs | Open a PR that fixes `config/agents.yaml` |
| `agent-evaluation` | The agents failed the evaluation | Look at the failed questions and the reasons, and decide whether to fix the instructions, the tools or the model |
| `exemptions` | There are exemptions within 30 days of expiry, or past it | To continue, open a PR that extends the expiry; to stop, open a PR that deletes the item |
| `translations` | There are documents with no English version, or outdated translations | Chapter 7 |

Some failure Issues are not fixed by themselves, because the cause does not show up as a plan difference. If per-subscription settings that are
placed by overwriting (sending the activity log, Defender for Cloud plans and contacts) are deleted from outside, the live specs fail.
In that case, open a PR that increases the re-placement number (`placement`) in
[modules/subscription-settings/main.tf](../../modules/subscription-settings/main.tf) by one. The next run places them again in every subscription.

## 4. Notices, scheduled notifications and e-mail

### 4.1 Scheduled notifications

Scheduled notifications collect high-risk items per subscription and rewrite the "Notices" on the portal's Home
([src/alzportal/notices.py](../../src/alzportal/notices.py), 9.4 of [DES-007](../design/DES-007-portal.en.md)).
The reasons for this design are in [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md).

| Topic | Rule |
|:--|:--|
| Items collected | Defender for Cloud recommendations of "High" severity, non-compliance with policies marked as important in the settings, landing zone exemptions within 30 days of expiry or past it, and what the pipelines cannot clean up after parts are switched (backups that remain after automatic VM backup is disabled) |
| Frequency | `notifications.frequency` in `config/settings.yaml` (`weekly` or `daily`). Both at 08:17 |
| What runs | The Container Apps job `caj-<root_id>-notify`, which runs `python -m alzportal notify`. It is not retried (so that the same e-mail does not arrive twice) |
| Recipients | For vended subscriptions, the definition's `owner`; for platform subscriptions, `contacts.security` |
| E-mail | When `notifications.email` is on. One e-mail per recipient. Sent in Japanese ("What does not change" in [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md)) |
| Sending limits | An Azure-managed domain allows 5 e-mails per minute and 10 per hour. It waits 13 seconds between e-mails and keeps sending for at most 3 hours per run ([src/alzportal/mail.py](../../src/alzportal/mail.py)) |
| Records | Each run records its result and the recipients it could not reach. A run still unfinished after 4 hours is shown as "Stopped partway" |

Platform administrators check the settings and the run records in the portal's "Administration" → "Scheduled notifications", and can use
"Run now" and "Test email". The settings are changed with a "Platform settings" request.

![Notices, and the settings and records of scheduled notifications](../../portal/public/media/notices.en.gif)

### 4.2 E-mail sent directly by Azure

| Notification | Recipients | What to do |
|:--|:--|:--|
| Budget overruns and forecasts | `contacts.platform_alerts` for the platform, `owner` for landing zones | Check what grew on the portal's cost screen. Billing does not stop |
| Service health | The same | Check the impact on the platform |
| AMBA alerts (when `amba` is on) | The same as service health | For a platform subscription, investigate that resource. Unneeded alerts are not created if you tag the resource `MonitorDisable` (value `true`) |

## 5. Deploying and destroying the platform

### 5.1 Deploy order

Deploying the platform starts when you press "Deploy the platform" in the portal's "Administration". The portal only starts the platform
pipeline (`landing-zone.yaml`) with `action` set to `deploy` ([src/alzportal/pipeline.py](../../src/alzportal/pipeline.py)).

```mermaid
flowchart LR
  B["bootstrap<br/>always-on part"] --> MC["Canary<br/>management groups"]
  MC --> PC["Canary<br/>policies"]
  PC --> MG["Management groups"]
  MG --> LA["Log export destination"]
  LA --> MA["Management"]
  MA --> CO["Connectivity"]
  CO --> PO["Policies<br/>(and remediation)"]
  PO --> EN["Teams"]
  EN --> LZ["Landing zones<br/>(one each)"]
  LZ --> PU["Reservation purchases"]
```

For each stack, a plan, plan checks, an apply and live specs run. If any fails, the stacks after it do not run.
From nothing, the whole run takes about an hour and a half with `free`, and one to two hours longer with `production`. If it fails partway, fix the cause and deploy again. What is already built stays, and it continues from there.

Applying to the canary hierarchy first was decided in [ADR-0027](../adr/ADR-0027-canary-first.en.md). Changes to management groups and policies
affect every subscription. Checking them first in a separate hierarchy with the same shape as production stops a broken change before it reaches production.
Putting the policies after management and connectivity was decided in [ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md). This is so that
the resources the policies refer to (created by the management and connectivity stacks) exist first, and so that, since destroy runs in reverse,
policies that deny deletion disappear before the platform resources.

![Deploying and destroying the platform from the Administration screen](../../portal/public/media/deploy.en.gif)

### 5.2 Destroy order, and what stays

Destroy runs in this order: landing zones → policies → connectivity → management → management groups → canary policies → canary management groups.
Finally, the `verify-destroyed` job checks with `tests/spec/test_tenant.py`, `test_destroyed.py` and `test_bootstrap.py` that nothing is left and that the
always-on part is intact.

Some things are not destroyed. Those marked * are deleted when "Also delete what normally stays" is chosen.

| What | Why it stays |
|:--|:--|
| The always-on part (state, CI identities, top-level management groups, portal) | The foundation that the pipelines and the portal run on. Not part of the destroy jobs |
| The `log-archive` stack (log export destination) * | Audit logs. A rebuilt platform keeps using it. If locked, it cannot be deleted until the retention period ends ([ADR-0042](../adr/ADR-0042-log-archive.en.md)) |
| The `entra` stack (teams and app registrations) * | Deleting a group loses its members and role assignments for good |
| The `purchases` stack (reservations) | Reservations cannot be undone. A rebuilt platform must not count them twice |
| The subscriptions themselves | Vending only creates subscriptions; it never deletes them |

Which platform stacks stay is decided by `destroy` in [config/stacks.yaml](../../config/stacks.yaml).

### 5.3 What to wait for

Around deploying and destroying there are several "waits". There is no single fixed wait; each has its own reason.

| Wait | Where it is decided | Reason |
|:--|:--|:--|
| While a deploy or destroy is running, the next one cannot start | `src/alzportal/pipeline.py`. The workflow's `concurrency` also makes runs on the same branch go one at a time | If two changed Azure at the same time, the result would be undefined |
| While the vending pipeline is running on `main`, a destroy cannot start | The same | What the destroy deletes would be re-created by the vending apply and stay |
| You may deploy again right after a destroy | The live specs wait up to 35 minutes | After the activity log settings are placed or deleted, Azure may return the old content for about 30 minutes ([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)) |
| 14 days after deletion | Azure's behavior | The operations log workspace comes back, with its logs, if it is re-created under the same name |
| 7 days after deletion | Azure's behavior | A key vault stays "deleted" and cannot be re-created under the same name |
| 30 days after deletion | Azure's behavior | An app registration stays in "Deleted items", and no app can be created with the same unique name (the entra stack deletes it completely before creating) |

Confirming a destroy requires entering the top-level management group ID (`root_id` in `config/platform.yaml`). It is checked in three places: the screen, the API and the workflow.

> **Try it**: To only see the differences between the configuration and Azure without changing anything, run "Landing zone" in Actions by hand with `action` set to `plan`.
> With the GitHub CLI, that is `gh workflow run landing-zone.yaml --ref main -f action=plan`. It can be run from any branch.

## 6. Before a part is removed, the side that uses it lets go

When toggles remove parts, as when going back from `production` to `free`, the deletion order is the reverse of the creation order. Unless the side
that uses a part lets go first, Azure refuses to delete it. For example, a DDoS protection plan cannot be deleted while VNets are associated with it,
and even if you remove them, a policy associates them again.

[ADR-0047](../adr/ADR-0047-detach-before-removal.en.md) decided that, before the management and connectivity stacks are applied, the side that uses
a part lets go (`uv run alzkit detach <side>`, [src/alzkit/detach.py](../../src/alzkit/detach.py)).

| Side | Identity | What it lets go of |
|:--|:--|:--|
| `policy` | governance | Stops enforcing the assignments being removed. Deletes role assignments scoped to the DDoS plan |
| `landing-zones` | vending | Removes landing zone VNets from the DDoS plan. Deletes ruleset links other than the hubs', and `rcg-lz-*` |
| `connectivity` | connectivity | When a gateway is removed, applies the setting that stops spokes from using the hub's gateway. Removes hub VNets from the plan |

- What to let go of is decided from the toggles and the actual state of Azure. When no part is being removed (normally), it does nothing.
- The plan job (with the read-only identity) shows what will be let go (`--dry-run`). In the job log, the steps "What the policies detach" and
  "What the landing zones detach" show at PR time what will be let go. If there is nothing, the detach jobs do not run.
- Until a policy change has spread through Azure, a VNet that is removed is associated again. It retries every minute, for up to 30 minutes, until it stays removed.
- In a change that removes parts, the landing zones' internet egress and name resolution stop until the vending stack has finished (chapter 2 of OPS-003).

## 7. Keeping the English documents current

The source of a document is Japanese, and the English version is `<name>.en.md` in the same directory ([ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md)).
The front matter of the English version holds a hash of the Japanese body at the time of translation (`source_hash`).

| Command | What it does |
|:--|:--|
| `uv run alzkit docs check` | Fails for documents with no English version. Checks that the English version has the same ID and status as the Japanese one, and links to English versions. Outdated translations are reported as warnings |
| `uv run alzkit docs translations` | Lists documents with no English version and outdated translations (the source of the weekly `translations` Issue) |
| `uv run alzkit docs translated <English file>` | Rewrites the `source_hash` of a fixed English version to the hash of the current Japanese body |

When you fix a Japanese document, fix the English version as well, in the same PR or in response to the `translations` Issue, and run `docs translated`.
The hash is never written by hand. The documents at the repository root (README, CONTRIBUTING, SECURITY, MAINTAINING) have English as `<name>.md` and
Japanese as `<name>.ja.md`; they are not tracked by hash, and both are fixed in the same PR.

The portal's screens can also be switched between Japanese and English (ADR-0048). The text of a screen is written in the file that uses it, Japanese and English side by side.
How to use it is covered in LRN-009 (portal operations).

## 8. Keeping versions current

### 8.1 What to update, and how

| What | Notification | How to update |
|:--|:--|:--|
| GitHub Actions, Python and npm packages, Terraform providers | Dependabot PRs | Merge if the checks pass |
| Azure API versions in `.tf` | `updates` Issue | Rewrite them with `uv run alzkit versions update` and open a PR |
| ALZ and AMBA libraries (`lib/alz_library_metadata.json`) | The same | The same. See 8.2 below |
| Terraform, uv (`.github/actions/setup/action.yaml`), TFLint (`.github/workflows/ci.yaml`) | The same | The same |
| Agent models | `agent-models` Issue | Open a PR that fixes `config/agents.yaml` |

What is checked, and where each is written, is in [src/alzkit/versions.py](../../src/alzkit/versions.py). Preview API versions are not used.
The only exceptions are types with no stable version, and types whose reason is written in `versions.py`.

Dependabot PRs do not produce a plan. This keeps Dependabot from using an identity that can read Azure. To see the differences of a provider
update before merging, run the platform workflow by hand with `plan` on that branch.

### 8.2 Updating the ALZ library

The ALZ (Azure Landing Zones) library is a collection of management group archetypes and policy definitions. The reference to it is pinned.
After updating it with `alzkit versions update`, check the following ([MAINTAINING.md](../../MAINTAINING.md)).

- The plans of `policy` and `policy-canary` show the definitions and assignments that are added and removed
- The assignment names used in `config/policy.yaml` exist in the library (if not, the plan fails)
- In the library's release notes, check for renamed and retired items, and fix the overrides in `lib/`

When merged, it is applied to the canary hierarchy first, and applied to production after the live specs pass.

### 8.3 Agent models

Model versions are pinned, and the only automatic change is on the retirement date of that version. To change, open a PR that rewrites
`version` or `name` in `config/agents.yaml` (and also `agents`, for the agents that use it, and `judge` for the evaluation). When merged, the portal
pipeline evaluates with the questions in `tests/agents` before deploying, and deploys only what passes. The evaluation asks the real model,
so one run costs a few tens of yen.

GitHub stops scheduled runs when a repository has had no activity for 60 days. If they stop, turn them back on in the Actions screen.

## 9. Initial setup, and running seeding again

### 9.1 Seeding

Seeding is the operation that creates, with a person's permissions, the minimum the pipelines need before they can run on their own
([src/alzkit/seed.py](../../src/alzkit/seed.py), [OPS-001](../operations/OPS-001-initial-setup.en.md)). Because it creates the very place
that holds the state, it is not managed by Terraform. Running it any number of times gives the same result.

The main things it creates:

- Storage for the state, and a policy that prevents deleting it
- The CI identities that need permissions only a tenant administrator can grant (`plan`, `bootstrap`, `directory`, `management` and `vending`), and the portal identity
- Microsoft Graph permissions (only a tenant administrator can grant them), and the tenant's default user permissions
- The top-level management groups, and tenant-wide management group settings
- The portal's resource location, its sign-in app registration, and the key vault that holds the GitHub App's key
- The home of the agents (Foundry), and the shared and administrator projects
- The record of the billing scope and the billing role, for when vending creates new subscriptions

### 9.2 Initial setup steps

| Step | What to do |
|:--|:--|
| 1 | Open the [introduction page](https://shuhei0720.github.io/alz-platform/) and press "Get started" |
| 2 | Create your own repository from the template, and create and install a GitHub App. The workflow "Setup" starts in the repository |
| 3 | Sign in to Azure by entering the code on the page in a Microsoft page |
| 4 | Decide the settings and press "Run". Seeding, the commit of the settings, and the first pipelines (`bootstrap` and the portal) run in order |
| 5 | Press "Protect main", and create and install the App on GitHub. Then press "Open the portal" |
| Optional | Set approvers for the apply in the GitHub environments |

The same can be created with commands (`uv run alzkit seed apply`). The code that runs inside is the same ([ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)).

The key the portal's identity uses to operate GitHub has no expiry. It cannot be taken out of the key vault, so it is not rotated on a schedule.
If the App is deleted in GitHub, "Administration" guides you to create it again.

### 9.3 When to run it again

Run seeding again in these cases:

- When `config/platform.yaml` changed (subscriptions, repository and so on). It is not needed for changes to `config/settings.yaml`
- When what seeding creates (`src/alzkit/seed.py` and `src/alzkit/seed_resources.py`) changed. Run it before merging into `main` (the pipelines after the merge assume the new permissions)

The primary region and its short name cannot be changed after seeding. They are part of the location and names of the always-on part, and the
validation does not accept settings that differ from the record in `config/seed.yaml`.

## 10. Costs to watch

The amounts are the December 2026 list-price estimates written in the documents. Check them against the actual bill.

| What | Estimate | Source |
|:--|:--|:--|
| The `free` platform | About 65–75 dollars a month, plus about 5 dollars per landing zone (about 20 dollars with a VNet) | [README.md](../../README.md) |
| The `production` platform (two regions) | About 8,200 dollars a month, plus log usage | The same |
| AVNM | About 15 dollars a month per VNet with the configuration applied | Chapter 11 of [DES-005](../design/DES-005-network.en.md) |
| Azure Firewall (Standard, two regions) | About 1,830 dollars a month, plus the data processed | The same |
| DDoS network protection | About 2,940 dollars a month per plan | The same |
| Log ingestion | 3.34 dollars per GB. The first 5 GB each month are free | Chapter 2 of [DES-004](../design/DES-004-management.en.md) |
| Portal | 0 while unused (replicas scale down to 0) | Chapter 2 of [DES-007](../design/DES-007-portal.en.md) |
| Agent evaluation | A few tens of yen per run | Chapter 3 of OPS-003 |
| The sample virtual machine | About 13 yen per hour | [samples/README.md](../../samples/README.md) |

- For the toggles that cost money, what the cost is for is written in the schema (`x-cost` in `schemas/toggles.schema.json`), and it is also shown
  on the portal's "Platform configuration" screen.
- While the platform is destroyed, the platform parts cost nothing. The log export destination and purchased reservations remain.
- When a budget alert for the management subscription arrives, check which tables grew in ingestion in the workspace's `Usage` table.

## 11. MAINTAINING and SECURITY

At the repository root there are two short documents for maintainers.

[MAINTAINING.md](../../MAINTAINING.md) is a short version of chapters 3 and 8 of this chapter, plus the rules for changes and releases.

- Make changes by creating a branch from `main` and opening a PR. "Static checks" must pass
- Record decisions that change the design as a new ADR in `docs/adr/`
- For changes that users or operators will notice, add one line under **Unreleased** in `CHANGELOG.md`
- There are no release branches. A release is a tag on `main` (`vYYYY.MM.DD`), not a deployment step (what is deployed is `main`)

[SECURITY.md](../../SECURITY.md) explains how to report vulnerabilities and what is in scope.

- Only the latest commit of `main` is in scope
- Do not file security problems as public Issues. Use GitHub's private reporting (Security → Report a vulnerability). The first reply comes within 7 days
- As design that limits damage, it lists: keeping no secrets ([ADR-0010](../adr/ADR-0010-no-secrets.en.md)), identities that change Azure trust only
  jobs that run the content of `main` ([ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md)), and the portal not changing Azure directly
  ([ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md))

## 12. When something fails

What actually happened, and how it was handled, as written in OPS-001, OPS-002 and OPS-003.

| What happens | Cause and what to do |
|:--|:--|
| An apply job fails with `AADSTS7002131` | Identities that make changes trust only the jobs of `terraform.yaml` on `main`. Check that it was not started from a branch and that the workflow file was not renamed |
| "Administration" shows "The state of the initial setup cannot be checked right now" | The portal cannot reach the key vault or GitHub. Right after a deployment, wait a few minutes for the roles to take effect. If it continues, check that `bootstrap` succeeded |
| A live spec fails with "no setting that sends the activity log" or similar | A setting placed by overwriting was deleted from outside. Open a PR that increases the `placement` number in `modules/subscription-settings/main.tf` by one |
| A live spec fails with "the period differs from the configuration file" | The retention period of the log export destination differs from `config/logging.yaml`. If you extended it, extend the period of each container. Once locked it cannot be shortened, so if someone changed it, set the configuration to the actual period |
| A scheduled notification record shows "Failed" or "Stopped partway" | In the Azure portal, check the run history and logs of the job `caj-<root_id>-notify`. If it was temporary, use "Run now" |
| An evaluation Issue opened, but Azure was busy and the run did not finish | Run "Agents" in Actions by hand |
| After removing a platform subscription from `config/platform.yaml`, the apply failed | The pipeline's identity cannot delete that subscription's budget. Delete the budget `budget-<root_id>-<name>` by hand and rerun the job |
| After deploying again, Entra ID logs do not arrive | It takes about 15 minutes until they start arriving. If it continues, check the live specs of `management` in "Landing zone" ([OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md)) |
| A destroy cannot be started | Vending ("Vending") is running on `main`. Press it again after it finishes |
| Scheduled runs do not run | There was no activity for 60 days, and GitHub stopped them. Turn them back on in the Actions screen |

## Check your understanding

```quiz
? Someone changed the budget amount of a vended subscription by hand in the Azure portal. What happens the next day?
- Nothing. The budget belongs to the user, so the platform does not look at it
+ The daily run finds the difference, puts it back to the definition, and opens a landing-zone-drift Issue
- A live spec fails and the platform pipeline stops
> The budget is something the platform keeps managing (ADR-0033). The daily run applies to all stacks, puts differences back, and then reports them with a drift Issue. If a different amount is wanted, ask for a budget change request.
```

```quiz
? You tried to start destroying the platform, and the portal refused because the vending pipeline was running on main. Why is the destroy refused then?
- Because destroy and vending share the same GitHub Actions concurrency slot
+ Because the running vending apply would re-create what the destroy deletes, and it would remain after the destroy
- Because the vending pipeline overrides the check of the top-level management group ID
> This is the rule in 7.2 of DES-007 and in src/alzportal/pipeline.py. The destroy deletes landing zones first, but if a vending apply runs at the same time, what was deleted is created again. Wait for it to finish, then start.
```

```quiz
? You opened a PR that goes back from production to free. What does the step "What the landing zones detach" of the plan job show?
- The list of all landing zones that will be cancelled
- The list of landing zone parts that remain even in free
+ What the landing zone side removes before the connectivity stack deletes parts (detaching VNets from the DDoS plan, rule collection groups and so on)
> This is the mechanism of ADR-0047. Unless the side that uses a part lets go before the part is deleted, Azure refuses to delete it. The plan job shows, with the read-only identity, what will be let go, and if there is nothing, the detach jobs do not run.
```

```quiz
? You fixed a Japanese document and merged it into main, but did not fix the English version. What happens?
- alzkit docs check fails and CI does not pass
+ The outdated translation is reported as a warning, and the weekly check collects it in the translations Issue
- The English version is translated again automatically
> This is the rule of ADR-0048. A document with no English version is a failure, but an outdated translation (a source_hash that does not match) is not a failure; it is listed. After fixing the English version, rewrite the hash with alzkit docs translated. There is no automatic translation.
```

```quiz
? After changing a budget amount in config/settings.yaml, do you need to run seeding again?
+ No. Changes to config/settings.yaml are applied by the pipeline
- Yes. Whenever a platform-wide input changes, seeding is run again
- Yes, but only after destroying the platform
> Seeding needs to be run again only when config/platform.yaml changed and when what seeding creates (seed.py or seed_resources.py) changed (OPS-001). Settings changed in operations are changed with a request or a PR and applied by the platform pipeline.
```

## Summary

- Only judgment is left to people. Fixed procedures run by themselves, and what is changed by hand is put back to the configuration by the daily run.
- Notifications arrive as Issues, one per kind, which close when resolved. For each label, what to do is decided.
- The platform deploys in the order always-on part, canary hierarchy, production, landing zones. Destroy runs in reverse, and stacks that hold things that cannot be undone stay.
- When removing parts, the side that uses them lets go first. The plan job shows in advance what will be let go.
- Versions, models and the English documents are reported in Issues by the weekly checks, and updated with PRs.

## Learn more

- [OPS-003 Operations design](../operations/OPS-003-operations.en.md): work left to people, what runs by itself, what to do when a notification arrives
- [OPS-002 Deploying and destroying the platform](../operations/OPS-002-landing-zone-lifecycle.en.md): deploying, applying changes, destroying, what is deleted and what stays
- [OPS-001 Initial setup procedure (seeding)](../operations/OPS-001-initial-setup.en.md): seeding, connecting GitHub, running it again, removing everything
- [DES-002 Detailed design (base of the always-on part)](../design/DES-002-control-plane.en.md): what seeding and bootstrap create, identities and permissions
- [DES-007 Detailed design (portal)](../design/DES-007-portal.en.md): scheduled notifications (9.4), and starting deploy and destroy (7.2)
- [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md): dashboards and scheduled notifications
- [ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md): apply policies after the platform resources
- [ADR-0027](../adr/ADR-0027-canary-first.en.md): apply to the canary hierarchy first
- [ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md): place per-subscription settings with Terraform
- [ADR-0042](../adr/ADR-0042-log-archive.en.md): put the log export destination in a stack that destroy keeps
- [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md): before removing parts, the side that uses them lets go
- [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md): provide the documents and the portal in Japanese and English
- [MAINTAINING.md](../../MAINTAINING.md): the short version for maintainers
- [SECURITY.md](../../SECURITY.md): reporting vulnerabilities, and design that limits damage
