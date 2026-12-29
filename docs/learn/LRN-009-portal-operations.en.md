---
id: LRN-009
title: Using the portal
status: approved
updated: 2026-12-29
summary: The portal screens seen by a platform administrator, and the code behind them
minutes: 40
source_hash: "40f8ff0f7af9"
---

# Using the portal

Most of a platform administrator's work happens inside the portal. This chapter walks through the screens a platform administrator uses, one by one.
For each screen, it explains what the portal's API, GitHub and the pipelines do behind it, and where the code is.
When you know how the screens work, you can answer users' questions, and when a screen looks wrong, you know where to look.

## What you will learn in this chapter

- Explain where sign-in and the roles of platform administrator, user and team administrator are decided
- Understand what the portal does, and does not do, between approving a request and applying it
- Know where the code is for each part of the Administration screen (initial setup, deploy and destroy, platform settings, recommendations, scheduled notifications, Entra ID logs, agent usage)
- Explain what the three agents can read, and the rules for how much they can be used
- Know the rules to follow when you add or change a screen, and how to check your change locally

Prerequisites: LRN-005 (vending and teams) and LRN-008 (operations).

## 1. How the portal is built

The portal puts a Python API (FastAPI; [src/alzportal/](../../src/alzportal/app.py)) and React screens ([portal/src/](../../portal/src/app.tsx))
into one container, and runs it on Azure Container Apps.
This was decided in [ADR-0031](../adr/ADR-0031-portal-on-container-apps.en.md). With the API in Python, request validation is the same code as CI (`alzkit`),
so CI never rejects something the form accepted. Container Apps scales the replicas down to 0 when there is no traffic, so the portal costs nothing while it is not used.
In exchange, the first page after a quiet period waits for the container to start (a dozen seconds or so).

The API has two rules ([DES-007](../design/DES-007-portal.en.md), chapter 5).

- The server side gathers what it reads from Azure and GitHub, and returns it in the shape the screen needs. The screens do not know the Azure APIs.
- Every read is filtered to "the subscriptions this user can see" before it is returned. The filtering lives in one place.

Screens and their code. The URLs are the `Route` entries in [portal/src/app.tsx](../../portal/src/app.tsx).

| Screen | URL | Screen code (`portal/src/pages/`) | Main API code (`src/alzportal/`) |
|:--|:--|:--|:--|
| Home | `/` | `Home.tsx` | `directory.py`, `notices.py` |
| Architecture diagram | `/diagram` | `Diagram.tsx` | `diagram.py` |
| Subscription | `/subscriptions/:id` | `Subscription.tsx`, `SubscriptionCosts.tsx`, `SubscriptionFindings.tsx` | `posture.py`, `costs.py` |
| Ledger | `/ledger` and others | `Ledger.tsx`, `DnsLedger.tsx`, `FirewallLedger.tsx`, `ExemptionLedger.tsx`, `AccessLedger.tsx` (the list itself is `components/LedgerList.tsx`) | `ledger.py`, `access.py` |
| Costs | `/costs` | `Allocation.tsx` | `costs.py` |
| IP addresses | `/addresses` | `Addresses.tsx` | `addresses.py` |
| Teams | `/teams` | `Teams.tsx` | `teams.py`, `accounts.py` |
| Requests | `/requests` and others | `Requests.tsx`, `RequestNew.tsx`, `RequestDetail.tsx` (made of `RequestGuide.tsx` and others), `RequestPurchase.tsx` | `requests.py`, `request_checks.py`, `request_progress.py`, `forms.py` |
| Advice | `/consult` | `Agents.tsx` | `agents/` |
| Documents | `/docs` | `Docs.tsx` | `documents.py` |
| Administration | `/admin` and others | `Admin.tsx` and `Admin*.tsx` | `pipeline.py`, `github.py`, `notices.py`, `entra_logs.py`, `posture.py`, `agents/` |

> **Try it**: You can run the portal with sample data, without connecting to Azure or GitHub.
> Build the screens with `(cd portal && npm ci && npm run build)`, start it with `uv run alzportal --demo`, and open <http://127.0.0.1:8000>.
> The band at the top of the screen switches the viewer (a user, a platform administrator, and so on) and the state of the platform. Open the screens in this chapter one by one as a platform administrator.

## 2. Sign-in and roles

### 2.1 Sign-in

Sign-in is left to the built-in authentication of Container Apps (Easy Auth). There is one app registration, with no secret.
The built-in authentication runs in a container next to the app (a sidecar). It passes only requests it has verified to the app, with a header
that carries the signed-in person (`x-ms-client-principal`). It removes a header of the same name sent from outside.

The app trusts that header only when the request came from the sidecar.

```python
    client, server = scope.get("client"), scope.get("server")
    if not client or not server or client[0] != server[0]:
        return None
    return headers.get(PRINCIPAL_HEADER)
```

(Lines 109 to 112 of [src/alzportal/auth.py](../../src/alzportal/auth.py))

A connection from the sidecar has the same address as the app itself. Anything else is a request that did not pass through the built-in authentication.
This stops someone from faking the header to pose as another person, for example before the built-in authentication is set up, or when another app in the same environment connects directly.

APIs that change state (anything other than `GET`, `HEAD` and `OPTIONS`) are refused with 403 unless they carry a dedicated header (`x-alzportal-request`)
(`REQUEST_MARK` in [src/alzportal/app.py](../../src/alzportal/app.py)). A browser cannot send this header from another site.
So a trap page on another site cannot make you press approve or destroy.

### 2.2 Roles

| Role | How it is decided | Code |
|:--|:--|:--|
| Platform administrator | Whether the app role `admin` of the portal's app registration is assigned | `ADMIN_ROLE` in `auth.py` |
| User (the subscriptions they can see) | Whether they hold an Azure role on that subscription (including through groups and inheritance from above) | `directory.py` |
| Who can make requests | Whether they are Owner or Contributor on that subscription | `directory.py` |
| Team administrator | Whether they are listed in `admins` of the team definition | `teams.py` |

Not deciding platform administrators by Azure role was also decided in [ADR-0031](../adr/ADR-0031-portal-on-container-apps.en.md).
A platform administrator's work (approving, starting a deploy, changing settings) is done through the portal and the pipelines, so people do not need to hold strong Azure roles all the time.
An app role is a permission inside the portal only.

The first platform administrator is the person who did the initial setup. To add or remove one, assign the `admin` role on the portal's app
in Entra ID under "Enterprise applications" (DES-007, chapter 4). Assigning the role to a group needs a paid Entra ID license.
Without one, assign people one at a time.

What a user can see is decided by the portal's managed identity, which asks Azure for the role assignments. The portal keeps no per-user permission ledger.
If you remove a role in Azure, the portal stops showing that subscription too. The answer is remembered for 5 minutes per user (`directory.py`).

The screens first read `GET /api/session`. It returns the signed-in person (and whether they are a platform administrator), the platform's name and profile,
whether the platform is deployed, the state of the GitHub connection, whether `main` is protected (to platform administrators only), and any deploy or destroy that is running.

## 3. Home and notices

Home (`Home.tsx`) shows a summary of the subscriptions, requests in progress, notices and the state of the platform.
A platform administrator sees every subscription under the top management group.

- When there are requests that passed their checks, or questions not yet answered, a platform administrator sees "n requests are waiting for you".
- Notices are written by the scheduled notifications (LRN-008 (operations), chapter 4). Items that were not there last time are marked "New" and come first.
- A platform administrator sees "Investigate this" on each notice. It opens the administrator investigation screen (`/admin/investigate`).
  The question box already holds the subscription's items and a request to find out "since when it has appeared, how far it reaches, the likely cause, and what to do next".
- While the initial setup is not finished, and while `main` is not protected, platform administrators are told so.
- While there is no platform, it shows "The platform is not deployed". During a deploy or destroy it says so too, and requests are not accepted during that time.

The portal does not store the state of the platform. It works it out each time it is asked (DES-007, chapter 8).

| State | How it is decided | What the portal does |
|:--|:--|:--|
| Initial setup not finished | There is no GitHub App | Guides platform administrators to the initial setup. Shows users only the documents |
| No platform | There is no hierarchy under the top management group | Guides platform administrators to deploy. Stops requests and the cost and compliance views |
| Deploying or destroying | A manual deploy or destroy is queued or running | Shows the progress. Stops requests |
| Platform exists | None of the above | Everything works |

Ordinary changes applied by a merge or by the daily run do not count as "Deploying", because the platform stays usable.

## 4. Requests and approval

### 4.1 The list of requests and the screen for one request

On Requests (`Requests.tsx`), a platform administrator sees two lists: "Waiting for you" (requests that passed their checks, and questions not yet answered)
and "All requests".
The screen for one request (`RequestDetail.tsx`) shows the progress, what changes (the current definition and the requested content), the reason for the request, the list of checks,
and the "Approve" and "Reject" buttons. For a reservation purchase it also shows the estimate.

The progress of a request is not stored. Each time it is shown, it is worked out from the state of the PR, its checks and the pipeline that applies it
([src/alzportal/request_progress.py](../../src/alzportal/request_progress.py), and DES-007 section 10.3).

| State | How it is decided | Who acts next |
|:--|:--|:--|
| Checking | The PR's checks have not finished | (wait) |
| Check failed | At least one of the PR's checks failed | Platform administrator (reject, or rerun the checks) |
| Waiting for approval | All of the PR's checks passed | Platform administrator |
| Applying | Approved and the PR is merged. The pipeline has not finished | (wait) |
| Done | The pipeline succeeded | - |
| Apply failed | The pipeline failed | Platform administrator (an Issue is also opened) |
| Rejected | A platform administrator wrote a reason and rejected it. Also when the PR was closed on GitHub | Requester (fix and send again) |
| Withdrawn | The requester withdrew it before approval | - |
| Not sent | After it was recorded, the PR could not be created on GitHub | Requester (send again) |
| Ready to receive | An account creation was approved. The requester has not received it yet | Requester (receive it) |

While the screen is open, the portal asks GitHub. However many people are looking, the same request is asked about at most once every 10 seconds.
"Done" and "closed on GitHub" cannot change any more, so they are written to the record and GitHub is not asked again.

When a check fails, the reasons are shown under the row of that check. The reasons are the annotations that the pipeline wrote to the job result with `::error::`
([src/alzkit/annotations.py](../../src/alzkit/annotations.py); the terraform plan errors, `alzkit validate`, and the plan checks write them).
The portal reads GitHub's annotations API (`/check-runs/<ID>/annotations`) only once for each failed check.
"Process completed with exit code 1.", which GitHub always adds, is not a reason, so it is not shown.

### 4.2 What happens when you approve

When you press "Approve", a confirmation window opens. When you press "Approve" there again, the portal works in this order (`approve` in `requests.py`).

```mermaid
sequenceDiagram
    actor A as Platform administrator
    participant P as Portal
    participant T as Record
    participant G as GitHub
    participant W as Pipeline
    A->>P: Approve
    P->>G: Check it is waiting for approval
    P->>T: Write who approved
    P->>G: Squash-merge, naming the commit at approval time
    G->>W: Started by the push to main
    W-->>P: Progress (read while the screen is open)
```

1. Check that the request is "Waiting for approval". If not, refuse with "Only requests that passed the checks can be approved."
2. Write who approved it to the portal's record (Table Storage). If that cannot be written, do not merge.
3. Squash-merge the PR, naming its head commit.
4. If GitHub refuses the merge (405, 409 or 422; for example when it overlaps another change), remove the approval from the record and show
   "Could not merge the pull request. It may conflict with other changes. Reject it and ask for it to be submitted again."

After the merge, a pipeline does the applying. Vending and team requests use "Vending" (`vending.yaml`);
platform settings requests use "Landing zone" (`landing-zone.yaml`).
If you set approvers on the GitHub environments, one more approval on GitHub is needed before apply ("Set reviewers on the GitHub environments (optional)" in OPS-001).

Only account creation requests do not become PRs, so that names are not written to the repository. Once approved, the request is "Ready to receive",
and the portal creates the account in Entra ID when the requester receives it (LRN-005 (vending and teams), chapter 6).
Questions do not become PRs either. They are kept in the portal's record, and a platform administrator answers them on the request screen.

![A platform administrator opens a request waiting for them, checks its content and check results, then approves it](../../portal/public/media/approve.en.gif)

### 4.3 Forms are built from schemas

Request forms are not built screen by screen for each kind. The fields are built from a schema ([portal/src/components/SchemaForm.tsx](../../portal/src/components/SchemaForm.tsx)).
A field's name and description are the schema's `title` and `description`. Add an item to the definition, and it appears in the form.
The initial values are the current definition on `main` in GitHub.

On submit, the server checks in this order (DES-007 section 10.2).

1. Does it match the schema? Is a reason written?
2. Is there any change from the current definition?
3. Anything that cannot pass as a request however it is fixed (a cancelled or decommissioned landing zone, removing a vended VNet, changing the size of a vended subnet,
   removing the set of AI services, data services or Databricks, and so on). If found, only that is told (`_retired`, `fixed_networks`, `fixed_services`).
4. The same validation as CI (`alzkit validate`).
5. Does it match the current state of Azure? Whether a newly vended VNet fits in the current free space, whether a subnet to remove is empty, whether the subnets to add fit in the free space of the VNet
   ([src/alzportal/spokes.py](../../src/alzportal/spokes.py)), whether it contends with requests in progress for other landing zones (`_contended`).
   Whether the principals of permissions are in Entra ID and do not already hold the same role outside the definition (`_grantees`). Whether the assignment, policies,
   resource group and resource of exemptions exist and the expiry has not passed (`_exemption_targets`). For platform settings, the MCSB policies,
   the assignments of scheduled notifications, and the Bastion SKU (`_platform_targets`). They are read by [src/alzportal/targets.py](../../src/alzportal/targets.py).

Only a landing zone that uses an existing subscription is also checked at approval (`_prepared`). The platform administrator's preparation (moving it under the top management group, and
making the vending identity an owner) is done after the request, so it is usually not done yet at submission.
The plan of vending does not read inside the subscription, so it passes even when the preparation is not done, and the apply fails. So it is stopped before approval merges it.

The names and sizes of vended subnets cannot be pressed in the form (`x-kept` in the schema). This is because subnets are left to the users after they are made.

The kinds of request and the items each one changes are listed in `KINDS` in [src/alzportal/request_kinds.py](../../src/alzportal/request_kinds.py).

## 5. Administration

Administration (`/admin`, [portal/src/pages/Admin.tsx](../../portal/src/pages/Admin.tsx)) is for platform administrators only. Anyone else who opens it
sees "Only platform administrators can use this". Until the initial setup (installing the GitHub App and protecting `main`) is finished, the initial setup comes first; after that, deploying and destroying the platform comes first.
From the top of the screen you can go to the platform administrator course (`/learn`, [portal/src/pages/Learn.tsx](../../portal/src/pages/Learn.tsx)).

| Section | Screen code | Main API |
|:--|:--|:--|
| Platform (deploy and destroy) | `AdminPlatform.tsx` | `GET /api/platform/pipeline`, `POST /api/platform/deploy`, `GET /api/platform/destroy/check` (user resources deleted with it), `POST /api/platform/destroy` |
| Platform settings | `Admin.tsx` | Goes to the request forms |
| Recommendations | `Admin.tsx`, `AdminRecommendations.tsx` | `GET /api/platform/security` |
| Investigation | `AdminAgents.tsx` | `/api/agents/...` |
| Scheduled notifications | `AdminNotifications.tsx` | `GET /api/platform/notifications` and others |
| Entra ID logs | `AdminEntraLogs.tsx` | `GET /api/platform/entra-logs` |
| Agent usage | `AdminAgents.tsx` | `GET /api/agents/stats` |
| Template updates | `Admin.tsx` | None (opens the screen of the introduction page that takes in the template's changes) |
| Initial setup (GitHub connection) | `AdminSetup.tsx` | `GET /api/setup` and others |

### 5.1 Initial setup (GitHub connection)

The portal acts on GitHub as a GitHub App: it turns requests into PRs and starts the platform deploy and destroy.
The App is created once, on the initial setup screen of the introduction page. When seeding was done with commands, and when the App is created again,
it is created from this screen (`AdminSetup.tsx`, [src/alzportal/github.py](../../src/alzportal/github.py), DES-007 section 7.1).
The portal decides the App's settings (name, permissions, return address) and passes them on, so there is nothing to type on GitHub's screens.

The App gets only the permissions in `permissions` in `github.py`. The initial setup screen shows the same list.

```python
    return {
        "actions": (
            "write",
            t(
                "基盤のデプロイと削除のワークフローを起動する。実行状況を読む",
                "Start the workflow that deploys and destroys the platform. Read its runs",
            ),
        ),
        "checks": (
            "read",
            t("申請の PR の、検査の結果を読む", "Read the check results of request pull requests"),
        ),
        "contents": (
            "write",
            t(
                "申請を、ブランチとコミットにする。承認された PR をマージする",
                "Turn requests into branches and commits. Merge approved pull requests",
            ),
        ),
        "metadata": ("read", t("どの App にも付く", "Given to every app")),
        "pull_requests": ("write", t("申請を PR にする", "Turn requests into pull requests")),
    }
```

(Lines 47 to 68 of [src/alzportal/github.py](../../src/alzportal/github.py))

The App does not get the permission to change workflow files. GitHub refuses changes to `.github/workflows/` from an App without it.
The private key goes into the key vault right after it is exchanged, and never appears on screen or in the record. The portal only asks the key vault to sign.

How far the initial setup has got is not stored either. Each time, it is worked out from the key in the key vault and GitHub's answers.

| State | How it is decided | Screen |
|:--|:--|:--|
| `none` | There is no key | Shows the steps to create the App |
| `created` | There is a key, but the App is not installed on this repository | Shows the steps to install it |
| `installed` | It is installed | If `main` is protected, "The initial setup is done". If not, shows the steps to protect `main` |
| `lost` | There is a key, but GitHub does not know the App (it was deleted on GitHub) | Guides you to create it again |
| `unknown` | The key vault or GitHub cannot be reached | Shows "Check again". The other screens work as they are |

Whether `main` is protected is judged by whether the rules on `main` require both a PR and the check `Static checks` (`REQUIRED_CHECK` in `github.py`).
A repository administrator sets the rules on the page that "Protect main" opens. A throwaway GitHub App applies `.github/rulesets/main.json` and is removed when it is done.
The portal can only read the rules, so that a taken-over portal cannot remove the protection.

### 5.2 Deploying and destroying the platform

The section shows the current state, the "Deploy the platform" and "Destroy the platform" buttons, the progress of the current run (or the last one if none is running), and the last 10 runs
(`AdminPlatform.tsx`, [src/alzportal/pipeline.py](../../src/alzportal/pipeline.py), DES-007 section 7.2).
Pressing a button opens a confirmation window that says what will happen. In the destroy window, "Start destroying" cannot be pressed until you type the top management group ID.
This confirmation is checked in three places: the screen, the API and the workflow.

Before starting, the portal checks that no other deploy or destroy is running (`self.current()`). Then it checks the following and writes a record.

```python
            if action == DESTROY and self._vending():
                # If vending applies while the platform is destroyed, what was deleted is created again and left behind.
                raise Busy(
                    t(
                        "払い出しの適用が、いま動いています。終わってから、削除を始めてください。",
                        "Vending is being applied. Start the destroy after it finishes.",
                    )
                )
            operation = secrets.token_hex(4)
            # If the record cannot be written, do not start.
            self._records.add_event(who, action, operation)
            inputs = {"action": action, "confirm": confirm, "request": operation}
            if everything:
                inputs["everything"] = "true"
```

(Lines 304 to 317 of [src/alzportal/pipeline.py](../../src/alzportal/pipeline.py))

- Only a meaningless number (`operation`) is passed to GitHub. No names are passed. The number appears in the workflow run's title (`run-name`)
  in the form `deploy 1a2b3c4d`. The portal reads the kind from the title, looks the number up in the record, and shows who started the run.
  The portal trusts the number in the title only for runs its own App started.
- Progress is not stored. The state of each stack (queued, running, succeeded, failed, cancelled, not run) is worked out from
  the GitHub run and the job names (such as `<stack> / Plan`).
- However many people are looking, GitHub is asked once every 3 seconds. If nobody is looking, it is not asked.
- Closing the screen does not stop the deploy. Open the screen again to see where it is. When the portal sees that a run has finished, it reads the platform state and the subscriptions again.

The order of deploy and destroy, and what they wait for, are in LRN-008 (operations), chapter 5.

### 5.3 Platform settings and configuration

The "Platform settings" section has three buttons. Each opens a request form.

| Button | Kind of request | Items it changes (`config/settings.yaml`) |
|:--|:--|:--|
| Change platform settings | Platform settings | `regions`, `custom_dns_suffixes`, `budgets`, `contacts`, `notifications`, `agents`, `purchases`, `ai_models`, `tags` |
| Change platform configuration | Platform configuration | `profile` (`free` / `production`) and `toggles` |
| Change address reservations | Address reservation and release | `reservations` |

There are two more requests that only platform administrators can make. "Common firewall rules" (`firewall_rules` and `dns_forwarding_rules`) is made from
"Change the common rules" on the firewall ledger. "Platform-wide exemptions" is explained in 5.4.

The forms are built from [schemas/settings.schema.json](../../schemas/settings.schema.json). Checks, approval and progress are the same as for other requests,
and the platform pipeline applies them. They can be made before the platform is deployed (decide first, then deploy).
In that case the change goes as far as the merge, nothing is created in Azure, and it takes effect at the next deploy.

The platform-wide input is split into two files, `config/platform.yaml` and `config/settings.yaml`, so that what the portal may change is decided by file
(DES-007 section 10.6). The top management group, the tenant, the platform subscriptions and the repository are in `config/platform.yaml`,
and cannot be changed by a portal request. To change them, use a PR and run seeding again. The primary region cannot be changed after seeding either.
While the platform is deployed, the short name and address space of a deployed region cannot be changed, and regions cannot be removed (removing one needs the platform to be destroyed; DES-005 section 5). Adding regions is allowed.

In the platform configuration form, every item is shown with its current value. Choosing a profile again fills in that profile's values.
Only items that differ from the profile's values are written to the file.
Items that cost money show what costs money (`x-cost` in [schemas/toggles.schema.json](../../schemas/toggles.schema.json)).
Making the items changeable one by one was decided in [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md).
`production` places every part with the higher SKU, so an adjustment such as "reduce only the Defender plans" was not possible without adding a profile.

Since there is one platform settings file, while any platform settings request (of any of these kinds) is still undecided, the next one cannot be made.

![In platform configuration, choose a profile, check what costs money, and send it as a request](../../portal/public/media/settings.en.gif)

### 5.4 Recommendations and platform-wide exemptions

"See recommendations" (`/admin/recommendations`, `AdminRecommendations.tsx`) shows the Microsoft Defender for Cloud recommendations of all subscriptions
in one place (`GET /api/platform/security`, [src/alzportal/posture.py](../../src/alzportal/posture.py)).

- Each recommendation shows the subscriptions it applies to and an "Exempt for the whole platform" button. It opens the form for the request kind "Platform-wide exemptions"
  (`benchmark_exemptions` in `config/settings.yaml`). Once approved, that recommendation no longer appears in any subscription of the platform.
- A recommendation that does not come from a policy cannot be exempted by a portal request.
- To exempt one landing zone only, use that landing zone's "Policy exemption" request.
- Below, "Platform-wide exemptions" lists what is in Azure now. They come from three sources. Only "Administrator request" ones can be changed by a request.
  "Overlaps with ALZ" ones are exempted automatically. "Platform design" ones are in `config/policy.yaml` and are changed by a PR
  ([DES-003](../design/DES-003-governance.en.md), section 3.9).

A platform-wide exemption removes a recommendation from every subscription, so only platform administrators can request it (`admin=True` in `request_kinds.py`).

![See the recommendations of all subscriptions together, and exempt what you accept across the platform](../../portal/public/media/recommendations.en.gif)

### 5.5 Scheduled notifications, Entra ID logs and agent usage

| Section | Screen code | What you can do |
|:--|:--|:--|
| Scheduled notifications | `AdminNotifications.tsx` (`notices.py`) | See the settings and the last 10 runs. "Run now" (refused if the previous run has not finished, so the same e-mail is not sent twice). "Test email" when e-mail is turned on |
| Entra ID logs | `AdminEntraLogs.tsx` (`entra_logs.py`) | See whether Entra ID audit and sign-in logs are reaching the operations log workspace (the volume over the last 7 days and the latest time). The platform deploy (the `management` stack) creates the export setting |
| Agent usage | `AdminAgents.tsx` | This month's number of answers, tokens and estimated cost, by agent and model and by user. Model versions and retirement dates. The last evaluation. Ratings given by users. Recent conversations |

## 6. Ledgers, IP addresses and teams

### 6.1 Ledgers

The ledger (`/ledger`, [src/alzportal/ledger.py](../../src/alzportal/ledger.py)) is a list with one row per subscription: its definition, its state in Azure, its IP addresses
and its approved requests. The portal keeps no copy of the ledger. Each time it is opened, it is built by reading Azure (Resource Graph), the landing zone definitions on `main`,
IPAM and the request records (DES-007 section 9.6).

| State | How it is decided |
|:--|:--|
| To be created | There is a definition but nothing in Azure (shown to platform administrators only) |
| Cancelling | The definition has `removed: true` |
| Decommissioned | The definition has `decommissioned: true` |
| Disabled | The state in Azure is not `Enabled` |
| In use | None of the above |

The "Misplaced" mark appears, when the platform is deployed, if the management group the definition calls for differs from the management group in Azure.
It appears before the vending pipeline runs, or when someone moved the subscription in Azure.
Opening a row shows, for each item, a link to the request form that changes it. The ledger is never edited directly.
Saving as CSV keeps the rows you have filtered, with every item, on your computer.

There are also ledgers for Private DNS zones (`/ledger/dns`), firewall rules (`/ledger/firewall`), exemptions (`/ledger/exemptions`)
and access (`/ledger/access`).

![On the ledger, search and filter the subscriptions, firewall rules, exemptions and access](../../portal/public/media/ledger.en.gif)

### 6.2 IP addresses

The IP addresses screen (`/addresses`, `Addresses.tsx`, [src/alzportal/addresses.py](../../src/alzportal/addresses.py)) shows the usage and free space of the IPAM pools,
the VNets that have addresses, and the reserved ranges. The numbers are what IPAM returns; the portal does not calculate them.
Ranges used outside Azure (offices and so on) are reserved with an "Address reservation and release" request. Anyone who is signed in can make this request.
A reservation becomes a static allocation in IPAM, and that range can no longer be given to a VNet.

### 6.3 Teams

On the Teams screen (`/teams`, `Teams.tsx`, [src/alzportal/teams.py](../../src/alzportal/teams.py)), a platform administrator sees every team.
Team administrators and platform administrators add and remove members without a request. The portal's identity makes the change through Microsoft Graph, as an owner of the group.

- Graph reads can be stale right after a write (about 1 minute). The portal shows its own recent changes on top of the list for a while.
- A member who was just added cannot be removed for about 1 minute, because Graph cannot find them yet.
- Who added or removed whom is kept in the portal's record and shown under "History of member changes" on the team's screen,
  because the Entra ID audit log only says that the portal's identity made the change.

## 7. The three agents

There are three agents. All of them only read, and none of them changes Azure (DES-007 section 9.5).

| Agent | Who | From where | Foundry project |
|:--|:--|:--|:--|
| Configuration advice | Anyone | The Advice screen (`/consult`) | `lz-<name>` if a subscription is chosen, `shared` if not |
| Questions | Anyone | The Advice screen, the architecture diagram | Same as above |
| Administrator investigation | Platform administrators only | "Start an investigation" on Administration, notices on Home (`/admin/investigate`) | `admin` |

### 7.1 What they can read

What the agents can read was decided in [ADR-0011](../adr/ADR-0011-agent-read-scope.en.md). Writing "do not answer about other subscriptions" in the instructions
does not enforce anything, because the model may not follow it. There are two ways of enforcing it.

- Azure reads are decided by the role of the managed identity of the Foundry project. `lz-<name>` is Reader on that subscription only,
  `shared` has no role, and `admin` is Reader on the whole production hierarchy. The portal connects only to the projects of subscriptions the user holds a role on.
  Making the project the unit of read scope was decided in [ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md).
- Information shown on the portal's screens (requests, ledgers, notices, costs and so on) is passed through tools that the portal runs. The tools call the same functions
  that build the screens, and, like the screens, return only what the person asking can see. Subscriptions and requests they cannot see are answered as if they did not exist.

Tools used only by the administrator investigation (searching the operations logs, the pipeline runs and the portal's operation records, the platform settings, the platform-wide recommendations)
are not put into the other agents' definitions. On top of that, the portal checks that the person is a platform administrator before running them.

The code is in [src/alzportal/agents/](../../src/alzportal/agents/tools.py).

| File | Contents |
|:--|:--|
| `instructions/*.md` | Instructions |
| `definitions.py` | Building an agent's definition (instructions, model, tools) |
| `tools.py` | The portal's tools |
| `foundry.py` | Talking to Foundry |
| `conversations.py` | Conversation records, and the flow of one question |
| `usage.py` | Usage limits |
| `evaluation.py` | Evaluation |

The models, prices and the limit on tool calls are set in [config/agents.yaml](../../config/agents.yaml). They cannot be changed from the portal; change them with a PR.

### 7.2 Usage limits

Users have a limit on how much they can use ([src/alzportal/agents/usage.py](../../src/alzportal/agents/usage.py)). Usage is counted by converting the tokens used
into yen with the prices in `config/agents.yaml`. There are two windows, set in `agents` in `config/settings.yaml`.

| Window | How it is set | Current setting |
|:--|:--|:--|
| Short window | Up to `window_yen` yen in `window_hours` hours | 100 yen in 5 hours |
| Weekly window | Up to `weekly_yen` yen in 7 days | 500 yen |

- Each window starts counting at the first question asked outside a window, and goes back to 0 when that time has passed.
- When either is used up, no questions are accepted until it resets. The API also refuses with 429, giving the reset time. Above 80%, the screen warns you.
- Platform administrators have no limit. Their usage is still counted and shown in Agent usage.
- One person can ask one question at a time. Asking several at once could slip past the window check.
- The limits are changed with a "Platform settings" request.

![Write what worries you to the administrator investigation, and it reads the logs and pipeline records and sums them up](../../portal/public/media/investigate.en.gif)

## 8. Documents, this course, languages and smartphones

### 8.1 The Documents screen

The Documents screen (`/docs`, `Docs.tsx`, [src/alzportal/documents.py](../../src/alzportal/documents.py)) shows the documents in the repository's `docs/`,
with a table of contents by kind, search and diagrams.

The list of document kinds (`KIND_BY_PREFIX` in `documents.py` and [portal/src/kinds.ts](../../portal/src/kinds.ts)) includes the course (LRN) too.
A chapter opened from the Documents screen moves to the course screen (`/learn/<ID>`, `Learn.tsx`; DES-007 section 9.8). The quizzes appear as questions with choices.
The quiz format is checked by `uv run alzkit docs check` (`QUIZ` in `src/alzkit/docs.py`).

The screen recordings in the chapters are recorded with sample data by `tests/e2e/record.py learn`, on both the Japanese and the English screens.
`tests/unit/test_learn.py` checks that the recordings are all there, and `uv run alzkit docs check` checks that the links lead somewhere.

![Read a document on the portal's Documents screen](../../portal/public/media/docs.en.gif)

### 8.2 Switching languages

Switching between Japanese and English was decided in [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md),
because the repository became public and people who do not read Japanese now read the documents and use the portal. What was decided:

- Screen text goes into one dictionary per language. If the English dictionary does not have the same shape as the Japanese one, the type check fails.
- The user chooses the language on the screen, and the browser remembers it. If nothing is chosen, it is Japanese when the browser's language is Japanese, and English otherwise.
- Text returned by the API is chosen by the `Accept-Language` the screen sends. The agents answer in the user's language.
- User data (the content of requests, names, values read from Azure) is not translated.
- In English, the English versions of the documents are shown. When a translation is out of date, that is shown together with a link to the Japanese version.

In the code, it lives here:

- Screens: `portal/src/i18n.tsx`. Each screen puts its text in `defineText(Japanese, English)` and picks it with `useText`.
  The chosen language is remembered in the browser as `alzportal.language`. The language switch sits next to the "Search documents" field in the menu (on a smartphone, inside the opened menu).
- API: `src/alzportal/i18n.py`. It decides the language from `Accept-Language` and picks text with `t(Japanese, English)` and `pick()`.
  Request PR bodies, commits, mail, logs and the instructions to the agents stay in Japanese whatever the language (`i18n.using("ja")`).
- Documents: the English versions (`.en.md`) and their checks (LRN-008 (operations), chapter 7).

### 8.3 Smartphones

There is no separate screen for smartphones. There is one screen, and only the layout changes with the width and the way it is operated (DES-007, chapter 9).

- At 860px wide or less, the title band becomes lower and stays at the top, and the sidebar moves below the main text.
- At 600px wide or less, each table row becomes a card. Nothing scrolls sideways.
- Diagrams open full screen at their original size with "Show larger".
- On touch devices, things you press are about 44px high. Text in input fields is at least 16px (so that iOS does not zoom in while you type).

## 9. Rules for changing screens

When you add or change a screen, follow these rules (DES-007, chapter 9).

| Rule | Where |
|:--|:--|
| Loading, empty, failure and no-permission views use the same components on every screen | [portal/src/components/States.tsx](../../portal/src/components/States.tsx) |
| Colors are decided in one place | [portal/src/styles/tokens.css](../../portal/src/styles/tokens.css) |
| Everything works with the keyboard alone. States are shown with symbols and words, not only color | Tests through the screens |
| A new screen is added to the smartphone tests too | [tests/e2e/test_navigation.py](../../tests/e2e/test_navigation.py) |
| Tests through the screens and the GIFs run on sample data | `src/alzportal/demo*.py` |
| APIs that change state require the dedicated header | `REQUEST_MARK` in `app.py` |

After changing a screen, check it with `(cd portal && npm run check)`. Record the chapters' recordings again with `uv run --group e2e python tests/e2e/record.py learn`.

## Check your understanding

```quiz
? Why does the portal trust the built-in authentication header (x-ms-client-principal) only on requests that came from the sidecar?
- Because the sidecar reads headers faster
+ Because on a request that did not pass through the built-in authentication, someone could fake the header and pose as another person
- Because headers can only be sent from the sidecar by rule
> As in DES-007 chapter 4 and from_sign_in in auth.py. A request that arrives before the built-in authentication is set up, or directly from another app in the same environment, can carry any header. Only connections whose address is the same as the app's own (the sidecar) are treated as signed in.
```

```quiz
? Why are platform administrators decided by the app role admin of the portal's app registration, and not by an Azure role?
+ Because a platform administrator's work is done through the portal and the pipelines, so people do not need to hold strong Azure roles all the time
- Because the portal cannot read Azure roles
- Because an app role takes effect at once, without the 5-minute memory
> This was decided in ADR-0031. Approving, starting a deploy and changing settings all go through PRs and pipelines, so people do not need Azure permissions for them. The subscriptions a user can see are still decided by Azure roles.
```

```quiz
? A platform administrator pressed "Approve", but just before that another PR changing the same lines was merged, and this PR can no longer be merged because of the overlap. What happens?
- The portal combines the two changes and merges them
+ The merge is refused, and the portal removes the approval from the record and shows "The PR could not be merged"
- The approval is recorded, and the PR is merged in the next day's run
> approve in requests.py records the approval first and then merges. When GitHub refuses with 405, 409 or 422, it removes the approval from the record. As the screen says, reject the request and ask for it to be sent again.
```

```quiz
? In configuration advice, a user asked about the resources in another team's subscription. Why can the agent not answer?
- Because the agent's instructions ask it not to answer about other subscriptions
- Because the configuration advice agent cannot read Azure at all
+ Because the portal connects only to the projects of subscriptions the user holds a role on, and that project's identity is Reader on that subscription only
> This was decided in ADR-0011 and ADR-0036. Read scope is enforced by the identity's role, not by instructions. The portal's tools apply the same filtering as the screens, so subscriptions the user cannot see are answered as if they did not exist.
```

```quiz
? Why can a platform settings request not change the tenant or the repository?
- Because those items have not been added to the form's schema yet
+ Because they are in config/platform.yaml, and CI fails a PR the portal was involved in if it changes files other than the allowed ones
- Because the GitHub App has no permission to change the repository's contents
> As in DES-007 sections 10.5 and 10.6, what the portal may change is decided by file. The App does have write permission on contents, so what protects these files is the CI check and the protection of main. To change config/platform.yaml, use a PR and run seeding again.
```

## Summary

- The portal runs FastAPI and React in one container. Reads are gathered on the server side and filtered to what the person can see before they are returned.
- Sign-in is left to the built-in authentication, and only requests from the sidecar are trusted. Platform administrators are decided by an app role; what a user can see is decided by Azure roles.
- Approval writes the record first, then merges. A pipeline does the applying, and the progress is read from GitHub.
- Administration holds initial setup, deploy and destroy, platform settings and configuration, recommendations, investigation, scheduled notifications, Entra ID logs, agent usage and template updates. Every action that changes something becomes either a request or a workflow start.
- The agents' read scope is enforced by identity roles, and users have usage limits. The screens and the documents can be switched between Japanese and English.

## Learn more

- [DES-007 Detailed design (portal)](../design/DES-007-portal.en.md): design of sign-in and permissions, the GitHub connection, the screens, requests and the agents
- [DES-008 Detailed design (teams and app registrations)](../design/DES-008-teams.en.md): the Teams screen, and adding and removing members
- [GUIDE-001 Using the portal](../guide/GUIDE-001-portal.en.md): the screens as users see them, and what platform administrators see
- [OPS-001 Initial setup procedure](../operations/OPS-001-initial-setup.en.md): the GitHub connection, and setting approvers on the environments
- [OPS-002 Deploying and destroying the platform](../operations/OPS-002-landing-zone-lifecycle.en.md): deploying and destroying from Administration, and what is deleted and what stays
- [OPS-004 Vending](../operations/OPS-004-vending.en.md): approving requests, and what to do when something fails
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md): the portal turns requests into PRs and does not change Azure directly
- [ADR-0011](../adr/ADR-0011-agent-read-scope.en.md): enforcing what the agents can read with Azure permissions and the portal's filtering
- [ADR-0031](../adr/ADR-0031-portal-on-container-apps.en.md): the API and the screens in one container on Container Apps
- [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md): making toggles changeable one by one in the portal
- [ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md): Foundry projects as the unit of what an agent can read
- [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md): providing the documents and the portal in Japanese and English
