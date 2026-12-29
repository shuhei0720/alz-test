---
id: DES-007
title: Detailed design (portal)
status: approved
updated: 2026-12-29
source_hash: "9dc2c93a7050"
---

# Detailed design (portal)

The design of the self-service portal. It is a web app where users make requests and check the costs, security, and compliance of their own subscriptions,
and where platform administrators deploy the platform and approve requests.
The overall approach is in [DES-001](DES-001-architecture.en.md), and the base of identities and permissions is in [DES-002](DES-002-control-plane.en.md).

The portal is the same in `free` and `production`. There is no difference by profile.
It is outside the platform (in the always-on part), and works even when the platform is not deployed.

## 1. Structure

```mermaid
flowchart LR
  U[Users and platform administrators] -->|HTTPS| EA[Sign-in<br>Container Apps built-in authentication]
  subgraph CA[Container Apps, scales to 0]
    EA --> APP[Portal<br>Python API + React screens]
  end
  APP -->|Managed identity, read only| AZ[Azure<br>Resource Graph, Cost Management, IPAM]
  APP -->|Managed identity| ST[(Storage<br>request records, releases)]
  APP -->|Signing requests| KV[Key Vault<br>GitHub App key]
  APP -->|GitHub App| GH[GitHub<br>PRs, workflows, reading settings]
  APP -->|Managed identity| AI[Foundry<br>agents: advice, questions, investigation]
  AI -->|Project identity, read only| AZ
  JOB[Scheduled notification job<br>same release] -->|Managed identity| ST
  JOB -->|Managed identity, when turned on in the settings| ACS[Communication Services<br>email]
  GH -->|Pipeline| AZW[Changes to Azure]
```

- The portal only reads Azure and does not change it. Changes go through PRs and the pipeline
  ([ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md)).
- The only thing the user's browser talks to is the portal. Azure and GitHub are read by the server side of the portal.
- There is one container. The same process returns the API and the built screen files.

## 2. Parts and costs

Everything is placed in a resource group dedicated to the portal, in the subscription of the always-on part.
No parts with fixed costs are used (NFR-CST-05).

| Part | Configuration | Cost while not used |
|:--|:--|:--|
| Container Apps environment | Consumption only. Logs are not stored | 0 |
| Container App | 0.5 vCPU, 1 GiB memory. 0 to 1 replica | 0 (scales to 0) |
| Storage account | Standard, ZRS (so that request records are not lost in a zone failure). Tables (request records) and Blob (releases) | Only for the amount of data. A few MB, so less than JPY 1 a month |
| Key Vault | Standard. One key (for the GitHub App, software-protected). After deletion it can be restored for 7 days, and during that time it cannot be fully deleted | 0 (about USD 0.03 per 10,000 operations) |
| Entra ID app registration | One for sign-in. No secret | 0 |
| Container Apps job (scheduled notifications) | 0.5 vCPU, 1 GiB memory. Runs once at the frequency in the settings, and goes away when finished (9.4) | 0 (only for what runs. Once a week for a few minutes fits in the free grant below) |
| Communication Services and the email sender (an Azure managed domain) | Created only when the settings send scheduled notifications by email too. Key authentication is turned off | 0 (only for the number and size of emails sent) |

- While in use, Container Apps fits in the monthly free grant per subscription (180,000 vCPU-seconds, 360,000 GiB-seconds,
  2 million requests). Even running 0.5 vCPU continuously, up to 100 hours a month is within the free grant.
- When there is no access, the replica goes to 0. The next first access waits for startup (ten-odd seconds).
- There is at most one replica. The portal keeps, inside its process, the lock that prevents starting a platform deployment
  or deletion twice, the locks of agent conversations, and the remembered answers from GitHub and Azure. With two replicas,
  each would hold its own, and the same operation could be started twice. One is enough for a screen used by
  platform administrators and users.
- Container output is not stored. While it runs, it can be seen in the log stream of the Azure portal.
  The record of operations (who requested or approved what, and when) is written to a table by the app.
- The Foundry resource and projects for the agents (9.5) are created by the seeding and vending stacks
  ([ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)). There is no fixed cost; the cost is only for the tokens used.
  There is a limit on how much each user can use (9.5).

## 3. Release

No container image is built ([ADR-0032](../adr/ADR-0032-portal-release-without-registry.en.md)).
The official Python image distributed by Microsoft is used as it is, and the app is read from storage at startup.

```mermaid
flowchart LR
  B[Pipeline<br>screen tests and building the release] -->|One release file| S[(Blob<br>releases/commit ID.tar.gz)]
  T[Pipeline<br>terraform apply] -->|Which release to use| C[New revision of the Container App]
  C -->|Read with managed identity at startup| S
```

- A release is one file that bundles the app and its dependencies, the built screens, the documents (`docs/`), and the configuration (`config/`, `schemas/`).
  Its name is the commit ID. What passed the browser tests is released as it is.
- Dependencies are installed at the versions pinned in `uv.lock`, for the Python of the official image (3.12, Linux).
  Only prebuilt packages (wheels) are used, and their hashes are checked.
- The URL of the release to use is passed to the Container App in an environment variable. Changing the release creates a new revision.
- The startup steps (read the release, extract it, and start the app) are a few dozen lines of Python (`stacks/portal/start.py`).
  It runs with the Python standard library only, and Terraform passes it as the startup command of the Container App.
- For the official image, only the Python series (`3.12`) is specified. Patch versions come in when a new revision starts
  (there is no work of pinning and bumping them). Raising the series is done in 2 places: `stacks/portal/main.tf` and `alzkit/release.py`.
- Releases are deleted except for the 10 newest. To go back to an earlier version, run the pipeline on the earlier commit.

There are 3 identities involved in the portal. All are managed identities and have no secrets.

| Identity | Where it is used | Permissions |
|:--|:--|:--|
| `id-<root>-cicd-portal` | Pipeline (GitHub environment `portal`) | Create and change, in the portal's resource group, Container Apps (the app and the job), the email endpoint and the agent models. Write to the place for releases. Give the portal's identity to the Container App. Use the agents, to evaluate them before a release. Write its own state |
| `id-<root>-portal` | The running portal | Reader on the production hierarchy (the top-level management group). Read the costs of the always-on part's subscription, and the address pools. Read the place for releases. Read and write the tables of records. Import the GitHub App key and use it for signing. Start the scheduled notification job and send emails. Use the agents. What it has in Entra ID is in [DES-008](DES-008-teams.en.md) |
| `id-<root>-cicd-plan` | Browser tests after deployment | The existing read-only identity. It can sign in to the portal |

- The portal's identity is created by seeding. `id-<root>-cicd-portal`, and the Azure permissions of the two identities, are created by the `bootstrap` stack ([DES-002](DES-002-control-plane.en.md)).
- The portal's identity is put among those that the identity that handles policies (`governance`) cannot assign roles to. The portal's permissions
  do not grow unless the code of the `bootstrap` stack is changed.

## 4. Sign-in and permissions

Sign-in is left to the built-in authentication of Container Apps. The app receives the information of the authenticated user in headers.
Unauthenticated requests are sent to the sign-in screen before they reach the app, without exceptions.

| What is decided | How it is decided |
|:--|:--|
| Who | Entra ID sign-in. One app registration, no secret (a method that receives only the ID token) |
| Whether a platform administrator | Whether the app role `admin` of the app registration is assigned |
| Which subscriptions can be seen | Whether the user has an Azure role on that subscription (including through groups and inheritance from above) |
| Which subscriptions can be requested for | Whether the user is Owner or Contributor on that subscription |

- Platform administrators are not decided by Azure roles ([ADR-0031](../adr/ADR-0031-portal-on-container-apps.en.md)).
  The work of platform administrators (approval, starting deployments, changing settings) is completed in the portal and the pipeline,
  so people do not need to hold strong Azure roles permanently.
- The first platform administrator is the person who ran the seeding (on the setup screens, the person who signed in). Adding and removing is done in "Enterprise applications" in Entra ID.
- User permissions are asked of Azure by the portal's managed identity (a query of role assignments per subscription).
  The portal has no ledger of permissions per user. If a role is removed in Azure, it can no longer be seen in the portal either.
- The results of permission queries are kept for only 5 minutes per user.
- A subscription whose query is refused is treated as not visible to that person, and the others are shown as usual.
  A subscription that was just created can refuse the query until the role of the portal's identity takes effect.
  If that were a failure, every screen of everyone who is not a platform administrator would stop working each time a subscription is vended.
- APIs that change state accept only a form that a browser cannot send from another site (a dedicated header is required).
- When the sign-in expires, the built-in authentication also redirects API requests to the sign-in page (another site).
  The screens do not follow the redirect and treat it as an expired sign-in. For reads, they reload the page so the person
  signs in again. For actions that change something (requests, deploys), they say that nothing has been carried out yet.
  They also reload what is shown when the person comes back after a while away, so nobody acts on stale content after
  the sign-in expired (`portal/src/api.ts`).
- The built-in authentication accepts only tokens for the portal's app registration. The apps they are issued to are also limited to two: the portal itself
  (sign-in of people) and the read-only CI identity (tests after deployment).
  Tokens obtained by other apps in the tenant cannot get in.
- The built-in authentication runs in a container next to the app (a sidecar) in each replica. It passes only verified requests
  to the app, and removes user information headers attached from outside.
- The app treats only requests that come from the sidecar as signed in (those whose connecting address
  is the same as its own address). Requests that arrive without going through the sidecar belong to nobody, even if they have the headers.
  While the built-in authentication is not there yet (in the first deployment, from the creation of the Container App until the sign-in settings are added),
  when it is removed, and when requests come directly from other apps in the same environment, nobody can fake the headers to pose as another person.
  The method of reading and checking the Azure settings is not used, because it cannot close the gap between when the settings are added and when the replicas are replaced.

## 5. Code layout

| Location | Content |
|:--|:--|
| `src/alzportal/` | API (Python, FastAPI). Uses `alzkit` for reading the configuration, validation, and naming |
| `src/alzportal/api/` | The routes of the API, one file per topic (ledgers, requests, costs and so on) |
| `src/alzportal/agents/` | Agents (9.5). Communication with Foundry, definitions and instructions, the portal's tools, advice records, usage limits |
| `src/alzportal/demo*.py` | Sample data, used by the tests through the screens and by the screen recordings |
| `portal/` | Screens (TypeScript, React). The API returns the built result |
| `stacks/portal/` | The portal's Azure resources |
| `tests/unit/portal/` | API unit tests |
| `tests/e2e/` | Browser tests (pytest and Playwright) |
| `.github/workflows/portal.yaml` | The portal's pipeline |

Rules for the API:

- Reads from Azure and GitHub are put together on the server side and returned in the shape the screens need. The screens do not know the Azure APIs.
- Every read is filtered to "the subscriptions this user can see" before it is returned. The filtering is in one place.
- For things where the Azure side limits the number of calls, such as costs, results are kept (costs change only once every few hours; 9.2).

## 6. Data

Data is kept in a table (Azure Table Storage). Authentication is by managed identity only, and access keys are disabled.

There is only one table, `records`. The partition (PartitionKey) separates the kinds.

| Partition | Content |
|:--|:--|
| `request` | Requests and questions. Number, kind, target landing zone, requester, reason, the definition before and after the change, PR number, and the record of approval, rejection, and withdrawal (who, when, reason) |
| `event` | Record of operations. Who did what, and when. For deploying and destroying the platform, the number passed to GitHub is also kept (7.2) |
| `cost` | A copy of the costs read from Azure. One row per subscription (this month and last month). If lost, it comes back by reading again (9.2) |
| `notice` | Notices from the scheduled notifications. One row per subscription (the items of the latest run). Also used in the next run to tell which items are new since the last run (9.4) |
| `score-<subscription ID>` | Secure score trend. One row with that day's score for each run of the scheduled notifications (the row name is the date). Azure does not return past scores, so if lost, it does not come back |
| `notify` | Record of the scheduled notification runs. When, the trigger (scheduled or manual, and who if manual), the result, the number of emails sent, and the recipients that could not be sent to |
| `notify-request` | A request for a run started by a platform administrator from the screen (one row). The job reads it and records the run as manual |
| `agent-history-<agent>-<object ID>` | The list of advice sessions per person and per agent (the row name is the advice ID). Title, chosen subscription, time started, time last asked, count |
| `agent-conversation-<advice ID>` | One advice session. The `0000` row is the header (whose, which agent's, and which project's advice it is, and the ID of the last response). From `0001` on are the questions and answers (tools used, token counts, estimated cost, rating, ID of the recommended configuration) |
| `agent-usage` | The usage allowance per person (one row). The start times of the two allowances, and the amount used (JPY) |
| `agent-ledger-<year-month>` | Usage record per answer (who, in which advice session, with which agent and model, token counts, estimated cost). Used for the usage view on the administration screen |
| `team-<team name>` | History of adding and removing team members (who, when, and whom; [DES-008](DES-008-teams.en.md) 10.3) |
| `agent-proposal` | Recommended configurations produced by configuration advice (JSON of a fixed form). The basis of drafts of vending requests |
| `agent-feedback` | Ratings given to answers (helpful, not helpful) and the beginning of the question |

- Agent records can be read only by the person themselves and by platform administrators. Users' questions and answers are kept only here (the responses that remain on the Foundry side
  are for use in follow-up questions).
- The requester's name, reason, and the text of questions are kept only here. PRs show only the request number and the technical difference (FR-PRT-08).
- The progress of a request (checking, waiting for approval, applying, done) is not stored. Each time it is shown, it is decided from the state of the PR and the workflow.
  GitHub is the source of truth, and the portal's records do not drift from it. Only results that will not change any more (done, closed on the GitHub side) are written to the record,
  and GitHub is not asked again after that.
- A request number is the date and 4 random characters (for example `261218-3f9a`). If a row with the same number exists, the table refuses it, so a new number is chosen.
- The list of requests is made by reading the whole partition. This is enough for up to a few thousand. If there are more, split it into partitions per month.
- The record of operations is stored so that newer entries come first (row names are in reverse time order). Reading recent ones needs no sorting.
- The portal's own settings are not kept in the table. The ID and name of the GitHub App are kept in tags on the key in Key Vault.
  They are created together with the key and deleted together with it, so they never disagree with the key.

## 7. Integration with GitHub

The portal works with GitHub as a GitHub App. The App is given only the following permissions (`permissions()` in
`src/alzportal/github.py`; the initial setup screen shows the same list).

| Permission | Access | Use |
|:--|:--|:--|
| `actions` | Read and write | Start the workflows that deploy and destroy the platform. Retry a failed vending apply (10.3). Read the run status |
| `checks` | Read | Read the check results of request PRs, and why they failed (annotations) |
| `contents` | Read and write | Turn requests into branches and commits. Merge approved PRs |
| `metadata` | Read | Given to every App |
| `pull_requests` | Read and write | Turn requests into PRs |

- The key is kept in Key Vault and cannot be taken out. The portal only asks Key Vault to sign (one of the exceptions to NFR-SEC-01).
  The only things the portal's identity can do with the key are three: import it, read its public part and tags, and sign.
- The App is not given the permission to change workflow files. GitHub refuses changes to
  `.github/workflows/` from an App without this permission.
- If a change the App was involved in changes anything other than the landing zone and team definitions
  (`config/landing-zones/`, `config/teams/`) and `config/settings.yaml`, CI fails (10.5).
  This check is written directly in the workflow file (so that it is in a place the App cannot change).
- Notifications from GitHub (webhooks) are not received. Only while a screen is open does the portal ask GitHub for the state.
  This means one less secret, and the container does not wake up while nobody is looking.
- While there is no App, the portal works with only the documents and reads from Azure.

### 7.1 Initial setup (create the App, install it, and protect main)

A platform administrator does this once at the start, from the "Administration" screen. It uses GitHub's "manifest" method.
The portal decides the App's settings (name, permissions, return address) and passes them, so there is nothing for a person to type in on GitHub's screens.

```mermaid
sequenceDiagram
    actor A as Platform administrator
    participant P as Portal
    participant G as GitHub
    participant K as Key Vault
    A->>P: Presses "Create the App on GitHub"
    P-->>A: The App settings and an unguessable string (also put in a cookie)
    A->>G: Sends the App settings (the browser moves to another page)
    A->>G: Confirms the creation
    G-->>A: Sends back to the portal with a one-time code
    A->>P: The code and the unguessable string
    P->>P: Checks that the string is the same as the one in the cookie
    P->>G: Exchanges the code for the App ID and private key
    P->>P: Checks that the App's owner is the repository's owner
    P->>K: Imports the private key (with the ID and name as tags)
    A->>G: Installs the App on this repository
    G-->>A: Sends back to the portal
    P->>G: Asks, as the App, whether it is installed
```

- Forms that move to another page can be sent only to the portal itself and `https://github.com` (`form-action` in `Content-Security-Policy`).
- If a returning request did not start from this screen (if the unguessable string does not match), the code is not used.
  Nobody can trick the portal into taking an App made by someone else.
- An App created from a personal screen belongs to the person who created it. An App whose owner is different from the repository's owner is not imported.
  For an organization's repository, set `github.owner_type` in `config/platform.yaml` to `Organization`
  (this sends you to the screen that creates the App as the organization's).
- The private key is imported into Key Vault right after the exchange, and is also dropped from the portal's memory. It does not appear in records or in errors.
- How far the initial setup has gone is not stored anywhere. Each time it is asked, it is decided from the key in Key Vault and the answers from GitHub.

| State | How it is decided | Screen |
|:--|:--|:--|
| `none` | There is no key | Shows step 1 (create the App) |
| `created` | There is a key. GitHub answers "not installed on this repository" | Shows step 2 (install it) |
| `installed` | GitHub answers that it is installed | If `main` is protected, "The initial setup is done". If not, shows step 3 (protect main) |
| `lost` | There is a key. GitHub does not know the App (it was deleted on the GitHub side) | Guides you to recreate it. When recreated, the key is replaced with a new version |
| `unknown` | Key Vault or GitHub cannot be reached | Shows "Check again". The other screens can be used as they are |

The protection of `main` (step 3) is checked by asking GitHub after the installation. If the rules on `main` require
both PRs and the check `Static checks`, it is considered protected.
The rules (`.github/rulesets/main.json`) are set by a repository administrator on a page of the introduction site that "Protect main" opens
(it uses a throwaway GitHub App; [ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)). Saving the file and importing it on GitHub's screen also works.
The portal only has the permission to read the rules (so that a hijacked portal cannot remove them).
Even if `main` is not protected, requests and platform deployment are not stopped. The platform administrator's home and "Administration" keep showing that it needs to be done.

The portal keeps the state for only 1 minute (because every screen reads it to know whether requests can be accepted). The "Administration" screen checks again each time it is opened.

### 7.2 Deploying and destroying the platform (start the workflow and read its progress)

A platform administrator starts it on the "Administration" screen. The portal only starts the platform pipeline (`landing-zone.yaml`) and
reads its progress. What changes Azure is the pipeline (FR-PRT-13). What runs is the same as when it is started by hand from GitHub.

```mermaid
sequenceDiagram
    actor A as Platform administrator
    participant P as Portal
    participant T as Table
    participant K as Key Vault
    participant G as GitHub
    A->>P: "Deploy the platform" (for destroy, enters the top-level management group ID)
    P->>G: Asks whether anything is running
    P->>T: Writes who started what (with a meaningless number)
    P->>K: Has the App token signed
    P->>G: Gets a token for this repository that is valid for 1 hour
    P->>G: Starts the workflow (passing the number)
    loop Every 3 seconds while the screen is open
        A->>P: Asks for the progress
        P->>G: Reads the run and its jobs
        P-->>A: The state of each stack
    end
```

- Before starting, the record is written. If it cannot be written, nothing is started. No operation is left without a record.
- Only the number is passed to GitHub. Names are not passed (FR-PRT-08). The number appears in the title of the workflow run (`run-name`)
  in the form `deploy 1a2b3c4d` (`destroy everything 1a2b3c4d` for a destroy that also deletes what normally stays). The portal reads the kind of run
  from the title, looks up the record by the number, and shows who started it.
- The number in the title is trusted only for runs started by the portal's App. Even if a person who starts a run by hand from GitHub enters the same number,
  another person's name is not shown.
- While a deployment or destroy is running, the next one cannot be started. Destroy also cannot be started while the vending pipeline (`vending.yaml`)
  is running on `main` (because what was destroyed would be created again and left behind).
  On the workflow side too, runs on the same branch run one at a time in order.
- When the configuration locks the log archive, the deploy confirmation shows for how many days it cannot be deleted and how to avoid that, because
  a lock cannot be undone ([ADR-0042](../adr/ADR-0042-log-archive.en.md)). A deployment runs with the settings on `main`, so this is decided from the
  settings on `main`, not from the ones shipped with the portal. When they cannot be read, the screen says so. Deploying is not blocked.
  On a deployed platform, approving a request that changes the configuration applies it right away, so a request that newly locks the archive shows
  the same before the approval.
- The confirmation for destroy (the top-level management group ID) is checked in 3 places: the screen, the API, and the workflow.
- When "Also delete what normally stays" is chosen in the destroy confirmation, the log export destination, the team groups and the app registrations
  are deleted too (the workflow input `everything`; for when you stop using the platform). When it is not chosen, they stay.
- The destroy confirmation lists the resources that users placed in the network resource groups of the vended subscriptions
  (`rg-<landing zone>-network-<region>`). Destroying the platform makes the vending stack delete these resource groups with everything in them.
  What the vending stack created (the VNet, the NSG, the route table) and the alert rules that the AMBA policies created
  (those with the `_deployed_by_amba` tag) are not counted.
  - The portal's managed identity (Reader on the top management group) runs one Azure Resource Graph query.
  - When it cannot be read, the screen says so. Destroying is not blocked (check in the Azure portal).
  - Anything that uses a vended VNet (a NIC, a private endpoint and so on), in whichever resource group, keeps the subnets from
    being deleted, so destroying stops at vending. What is deleted is what does not use the VNet.
- Progress is not stored. Each time it is asked, it is decided from the GitHub run and jobs. The stack and the stage are read from
  the job names (`<stack> / Plan`, `destroy <stack> / Apply`, and so on).
  The order of the stacks follows `config/stacks.yaml` (for destroy, the stacks to destroy are in reverse order, and at the end comes the check that nothing is left).
- GitHub is asked once every 3 seconds, however many people are looking (the portal keeps the answer for 3 seconds). If nobody is looking, it is not asked.
- The token is kept only in the portal's memory (55 minutes). It can be used only for this repository.
- When the portal sees that a deployment or destroy has finished, it reads the platform state (chapter 8) and the list of subscriptions again.

How the state of each stack is decided:

| State | How it is decided |
|:--|:--|
| Queued | The jobs of that stack have not appeared yet |
| Running | A job is running (the current stage is shown as checking the difference, applying, or live specs). Or the last stage has not finished yet |
| Succeeded | It has finished through the last stage (live specs). For vending, all landing zones have finished |
| Failed | A job has failed. A link to the log of that job and the reason the pipeline wrote are shown |
| Cancelled | A job was cancelled |
| Skipped | It stopped before this and did not run |

When a run has stopped, the reason and what to do next are shown above and below the progress (so that the operator understands without opening GitHub).

| Situation | How it is told | What is shown |
|:--|:--|:--|
| Waiting for its turn | The shown run is "Queued" and another run of the same pipeline is running (the workflow's concurrency runs them one at a time) | The kind of the earlier run, who started it, its current stack and stage, a link to GitHub, and that waiting is enough |
| Waiting for approval | The state of the run on GitHub is `waiting` (the repository environments have required reviewers) | That approving on GitHub lets it continue |
| Failed | The result of the run is a failure | The reason, on the row of the failed stack. Jobs that failed outside the stacks (such as the settings check) are listed separately. What to do next (wait for the automatic retry → run it again → read the reason and fix the settings → report it in an issue on the template), and that resources keep costing money while it is stopped |
| Cancelled | The result of the run is cancelled | That it can be run again |
| Applying changes, or the daily run, failed | The newest run is a failed run started by a merge into `main` or by the schedule (not shown when a later run has started: the later run applies everything on `main`) | What failed and why. What to do next (wait for the automatic retry → choose "Deploy the platform" → read the reason and fix the settings → report it in an issue on the template). The progress stays that of the last deploy or destroy |

- The pipeline first retries a failure automatically ([DES-002](DES-002-control-plane.en.md)). A failed apply or destroy is retried inside the job, after
  2 minutes and after 5 minutes. For other failures, `retry.yaml` runs only the failed jobs again after 2 minutes (up to twice). If it still does
  not pass, it becomes "Failed" in the table above.
- The reason of a failure uses the same mechanism as the checks of a request (10.3). The portal reads the annotations (`::error::`) the pipeline wrote
  on the result of the job. When terraform plan or apply fails, `alzkit ci annotate-terraform` writes the summary and the description of the error.
  When a live spec fails, the last retry writes the description of the failed check and the reason (`tests/spec/failure_notes.py`).
  A reason is also written when `terraform init` fails three times in a row, and when an `alzkit` command ends unexpectedly.
  The ID of a job is the ID of its check run, so the annotations of a failed job can be read as they are.
  The annotations of a finished job do not change, so they are read once per job and kept for a day.
- The jobs of a run are read 100 at a time, to the end. With many landing zones, the platform pipeline has more than 100 jobs
  (each landing zone has several jobs).
- For failures without a written reason, and when the annotations cannot be read, only the link to the log is shown.

### 7.3 Template updates (turn the changes into a pull request)

A user's repository is a copy of the template and is not connected to it. A platform administrator takes in the changes of a new
version of the template from "Take in the template's changes" on the Admin page (FR-SET-07,
[ADR-0052](../adr/ADR-0052-template-updates-with-a-throwaway-app.en.md)).

The portal only opens a page of the public introduction site (`update.html#<owner>/<repository>`) and takes no part in the update.
This keeps the permission to rewrite workflows away from the portal (10.5).

| Step | Who | What happens |
|:--|:--|:--|
| 1 | The page | For a public repository, shows the titles of the changes that can be taken in and the number of files that change. If the repository is up to date, it ends here |
| 2 | The person | On GitHub, creates a throwaway GitHub App and installs it only on their repository (two buttons) |
| 3 | The page | Compares, for each file, the version taken in before, the latest version of the template and the user's current one, and decides what to take in. Places a branch with the changes (`update/<version>`) and records the version taken in in `.github/template-version`. The branch is made only after the placed content is confirmed to equal the template's |
| 4 | The page | Removes the app from the repository and throws the key away. Shows the files the user had also changed and the settings that were kept |
| 5 | The person | Opens a pull request on GitHub, looks at the checks and the plan, and merges it. The pipelines on `main` apply it to the platform and the portal |

Files under `config/` are the settings the user writes, so when the template changed them too, the user's files are kept. Other files
are set to the template's version. The code is `portal/site/setup/update.ts` (the rules and the calls to GitHub) and `UpdateApp.tsx`
(the page). The flow of the throwaway app (create, install, work, remove) is the one the protection of `main` uses (`throwaway.ts` and `ThrowawaySteps.tsx`).

## 8. Platform state

| State | How it is decided | What the portal does |
|:--|:--|:--|
| Initial setup not done | There is no GitHub App | Guides platform administrators to the initial setup. Shows users only the documents |
| No platform | There is no hierarchy under the top-level management group | Guides platform administrators to deploy. Requests and the cost and compliance views are stopped |
| Deploying or destroying | In the platform pipeline, a manual deploy or destroy is waiting or running (7.2) | Shows the progress to platform administrators. Tells users on the home screen and in the sidebar. Requests are stopped |
| Platform exists | None of the above | All features can be used |

Applying everyday changes, which runs on merges and in the daily runs, is not treated as "Deploying" (the platform stays usable). It is shown in the history in "Administration".
While GitHub cannot be asked, it is treated as if nothing is running, and the other screens can be used as they are.

The screens do not stop when Azure or GitHub cannot be used.

- While Azure cannot be read, the frame of the portal still opens. Whether the platform exists is the value from the last successful read, and a notice at the top says that Azure cannot be read
  (the documents, the list of requests, and the progress of platform deployments do not read Azure). The notice goes away by itself when Azure can be read again
- When an operation on GitHub fails, the portal tells apart what waiting fixes and what it does not. When the App was removed from the repository or deleted
  (the portal checks the state of the App again on every failure), it guides to redoing the initial setup. When GitHub refused (401, 403), it guides to checking the permissions of the App. Otherwise it says to wait a moment and try again
- While a progress screen (platform deployment, a request, the list of requests) fails to read again, it keeps showing what it read last,
  and says that the latest state could not be read and why (with nothing shown, the progress looks stopped). The notice goes away by itself once it can be read
- When rendering a screen throws, the page does not go blank. The frame stays, and the portal says that the screen could not be shown and where to report it

## 9. Screens

| Screen | Content | Requirements |
|:--|:--|:--|
| Home | Summary of your own subscriptions (costs and budgets, scores, non-compliance), requests in progress, notices (9.4), platform state | FR-PRT-06, 17, 19 |
| Subscriptions | Summary, costs, security, compliance, recommendations | FR-PRT-14, 16, 18 |
| Costs | Platform costs and the share charged to each landing zone (cost allocation) | FR-PRT-15 |
| Requests | Choosing a kind, forms, the list and progress of your own requests, approval and rejection (platform administrators), questions | FR-PRT-02–09 |
| Architecture diagram | Three views: hierarchy, network, and stacks. State and information for each element | FR-PRT-20–25 |
| IP addresses | Pool usage and free space, assigned VNets, reserved ranges (9.3) | FR-PRT-28 |
| Teams | Your own teams (all teams for platform administrators). Adding and removing members, registering apps, usable subscriptions, change history ([DES-008](DES-008-teams.en.md) chapter 10) | FR-PRT-29 |
| Ledger | The subscription ledger (definition, Azure state, IP addresses, and approved requests in one row), the Private DNS zone ledger, the firewall rule ledger, the exemption ledger, the permission ledger (9.6) | FR-PRT-30–34 |
| Documents | The documents of this repository. Table of contents, search, diagrams | FR-PRT-10 |
| Course | The course for platform administrators. Screen recordings (GIFs) for each chapter, and marks on the chapters read (9.8) | FR-PRT-36 |
| Advice | The configuration advice and questions agents. Advice history, usage limits (9.5) | FR-AGT-01–06, 08–11, 13 |
| Administration (platform administrators only) | Requests waiting for approval, deploying and destroying the platform, platform settings, recommendations (whole platform; 9.2), the administrator investigation agent (9.5), scheduled notifications (9.4), delivery of Entra ID logs, agent usage (9.5), template updates (7.3), initial setup | FR-PRT-12, 13, 17, 26, 27, FR-SEC-08, FR-MGT-04, FR-AGT-07, 11, 12, FR-SET-07 |
| Introduction (no sign-in) | Introduction to the portal. Shows how the main screens work with GIFs recorded with sample data. Reached from the footer (9.7) | FR-PRT-35 |

The "Administration" screen shows the initial setup first until it is done, and after that, deploying and destroying the platform first.
Deploying and destroying the platform shows the current state, two buttons, the progress of the current run (or the last one if none), and the history of the last 10 runs.
Pressing a button opens a confirmation window that says what will happen. Destroy is a red button, and cannot be pressed until the top-level management group ID is entered.

Rules for the screens (FR-PRT-19):

- Japanese and English. The language is switched at the top right of the screen, and the choice is remembered ([ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md)).
  Technical terms come with a short explanation on the spot.
- Everything can be operated with the keyboard alone. The focus position is visible. States are shown not only with color but also with symbols and text.
- On a smartphone, you can do the same things as on a PC. The rules are in the table below.
- Loading, zero items, failure, and no permission are shown with the same components on every screen.
- Light and dark color schemes follow the device settings.

Rules for smartphones: there is one set of screens, and only the arrangement changes with the width and the way of operating (finger or mouse). No separate screens are made for smartphones.

| Part | Rule |
|:--|:--|
| Title band | At widths of 860px or less, it is made lower and stays at the top of the screen. The menu can be opened even from the middle of a long document. The menu opens over the body, and does not move the reading position |
| Sidebar | Moves below the body. The list of document headings is not useful at the bottom, so it is shown folded before the body |
| Tables | At widths of 600px or less, each row becomes one card. The first column is the card's title, and the other columns are stacked vertically with the column heading in front. No horizontal scrolling |
| Diagrams | Text cannot be read when a diagram is fitted to the width, so a "Show larger" button is shown below the diagram. Pressing it shows the diagram full screen at its original size. Parts that do not fit are seen by moving with a finger |
| Things to press | On devices operated by finger, buttons, input fields, and links in menus and lists are about 44px high (not below 40px). Links inside text keep the line height |
| Input fields | Text is 16px or larger. If it is smaller, iOS zooms the screen while typing |
| Switches | Switches inside a screen (the views of the architecture diagram, costs and compliance) wrap to fit the width. They do not break in the middle of a name |
| Charts | Shrink to fit the width. No horizontal scrolling. Pressing a bar with a finger shows its value |
| Notches at the edges | On devices with notches or rounded corners at the edges of the screen, content is moved inward by that amount |

New screens also follow these rules. Add the screen to the smartphone tests in `tests/e2e/test_navigation.py`.

The look of the screens is the style of an old personal blog. It is a place people open every day, so friendliness as something to read comes before the plainness of an admin screen.

| Part | Rule |
|:--|:--|
| Frame | A paper-colored body on graph paper. From the top: the title band, the tab-shaped menu and search box, the body column and the sidebar on the right, the footer |
| Body column | "Posts" are stacked vertically. A post has, in order, a date tag, a title, the body, and a footer note (category, document number, updated date) |
| Sidebar | Boxes are stacked vertically. Every screen shows the profile (name, role, sign out), the platform state, and the categories (document kinds and counts). Boxes for each screen (recent documents on Home, the list of headings on Documents) are added below them |
| Colors | Decided in one place, `portal/src/styles/tokens.css` (unbleached paper, an indigo band, a vermilion seal). Diagrams are also drawn in the same colors |
| Fonts | Titles in Mincho (serif), body in Gothic (sans-serif). Only fonts on the device are used; nothing is loaded from outside |
| Links | Underlined. Links already visited change color |

### 9.1 Architecture diagram

It shows what is in Azure, overlaid with the settings and the run status of the pipelines
(FR-PRT-20–25, [ADR-0020](../adr/ADR-0020-live-architecture-diagram.en.md)).
The diagram is not stored. Each time the screen asks, the API (`GET /api/diagram`) builds it from the following 3 sources.

| Source | What is read | How it is read |
|:--|:--|:--|
| Actual configuration | Management groups, subscriptions, VNets and peerings, network managers, the number of private DNS zones, log destinations, the number of policy assignments, the parts only in `production` (firewall, gateways, Bastion, DNS Private Resolver, DDoS protection plan) | The portal's identity reads them with Azure Resource Graph. Kept for 15 seconds |
| Intended configuration | Management group hierarchy, platform subscriptions, regions, landing zone definitions, stacks | `config/` in the release. Names and IDs in Azure are decided by the naming rules (`alzkit.naming`) |
| Run status | The last run of the platform pipeline and the recent runs of the vending pipeline | GitHub runs and jobs. Kept for 10 seconds. Jobs of finished runs are not read again |

The API returns elements (which have a state and information) and, for each view, how they are arranged (which element is inside which).
The screen only draws them as nested boxes, and knows nothing about Azure.
There are 3 views. The same element appears in a different place in each view.

| View | Arrangement |
|:--|:--|
| Hierarchy | Inside management groups, management groups and subscriptions. Inside subscriptions, what the platform created (hubs, spokes, log destinations, and so on) |
| Network | Shared (network management, name resolution, DDoS protection) and regions. Inside a region, hubs; inside a hub, the hub's parts and the spokes connected to it. Spokes show a tag saying whether they are connected or waiting for connection. Spokes of landing zones that do not connect to a hub are placed directly under the region |
| Stacks | Stacks in deployment order. Inside a stack, what that stack creates. Vending, one landing zone at a time |

An element has one state. When more than one applies, the one higher in the table is shown.

| State | How it is decided |
|:--|:--|
| Destroying | A platform destroy job is running in the stack that creates the element. Or it is being deleted in Azure |
| Deploying | An apply job is running in the stack that creates the element (for vending, that one landing zone). Or it is being created or changed in Azure |
| Failed | A job of that stack failed, and later runs have not yet fixed that stack. Or creating or changing it in Azure remains failed |
| Drifted | The difference check of that stack found differences in a deployed environment, and an apply has not yet succeeded |
| Healthy | It is in Azure, and none of the above applies |
| Not deployed | It is in the settings but not in Azure |

- Run status is read at the granularity of stacks. Elements created by the same stack all have the same state.
  The progress of each element is known from whether it is in Azure (while deploying, those that exist stop being "Not deployed";
  while destroying, those that are gone become "Not deployed").
- The source of "Drifted" is the step `Differences found` of the difference check (plan) job. In an environment that has state,
  it is left as succeeded only when there is at least one change. The plan of a first deployment is not treated as a difference.
  It is read the same way in the daily run (drift detection) and in the run after a merge. Which resources differ is not shown in the diagram.
  Platform administrators are shown a link to the run it came from.
- The top-level management group is part of the always-on part, created by seeding. It has no stack, and stays "Healthy" even when the platform is destroyed.
- The canary hierarchy is not drawn (the portal's identity can read only under the production top-level management group).
  Canary stacks are shown by name only in the stacks view, and get a state only when the pipeline has reported something.
  The portal's own stack is not shown.
- If there are management groups or subscriptions under the top-level management group that are not in the settings, they are drawn with "Not in the configuration".
- While GitHub cannot be asked (no GitHub App yet, GitHub does not answer), the state is decided only from what Azure says,
  and the screen says so.
- What is shown: the shared parts of the platform (management groups, hubs, shared parts, stacks) are shown to everyone.
  Subscriptions and what is inside them are shown only if the person can see them (the same check as chapter 4). Platform administrators see everything.

Updates (FR-PRT-23):

- The screen reads again at the interval the API returned: 15 seconds while a pipeline is running, 60 seconds when not.
- GitHub is asked once every 10 seconds and Azure once every 15 seconds, however many people are looking. If nobody is looking, they are not asked.
- When the portal sees that a pipeline has finished, it also reads the platform state and the list of subscriptions again.
- Notifications from GitHub (webhooks) are not received. They would need an endpoint and a way to push to open screens,
  which does not fit a setup that stops while not used (chapter 2).

How the screen is built (FR-PRT-24):

- Boxes are drawn as nested HTML lists, and wrap to fit the width. It is not a diagram connected with lines.
  On a smartphone, they stack vertically and can be read without moving sideways. They can also be followed as they are with a screen reader and the keyboard.
  No component to calculate the layout is needed. Connections (spokes and hubs) are shown with nesting and tags.
- States are shown with the color of the band on the left of the box, a symbol, and text. The count tags for each state double as the legend. Pressing one keeps only the elements in that state and dims the others.
- Search looks in names, descriptions, and information (address ranges and so on).
- The size can be changed from 50% to 150%. "Expand" opens it full screen. Parts that do not fit are seen by moving.
- "Show as a list" shows the same content as a table.
- Selecting an element shows its information at the bottom of the screen: kind, state and its reason, since when, the stack that creates it,
  and information for each element (address ranges, connected VNets, person in charge, budget, number of assigned policies, and so on).
  Subscriptions also show this month's cost, the score, and the counts of non-compliance and recommendations (the same as the summary in 9.2).
  From there you can go to the cost and compliance screen, advice about that subscription (9.5; it opens with that subscription chosen),
  requests about that subscription (only for people who can request), and the deploy and destroy screen (platform administrators only).

The parts only in `production` (firewall, VPN and ExpressRoute gateways, Bastion, DNS Private Resolver, DDoS protection plan)
are drawn only when they are turned on by toggles. Their names are decided by the same naming rules as the connectivity stack.

- Hub parts appear inside the hub in the network view, and inside the connectivity stack in the stacks view. They do not appear in the hierarchy view
  (the inside of the subscription would be filled with parts).
- The firewall shows its private IP. Every part shows its SKU.
- Connections to on-premises (gateway connections, ExpressRoute circuits) are not drawn. Platform administrators create them in Azure
  ([OPS-003](../operations/OPS-003-operations.en.md)), and they are not in the settings.

### 9.2 Costs and compliance

Costs, security, compliance, and recommendations for each subscription, and the cost allocation of the platform
(FR-PRT-14–16, 18, [ADR-0015](../adr/ADR-0015-platform-cost-allocation.en.md),
[ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md)).
All of it is read from Azure by the portal's identity. The only thing the portal keeps is a copy of the cost results it has read.

| Screen | Location | Content |
|:--|:--|:--|
| Cards on Home, information in the architecture diagram | `/`, `/diagram` | Summary per subscription. This month's cost and budget, score, counts of non-compliance and recommendations |
| Subscriptions | `/subscriptions/<ID>` | 4 summary cards and switches (costs, security, compliance, recommendations) |
| Platform costs and cost allocation | `/costs` | Platform costs, the formula, the share charged to each landing zone, the breakdown of platform costs |
| Recommendations (whole platform) | `/admin/recommendations` | Platform administrators only. Unmet recommendations of all subscriptions, and the platform-wide exemptions in place |

How costs are read:

| Item | Rule |
|:--|:--|
| Where it reads | Cost Management queries. 2 per subscription (daily amounts, and amounts per month, resource, and service). This month and last month |
| When it reads | In the background, when a screen needs it. Until reading finishes, the screen shows "Calculating" and asks again every 5 seconds |
| Order | One at a time, because Azure throttles queries. If refused, it waits for the number of seconds Azure gives |
| Copy | Results are kept in `cost` in the table and reused for 6 hours. Even when they are old, the previous results are shown while reading again |
| Failure | Shows "Could not read" and reads again after 10 minutes |
| New month | Results read in the previous month are not used (the pair of this month and last month would not match) |
| Granularity kept | Per-resource amounts are kept for up to the 200 largest costs per month. The rest are grouped by service |

- The month-end forecast is the cost so far ÷ days passed × days in the month. Azure's forecast is not used (it would add queries).
- The comparison with last month compares amounts up to the same day. An amount from the middle of the month is not compared with the whole of last month.
- The budget is the amount in the landing zone definition (`budget`) and, for the platform subscriptions, in the platform settings (`budgets`). Azure budgets
  are not read.
- The breakdown by tag reads resource tags with Azure Resource Graph and matches them with the per-resource amounts.
  Because it splits by the current tags, even tags added later can split last month's costs.
- Cost allocation is calculated from the kept costs each time it is shown. The result is not stored. The formula is as in ADR-0015.
  What counts as platform costs is the platform subscriptions and the always-on part's subscription.
  This month's amount is shown as "an estimate".
- A subscription that was just created has a period when its costs cannot be read. That does not stop the whole.
  - One that is not in the cost data yet (Cost Management refuses with 404; one to two days) is kept with costs
    of 0. The cost page of that subscription says they are not there yet. The same goes for platform subscriptions.
  - When the costs of a vended subscription have never been read and the read fails (about 30 minutes, until the
    permissions take effect), cost allocation counts it as 0 and the screen shows how many could not be read.
    The portal reads again every 10 minutes.
  - When the platform costs cannot be read, cost allocation is not shown (the amount to split is unknown).
- Anyone can see the cost allocation screen. The platform costs and breakdown are the same for everyone.
  Rows for each landing zone are only those the person can see (all for platform administrators).

How security, compliance, and recommendations are read: with Azure Resource Graph, kept for 10 minutes.

| Switch | What is read | What is shown |
|:--|:--|:--|
| Security | Defender for Cloud secure score, the score of each control, unhealthy assessments | Score, the table of controls (largest points lost first), recommendations (highest severity first; description, remediation steps, affected resources, points gained by fixing) |
| Compliance | Policy non-compliance (per assignment and policy), the non-compliance messages of the assignments, the names and descriptions of definitions | Non-compliance per assignment (deny ones first), affected resources, exemptions in effect and their expiry dates |
| Recommendations | Azure Advisor recommendations | Highest impact first. Category (cost, reliability, performance, operational excellence; the security ones are shown on the security screen), description, affected resources |

- For non-compliance with the platform's assignments, the name to write in an exemption request (`<management group>/<assignment name>`) is shown,
  and people who can request are shown a link to the request. It is not shown for assignments that are not the platform's (such as those Defender for Cloud creates itself).
- Exemptions in effect are read from the landing zone definitions and from those the platform adds for the sets of services (expired ones are not shown).
  What is in Azure is not counted again.
- The names, descriptions, and steps of Defender for Cloud recommendations, and the names and descriptions of policies, are read in the language of the screen (Azure is told the language of the screen).
  Those for which Azure has no text in that language are shown in English as they are. The text of recommendations is read only once per kind of assessment and language, and kept.
  Advisor recommendations are shown in English as they are, because Azure does not return Japanese for them.
- Non-compliance with the Microsoft Cloud Security Benchmark assignments (v1 and v2) is not shown under compliance. The same items appear in the security recommendations.
  Recommendations carry the name of the policy definition they come from, and people who can request are shown a link to an exemption request with it filled in.
  It is not shown for recommendations that do not come from a policy (such as vulnerability findings).
- Of the exemptions in effect, those that exclude a benchmark policy (`mcsb`) are shown by the policy name.
- Recommendations (whole platform) reads unhealthy assessments grouped by recommendation. They are ordered by highest severity,
  then by the most subscriptions affected. From a subscription name, you can go to the security view of that subscription.
  Those that come from benchmark policies are shown a link to a "Platform-wide exemptions" request with it filled in.
- The platform-wide exemptions on the same screen are read from the management group exemptions in Azure (those for the benchmark assignments).
  v1 and v2 are combined into one, and where each came from (a request by a platform administrator, the platform design, overlap with ALZ) is shown
  ([DES-003](DES-003-governance.en.md) section 3.9).
- The score trend is drawn from the scores left by the runs of the scheduled notifications (9.4). Azure does not return past scores.
  It is shown once 2 or more runs are left. Weekly, up to half a year (26 runs).

Rules for charts:

- What a single number is enough for is not made into a chart (summary cards, the bar comparing with the budget).
- Daily costs and the score trend are bar charts. One color (indigo). Selecting a bar (hovering with the mouse, pressing with a finger, moving with the arrow keys)
  shows that day's value. "Show as a table" shows the same content as a table. For the score trend, the first and last scores and their difference are also written as text.
- Breakdowns are tables with horizontal bars, largest amount first. One color. "Other" is a lighter color.
- State colors (yellow over 80% of the budget, red over 100%) are used only for states. They are also shown with text and symbols.

### 9.3 IP addresses

The uses and free space of the address pools, assigned VNets, and reserved ranges (FR-PRT-28,
[DES-001](DES-001-architecture.en.md) 10.9, [DES-005](DES-005-network.en.md) chapter 2).
The only ledger is the IPAM of network management (AVNM). The portal keeps neither a ledger nor a copy of the numbers.

| Item | Rule |
|:--|:--|
| Where it reads | The list of IPAM pools, and the "usage" and "associated resources" of each pool. 2 calls per pool, up to 8 at the same time |
| Numbers | Total, assigned, free, and the free ranges are shown as IPAM returned them. The portal does not calculate them |
| Time kept | 1 minute. When a platform deploy or destroy finishes, what was kept is dropped and read again |
| Pool label | The pool's description (set by Terraform). The name in Azure is added in small text |
| When there is no network yet | The list of pools comes back as "none", so it shows "There are no address pools yet" |
| When there is no platform | It does not read. It shows "Addresses can be shown only while the platform exists." |

The screen (`/addresses`) has these 4 parts, from the top.

| Part | Content |
|:--|:--|
| Free space for vending | For the vending pool of each region, the amount of free space and the largest free block (VNets larger than this cannot be vended) |
| Pools | Nested as region → purpose. Range, band (where the used parts are within the range), a sentence with the numbers, free ranges (shown folded) |
| Allocated VNets | VNet, subscription, range, number of addresses, pool, date assigned |
| Reserved ranges | Ranges used outside Azure (on-premises and so on). Name, use, range, number of addresses, pool |

- IPAM returns both assignments to VNets and reservations (static allocations) as resources associated with the pool.
  Reservations are counted as assigned (verified in the live environment). The portal splits them into two by resource type.
- Pools, their numbers, and reserved ranges are the same for everyone. For assigned VNets, only the platform's (hubs) and
  those of subscriptions the person can see are shown; for the rest, only the count is given (all for platform administrators).
- The band is for showing positions. It has one color, and the same thing is written with numbers in the sentence below.
  No band is drawn for IPv6 ranges (the numbers are shown).
- The operations that read usage and associated resources are not included in the Reader role (they are treated as actions, not reads).
  The portal's identity is assigned a role `alz-portal-addresses` with only these two operations, on the connectivity subscription
  ([DES-002](DES-002-control-plane.en.md) chapter 4). It includes neither the operation that allocates addresses nor the ones that change pools (FR-PRT-13).
- Requests to vend and to extend VNets use this free space (10.2).
- Reserving and releasing are done by request (10.6). From "Reserved ranges" on the screen, you can go to the request form.

### 9.4 Scheduled notifications

High-risk items are grouped by subscription and shown in "Notices" on Home. When turned on in the settings, they are also sent by email
(FR-PRT-17, [ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md)).

| Item | Rule |
|:--|:--|
| Targets | Unhealthy Defender for Cloud recommendations with severity "High", and non-compliance with policy assignments marked as important in the settings (`notifications.policies`). Both come with the number of affected resources. For vended subscriptions, also the exemptions in the landing zone definition that expire within 30 days or have expired (with the expiry date and the days left; they keep appearing until extended or removed). Also what the pipeline cannot clean up after a part is switched (clean-up; `src/alzportal/followups.py`): the Recovery Services vaults made by the policy that remain after automatic VM backup (`vm_backup`) is disabled (on that subscription, with the number), and Sentinel (`sentinel`) being enabled while no Entra ID logs reached the Sentinel workspace for 7 days (on the security subscription; a tenant administrator runs the seed) |
| Frequency | Settings (`notifications.frequency`). `weekly` is every Monday, `daily` is every day. Both at 8:17 Japan time (the job schedule is written in Coordinated Universal Time). This avoids the busy minute 0 of each hour |
| What runs it | A Container Apps job (`caj-<root_id>-notify`). It runs `python -m alzportal notify` with the same release and identity as the app. It does not retry (so that the same email does not arrive twice). The time limit is 4 hours |
| New items | Items that were not in the previous notices are marked and listed first. The order is: new ones, exemptions (earliest expiry first), clean-up, security, then those with the most resources |
| Notices | For each subscription, only the latest run is kept (`notice`). Home shows, of the subscriptions the person can see, only those with items, most new items first. From an item you can go to the security or compliance screen. Exemptions go to the exemption ledger, which shows the expiry dates. Clean-up goes to the document with the steps |
| Score | Each run keeps that day's secure score (`score-<ID>`). Used for the trend on the security screen (9.2) |
| Recipients | For vended subscriptions, `owner` in the landing zone definition. For platform subscriptions, the security contact (`contacts.security`). A recipient gets one email covering all the subscriptions they are responsible for. Recipients with no items get nothing |
| Email | When turned on in the settings (`notifications.email`), the portal stack creates the sending endpoint (Communication Services) and the sender (an Azure managed domain), and passes the endpoint address and the sender to the app and the job. Authentication is by the portal's identity only (key authentication is turned off). Opens and link clicks are not recorded |
| Sending volume | An Azure managed domain can send up to 5 emails per minute and 10 per hour (this cannot be raised). It waits 13 seconds between emails, and when it hits the limit, it waits for the time Azure gives and sends again with the same number. One run keeps sending for up to 3 hours. Recipients that could not be sent to are kept in the run's record |
| Content | The subject has the number of items and the number of new ones. The body has the items for each subscription and a link to that subscription's screen in the portal. If there are exemptions, it adds a note to submit a request to extend or remove them (a change to the landing zone). If there is clean-up, it adds the steps. Replies are not accepted |
| When there is no platform | Nothing is done (no notices and no emails) |

In "Scheduled notifications" on the administration screen, platform administrators do the following.

- Check the settings (frequency, policies marked as important, recipients, whether email is on, and the sender). To change them, use the "Platform settings" request (10.6).
- Run it right away. The portal only starts the job; collecting and writing is done by the job (the portal's identity only has a role
  that starts the job; [DES-002](DES-002-control-plane.en.md) chapter 4). If the previous run has not finished, it is refused.
- Send one test email to an entered address. Only when the settings send email too and the sending endpoint exists.
- See the run records (the last 10 runs). Runs that have not finished after 4 hours are shown as "Stopped partway".

| API | Who | Content |
|:--|:--|:--|
| `GET /api/notices` | Anyone | The person's notices and the time they were last checked. Empty while there is no platform |
| `GET /api/platform/notifications` | Platform administrators | Settings and run records |
| `POST /api/platform/notifications/run` | Platform administrators | Run it right away (start the job) |
| `POST /api/platform/notifications/test-mail` | Platform administrators | Send a test email. The recipient is `to` |

The security screen (`GET /api/subscriptions/<ID>/security`) also returns the score trend (`history`).

### 9.5 Agents

Users ask AI agents for advice about Azure and the platform (FR-AGT-01–15, [ADR-0036](../adr/ADR-0036-agents-on-foundry-projects.en.md)).
There are 3 agents. All of them only read and do not change Azure. All of them can read the information shown on the portal's screens, with the
same permissions as the person who asked (FR-AGT-14; the tools table below).

| Agent | Who | From where | What it reads |
|:--|:--|:--|:--|
| Configuration advice | Anyone | The advice screen | The platform's structure and rules, documents (user guides, design documents, decision records), Microsoft Learn, prices, portal information. If a subscription is chosen, its resources. It produces a recommended configuration |
| Questions | Anyone | The advice screen, the architecture diagram | The same as configuration advice. When asked how to build something, it produces a recommended configuration with the same rules as configuration advice (FR-AGT-15) |
| Administrator investigation | Platform administrators only | The administration screen, notices on Home | The configuration of the whole tenant, the operations log workspace, runs of the platform pipeline, the portal's record of operations, the platform settings, platform-wide recommendations, portal information (for everyone), Microsoft Learn |

Screens:

| Screen | Content |
|:--|:--|
| Advice (`/consult`) | Tabs switch between configuration advice and questions. A new advice session (a field to choose a subscription, a question field, usage limits) and past advice sessions (50, newest first) |
| One advice session (`/consult/<ID>`, investigation is `/admin/investigate/<ID>`) | Questions and answers in order. Answers are shown in Markdown, with the kinds and counts of tools used and the seconds taken. The person themselves sees a rating for each answer (helpful, not helpful) and a field to ask a follow-up. When a platform administrator opens someone else's advice session, it is read only |
| Recommended configuration | Shown as a card inside the answers of configuration advice and questions. Where to vend and why, kind, VNet size, subnets, services to use with their SKUs and reasons, rules to follow, an approximate monthly cost, what is not decided yet, the documents it is based on. The person themselves sees "Request subscription vending with this configuration" |
| Draft of a vending request | When opened from a recommended configuration (`/requests/new/subscription?proposal=<ID>`), it shows a form filled in with the display name, where to vend, kind, budget (the approximate monthly cost plus 20%, rounded up to the nearest JPY 1,000), VNet, and subnets. The reason field is filled in with a summary of the recommended configuration. The flow until it is submitted is the same as other requests |
| Investigation (`/admin/investigate`) | New investigations and past investigations of the administrator investigation agent. When opened from "Investigate this" in the notices on Home, a question describing the items of that subscription is already filled in |
| Agent usage (administration screen) | This month's counts, token counts, and estimated cost per agent and model and per user. Model versions and their retirement schedule (marked when fewer than 90 days remain). The last evaluation (date and time, pass or fail, the judgment, score, and reason for each question, cost; `evaluation.json` from the release container is kept for 1 hour; if it cannot be read, it says so). The number of ratings users gave, and advice sessions that were not helpful. Recent advice sessions (for everyone; they can be opened and read) |

Until an answer comes (it can take about a minute, because the agent looks things up with tools), the question field is disabled, and the screen shows that it is waiting.
When it cannot answer (busy, usage limit used up, stopped by the filter), the reason is shown, and the question that was written is not erased.

Usage limits (FR-AGT-13):

- Next to the question field, bars show how much of the two allowances (the short allowance and the weekly allowance) has been used, and the times they reset to 0. Over 80%, a warning is shown;
  when used up, the reset time and how to send a question when in a hurry are shown, and the question field is disabled. The API also refuses (429), with the reset time.
- Platform administrators are shown "No limit". What they use is counted and shown in the usage view.
- Usage is the token counts of each answer (new input, input read from the cache, input written to the cache, output),
  converted to JPY with the unit prices in `config/agents.yaml` and added up. Even if an answer fails partway, what was used is counted.
- One person can ask only one question at a time (asking several at once could slip past the allowance check).

The flow of one question:

1. The portal checks who is using which agent about which subscription. The subscriptions are only vended ones
   that the person can see. Investigation is for platform administrators only.
2. It decides the project to use: `admin` for investigation, `lz-<landing zone name>` if a subscription is chosen, `shared` if not.
3. It builds the agent definition (instructions, model, tools), and looks for the version with that tag (hash) in the project. If there is none, it creates it.
   The version is kept inside the portal.
4. It sends the question with the version specified. Portal information (who, today's date, the chosen subscription) is added in a message
   with the developer role, separate from the user's question. Follow-up questions are linked with the ID of the previous response.
5. When the agent calls a portal tool, the portal runs it filtered with that person's permissions, and returns the result. There is a limit on the number of calls,
   and calls beyond it are refused without running (the function that produces a recommended configuration is not counted, because it does not look anything up; even if the agent looks up too much,
   the recommended configuration remains). The whole response is cut off at 3 minutes.
   The tools call the functions that build the screens (`Directory.visible_to`, `Posture`, `Costs`, `Notices`, `Addresses`, `Requests`, `Ledger`)
   as they are, with the same filtering as the screens. Subscriptions and requests that cannot be seen are answered as if they do not exist
   (not even whether they exist is told).
6. The answer, the tools used, the token counts, and the estimated cost are recorded and added to the allowance.

| Tool | Who | Content |
|:--|:--|:--|
| Azure (ARM MCP) | Chosen subscription, investigation | Read tools only. The project identity is Reader, so it can read only that subscription (for investigation, the whole production hierarchy). When no subscription is chosen, only the definitions of resource types. The pricing tools are not included (`retail_prices` is used) |
| Microsoft Learn (MCP) | All | Searching and reading documents |
| `platform_overview` | All | The platform's structure and rules (regions, management groups, network, parts, guardrails, request kinds, cost allocation) |
| `search_docs`, `read_doc` | All | The documents of this repository (user guides, design documents, decision records) |
| `my_requests`, `request_detail` | All | The list of requests and questions, and the content of one (what changes, progress of checks and apply, approval and rejection, answers). Users see their own, platform administrators see everyone's. The same as the requests screen |
| `my_subscriptions` | All | Subscriptions that can be seen, permissions, whether requests can be made, this month's cost and budget, score, counts. The same as Home |
| `subscription_posture` | All | Score and its trend, recommendations, non-compliance and exemptions, Advisor recommendations, this month's cost. The same as the subscription screen |
| `subscription_costs` | All | Cost breakdown (day, service, resource group, resource), comparison with last month, forecast, budget, cost allocation. The same as the costs screen |
| `landing_zone_definition` | Owners and Contributors of that landing zone, platform administrators | The landing zone definition on `main` (budget, permissions, network, exemptions, Defender for Cloud plans). The same permissions as the request form. Readers cannot read it |
| `ledger` | All | Ledgers (`view` is `subscriptions`, `dns`, `firewall`, `exemptions`, or `access`). Only what can be seen, the same as the ledger screen. Subscription change history is the 5 newest; DNS zones leave out IDs and shorten links to VNet names only (the shared zones alone are more than 70). Permissions are only the principal, role, scope, what assigned it, and state (for platform administrators there are more than 200) |
| `notices` | All | Notices. Only for subscriptions that can be seen. The same as Home |
| `ip_addresses` | All | Usage and free space of address pools, assignments (the platform's and those of subscriptions that can be seen; for others, only the count), reservations. The same as the IP addresses screen |
| `cost_allocation` | All | Platform costs and cost allocation (only for subscriptions that can be seen). The same as the costs screen |
| `retail_prices` | All | Pay-as-you-go retail prices (in the platform's billing currency, for the platform's regions). Hourly prices also come with the amount for 730 hours a month. Used for the approximate monthly cost of recommended configurations. The ARM MCP pricing tool was hardly ever chosen by the model in evaluations, so this was made a portal function |
| `submit_proposal` | Configuration advice, questions | Produces a recommended configuration. The portal checks its form (where to vend, size, whether the subnets fit in the VNet) and records it |
| `platform_settings` | Investigation | The platform settings on `main` (profile and part toggles, regions, the suffixes for custom Private DNS zone names, budgets, notification recipients, scheduled notifications, agent limits, tags, reservations, platform-wide exemptions), and whether the email endpoint exists. The same as the platform settings request form |
| `platform_security` | Investigation | Platform-wide recommendations and platform-wide exemptions. The same as the administration screen |
| `query_logs` | Investigation | Queries (KQL) against the operations log workspace. Up to 31 days, up to 200 rows. Read with the portal's identity |
| `pipeline_runs`, `platform_events` | Investigation | Runs of the platform pipeline, the current state of each stack (failures, differences; the same as the architecture diagram), and the portal's record of operations |

- Tools that point to a subscription point to it by display name, landing zone name, or ID. If empty, the one chosen on the advice screen.
  Even in question sessions with no subscription chosen, portal information can be read (Azure resources are not read; FR-AGT-10).
  In configuration advice with none chosen, only `platform_overview`, `search_docs`, `read_doc`, `retail_prices`, and `submit_proposal` can be used.
- Tools only for investigation are not put in the other definitions, and in addition the portal checks that the person is a platform administrator before running them.

| API | Who | Content |
|:--|:--|:--|
| `GET /api/agents/usage` | Anyone | Usage limits (the share of each allowance and the reset times) |
| `GET /api/agents/conversations?agent=` | Anyone (platform administrators for investigation) | The list of your own advice sessions |
| `POST /api/agents/conversations` | Same as above | Start an advice session. `agent`, `subscription_id`, `question` |
| `GET /api/agents/conversations/<ID>` | The person themselves and platform administrators | The content of an advice session |
| `POST /api/agents/conversations/<ID>/questions` | The person themselves | Ask a follow-up. `question` |
| `POST /api/agents/conversations/<ID>/turns/<number>/feedback` | The person themselves | Give a rating. `rating` is `good` or `bad` |
| `GET /api/agents/proposals/<ID>` | The person themselves and platform administrators | The recommended configuration and the draft of a vending request |
| `GET /api/agents/stats` | Platform administrators | This month's usage, model versions and retirement schedule, the last evaluation, ratings users gave, recent advice sessions |

When running with sample data, instead of Foundry, a stand-in that answers with fixed scripts (`src/alzportal/demo_agents.py`) is used.
On the portal side, the same processing as the real one runs (finding and creating versions, running tools, records and allowances).

### 9.6 Ledgers

The subscription ledger (FR-PRT-30). The portal keeps no copy of the ledger. Each time it is opened, it reads the following 4 sources and
puts them together into one row per subscription (`src/alzportal/ledger.py`).

| Where it reads | What it shows |
|:--|:--|
| Azure (Resource Graph; the same reads as Home) | Subscription ID, name in Azure, management group, state in Azure, who can see it, and their roles |
| Landing zone definitions (`config/landing-zones/` on GitHub) | Destination, person responsible, workload, budget, access (teams, team apps, people, and so on), VNet size and number of subnets, Defender plans, exemptions (name and expiry date), reservations. The text of request reasons is not shown |
| IPAM (9.3) | The VNet and its address range |
| Request records (Table Storage) | The kind and date and time of approved requests. A link to the request screen is added depending on whether it is your own request (all of them for platform administrators) |

- What can be seen goes through the same filtering as Home (chapter 4). Platform administrators are also shown those that have a definition but are not in Azure yet (waiting for creation).
  Users are not shown those waiting for creation (they have no role yet).
- Costs are overlaid by the screen from the summary of `/api/insights` (the same numbers and the same time kept as 9.2). The ledger API does not read costs.
- When IPAM cannot be read (including when the platform network does not exist yet), the VNet is left empty and the rest is shown.

The state is decided in the following order.

| State | How it is decided |
|:--|:--|
| To be created | There is a definition, but it is not in Azure (shown only to platform administrators) |
| Cancelling | The definition has `removed: true` |
| Decommissioned | The definition has `decommissioned: true` |
| Disabled | The state in Azure is not `Enabled` (disabled, expired, scheduled for deletion, and so on) |
| In use | None of the above |

"Misplaced" is added only when the platform is deployed, by comparing the management group decided by the definition (for decommissioned ones, the management group for decommissioned subscriptions)
with the management group in Azure. It appears before the vending pipeline has run, or when someone has moved the subscription in Azure.

The screen (`/ledger`) has, from the top, counts per state, filters (text search, category, placement, state), the count and saving as CSV, and the table.
Opening a row of the table shows all items and links to the subscription screen, requests, and the Azure portal.
Each item (display name, person responsible, budget, access, VNet, Defender plans, exemptions, reservations) has a link to the request form that changes it.
The links are shown only to people who can submit requests (Owners and Contributors, platform administrators), and only while requests are being accepted. The ledger is never written directly.
CSV saves the rows currently filtered, with all items (a BOM is added so that it opens in Excel, and values that start with `=` and the like get a `'` in front so that they do not become formulas).

| API | Who can use it | Content |
|:--|:--|:--|
| `GET /api/ledger/subscriptions` | Signed-in people | The subscription ledger. Only what can be seen. For platform administrators, also those waiting for creation |
| `GET /api/ledger/dns` | Signed-in people | The Private DNS zone ledger. Only what can be seen. Also returns the suffixes usable for custom names, and the regions of the hubs |
| `GET /api/ledger/exemptions` | Signed-in people | The exemption ledger. Those of landing zones that can be seen, and platform-wide ones |
| `GET /api/ledger/access` | Signed-in people | The permission ledger. Role assignments of subscriptions that can be seen (for platform administrators, also the platform's) |

#### Private DNS zone ledger

The Private DNS zone ledger (FR-PRT-31; the screen is `/ledger/dns`). This also keeps no copy. Each time it is opened, it reads with Resource Graph
the zones (`microsoft.network/privatednszones`) and their links (`.../virtualnetworklinks`) under the root management group,
and matches them with `private_dns_zones` in the landing zone definitions. The category is decided by the resource group and subscription the zone is in.

| Category | How it is decided | Links to hubs |
|:--|:--|:--|
| Created by request | In the custom zone resource group of the connectivity subscription ([DES-005](DES-005-network.en.md) 6.2). The landing zone is the tag `landing_zone` | Checked (created by Terraform) |
| Created by services | In a vended subscription (AKS, PostgreSQL, and others create them themselves) | Checked (created by policy) |
| Shared by the platform | In the shared zone resource group of the connectivity subscription | Not checked (linked to spokes) |
| Other | None of the above (shown only to platform administrators) | Not checked |

- The states are In use, To be created (in the definition but not in Azure), and To be removed (a zone created by request was removed from the definition).
- Users are shown only the shared zones and the zones of landing zones they have a role on. If a link points to a VNet of another landing zone, its name is not shown, only the count.
- The record count does not count the SOA. Hubs without a link are the hub regions where there is no link to that hub's VNet.
- Opening a row shows a link to the Azure portal, and for people who can submit requests, "Add a zone to this landing zone" (the Private DNS zone creation in 10.1).

#### Firewall rule ledger

The Azure Firewall rule ledger (FR-PRT-34; the screen is `/ledger/firewall`, the API is `GET /api/ledger/firewall`).
It lists the platform's common rules (`firewall_rules` in `config/settings.yaml`; the settings in the portal's release) and
`firewall_rules` in the landing zone definitions (`main`). How rules are built is in [DES-005](DES-005-network.en.md) chapter 8 and [DES-006](DES-006-vending.en.md) 7.1.

| State | How it is decided (in order from the top) |
|:--|:--|
| Not in effect | A configuration without a firewall (the part toggle `firewall` is off; free). The rules stay in the definition and take effect when a firewall is placed |
| To be removed | The landing zone was cancelled (`removed`). They are removed by the next run of the vending pipeline |
| To be applied | The firewall policy does not have the rule collection group (`rcg-<root_id>-common` for common rules, `rcg-lz-<name>` for a landing zone). If it exists in every region, the rules are in effect. `properties.ruleCollectionGroups` of the policy is read with Resource Graph. When it cannot be read, this state is not set |
| In effect | None of the above |

- Anyone can see the common rules (they apply to every spoke). Only platform administrators can submit a request to change them (the common firewall rules in 10.1).
- Landing zone rules are shown only for landing zones the person has a role on. The source (outbound) and destination (inbound) are shown with the IP address management assignment (the range of that landing zone's VNet; the content of the IP group). Common rules that do not specify a source are shown with the range of the vending pool.
- The rules the platform adds for the VNet for AI workloads ([DES-006](DES-006-vending.en.md) 7.2) are shown too. They cannot be changed by request.
- Rules can be written only for corp landing zones that have a VNet (`alzkit validate`). At the top of the screen, for each of those landing zones the person can request for, "Request rules for <display name>" is shown.
- Platform administrators are also shown the number of landing zone rule collection groups that one policy can hold (89), and the number used in each region.
- Rows of the subscription ledger also show, for corp landing zones, the names of the rules and an entry point to the request that changes them.

#### Exemption ledger

The policy exemption ledger (FR-PRT-32; the screen is `/ledger/exemptions`, the API is `GET /api/ledger/exemptions`).
It lists `exemptions` in the landing zone definitions (`main`), those the platform adds for the sets of services (only while the set exists; they cannot be
changed by request), and the platform-wide MCSB exemptions (the same as on the administrator recommendations screen; 9.2).
Those of the canary hierarchy are not shown, because they have the same content as the production hierarchy.

| State | How it is decided (in order from the top) |
|:--|:--|
| Stopped (decommissioned) | The landing zone is decommissioned (`decommissioned`). The original assignments do not apply to the management group for decommissioned subscriptions, so it is not created |
| Expired | The expiry date has passed. It is removed by the next run of the vending pipeline |
| To be created | It is not in Azure (Resource Graph finds no exemption with the same name in that subscription). When it cannot be read, this state is not set |
| Expiring soon | 30 days or less until the expiry date (the same number of days as the notice to platform administrators; `alzkit.exemptions.WARN_DAYS`) |
| Active | None of the above. Platform-wide ones are always active |

- Users are shown those of landing zones they have a role on, and platform-wide ones (which apply to every landing zone).
- MCSB policies are shown by display name, not by the definition name (GUID).
- Opening one that is in a landing zone definition shows, for people who can submit requests, "Change, remove or extend" (the policy exemption in 10.1).

#### Permission ledger

The ledger of Azure role assignments (FR-PRT-33; the screen is `/ledger/access`, the API is `GET /api/ledger/access`;
`src/alzportal/access.py`). The aim is to find permissions granted outside IaC, and assignments left behind after their principal was deleted.
The portal keeps no ledger, and overlays Resource Graph (`authorizationresources`) with the landing zone definitions.

| Assigned by | How it is told apart (in order from the top) |
|:--|:--|
| Landing zone definition | The assignment's name is the same as the name the vending stack decides from the access entries of the definition (uuidv5 in the namespace of `stacks/landing-zones`). The record permissions of custom Private DNS zones are also made from the access entries |
| Platform (IaC) | The name is a version 5 UUID (every stack and the seeding decide names with uuidv5). Or the principal is a managed identity of the control plane subscription (such as the Owner that Azure gives to the identity that created a subscription) |
| Azure services | The principal is the managed identity of a policy assignment or a Defender for Cloud plan, or an app of the Microsoft tenant |
| Outside IaC | None of the above. Granted by hand by someone |

| State | How it is decided |
|:--|:--|
| To be created | It is in the access entries of the definition, but there is no assignment in Azure (the team's group does not exist yet, and so on). When Resource Graph cannot be read, this state is not set. It is not set for zone record permissions, because those are seen in the zone ledger |
| Principal not found | The principal type of the assignment is Unknown, or it is not in Entra ID (only when Graph could be read) |
| Active | None of the above |

- Principal names are looked up with Microsoft Graph using `id in (...)`, 15 at a time (what the portal's identity can read with User.ReadBasic.All,
  Group.ReadBasic.All, and Application.Read.All). When they cannot be read, the object ID is shown.
- Team groups are shown with the team name (told apart by the beginning of the unique name). Assignments made from `application` in the definition are shown with
  how it is written in the definition (`<team>/<app>`). Service principals have no unique name, so those not in a definition are not told apart.
- Built-in role names are at tenant scope, so they are read with Resource Graph without a scope, and kept for 1 hour.
- Users are shown the subscriptions they have a role on (and what is under them), and those of the custom Private DNS zones of those landing zones.
  Assignments inherited from management groups (platform identities, policy identities) are shown only to platform administrators. Those of the canary hierarchy are not shown.
- Opening one of a landing zone shows, for people who can submit requests, "Change the users" (the access grant in 10.1).
  For those outside IaC, if they are still needed, move them into the access entries of the definition; if not, remove them in Azure (the portal does not remove them).

### 9.7 Introduction page

A page that shows people who have never used the portal what it can do, and leads to the initial setup ([ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)).
It is outside the portal, on GitHub Pages, and anyone can open it. Its look is separate from the portal itself (old blog style), and it is a clean single page.

| Item | How it is decided |
|:--|:--|
| Location | `https://shuhei0720.github.io/alz-platform/`. The code is in `portal/site/` (`Intro.tsx` and `intro.css` for the introduction page, `setup/` for the setup screens). It uses the same components as the portal and is built separately (`portal/vite.site.config.ts`, `portal/dist/`). The portal pipeline on `main` of the template repository publishes what passed the screen tests. It is static files only, with no API |
| Content | What it solves, what users can do, what platform administrators do, how it works (the flow from a request to Azure, and a diagram of the whole architecture), the three roles, security and governance, costs (monthly estimates of the two profiles), the operations that run by themselves, open source, frequently asked questions, and how to start. As on the other screens, the text is written in the Japanese and English dictionaries (ADR-0048). The language follows the portal's language switch. The title and the description (meta description) also follow the language |
| Ways in and out | The ways in are the README, the portal's footer (at the bottom of every screen), and the guidance on the home page for users who have no subscription yet. The ways out are "Get started" (the setup screens) and GitHub |
| Links to documents | They point to the files on GitHub (the portal's document screens need sign-in). Japanese screens link to the Japanese documents, English screens to the English documents |
| Screen recordings | `portal/public/media/<name>.gif` (Japanese screens) and `<name>.en.gif` (English screens). Both languages are recorded (if the recording of the English screens cannot be loaded, the one of the Japanese screens is shown). `tests/e2e/record.py` starts the portal with sample data, operates it the way users do, and records it (for users: configuration advice, request and approval, architecture diagram, costs and compliance, smartphone; for platform administrators: approval, deployment, platform settings, recommendations, investigation from a notice). So that the operations can be followed, a mouse pointer and a ring that spreads where something is pressed (on smartphones, a finger circle where the screen is touched) are drawn on top of everything. The overlay does not take presses and does not change the layout of the screen. Only sample people and companies appear. The band that shows sample data is hidden only while recording. The width and height of each picture are written, so its place does not change before and after it loads. Below the picture, a caption and a stop / play button are shown |
| Reduced motion setting | For people with `prefers-reduced-motion: reduce`, a PNG of the last frame (the result of the operation; the `<name>.png` next to it) is shown instead of the GIF. It moves only when "Play" is pressed |
| Re-recording | When screens change, record again (`uv run --group e2e python tests/e2e/record.py <name>`; without a name, every scene is recorded in both languages). Each GIF is up to 1.5 MB. `tests/unit/test_intro.py` checks that the recordings the page uses are all there in both languages and match the sizes written in the page, and that the linked documents exist in both languages |

### 9.8 Platform administrator course

The screen where platform administrators learn, chapter by chapter, how the platform works, its configuration, why it was decided that way, and its code (`/learn`).
The chapters are documents in the repository (LRN in `docs/learn/`), and the screens (React) read and show them through the same API as the documents screen (`/api/docs`).
It is entered from the platform administrators' menu and from the top of the administration screen.

| Item | How it is decided |
|:--|:--|
| Chapters | `docs/learn/LRN-xxx-<name>.md`. Japanese is the original, and the English version (`*.en.md`) sits next to it (ADR-0048). The front matter has a one-line summary shown in the list of chapters (`summary`) and the reading time (`minutes`). Like the other documents, `alzkit docs check` checks the front matter, the links, and whether the translation is out of date |
| Screens | `/learn` shows the list of chapters (in ID order: number, title, one-line summary, reading time, done mark), the progress (the number of chapters done), and where to continue (a link to the first chapter not yet done). `/learn/<ID>` shows the text of the chapter, the list of chapters in the sidebar (folded before the text on smartphones), and at the end the done mark and the previous and next chapters. A chapter opened from the documents screen moves to the course screen |
| Language | The version in the language of the screen is shown. When there is no English version, or the translation is out of date, the same notice as on the documents screen is shown |
| Questions to check understanding | `quiz` code blocks in a chapter (lines `? question`, `- choice`, `+ correct choice`, `> explanation`). On the screen they become a question (the legend of a fieldset), choices (radio buttons), and a check button. When checked, whether the answer is correct (a symbol and text) and the explanation are shown and also announced to screen readers (aria-live). Another choice can be made and checked as many times as wanted. `alzkit docs check` checks the format. When the format is wrong, the screen shows the block as plain code |
| Screen recordings | `portal/public/media/<name>.gif` (for the English screens, `<name>.en.gif`) is embedded in a chapter as an image (`../../portal/public/media/<name>.gif`). The screens serve the files under `portal/public/` from the root of the site (`/media/`). The description (the alternative text) is shown under the picture, and pressing the picture shows it larger. The picture sits in a box with the aspect ratio of the recordings, so the height does not change before and after it loads. For people with a reduced motion setting, the last frame (`<name>.png` next to it) is shown, and it moves only when "Play the motion" is pressed. The chapters show recordings of the users' request and approval, architecture diagram, costs and compliance, and teams, and of the platform administrators' approval, deployment, platform settings, recommendations, investigation, ledger, notices, IP addresses, and documents and course. They are recorded the same way as in 9.7 (`tests/e2e/record.py learn` records again every recording the chapters show). Each GIF is up to 1.5 MB. `tests/unit/test_learn.py` checks this, together with the recordings and PNGs being there in both languages |
| Documents screen | Questions to check understanding and screen recordings are shown the same way in other documents too (the Markdown display is shared) |
| Progress | Chapters done and questions answered correctly are kept in the browser's localStorage, per chapter ID (`alzportal.learn.<ID>`). Because it is per ID, it stays the same when the language is switched. It is not sent to the server and not shared with other devices |
| Sign-in | Needed (not put in the exclusions of the built-in authentication). Not limited to platform administrators, because the content is the same as the documents in the public repository |
| When to update | When the platform, the operations procedures, or the screens change, update the chapter too and translate the English version again (`uv run alzkit docs translated`). When the screens change, record the recordings again |

## 10. Requests

Every request becomes a change to a configuration file. Only questions are not made into PRs.
There are 3 kinds of files that change: landing zone definitions (`config/landing-zones/<name>.yaml`), team definitions (`config/teams/<name>.yaml`;
[DES-008](DES-008-teams.en.md) 10.5), and the platform settings (`config/settings.yaml`; 10.6).

```mermaid
sequenceDiagram
  actor U as User
  participant P as Portal
  participant G as GitHub
  actor A as Platform administrator
  participant Z as Azure

  U->>P: Request (the form is generated from JSON Schema)
  P->>P: The same validation as CI
  P->>G: Branch, commit, PR
  G->>G: Checks and plan
  A->>P: Approve (or reject)
  P->>G: Merge the PR (on reject, close it)
  G->>Z: Apply and live specs (the vending pipeline for landing zones and teams, the platform pipeline for the platform settings)
  P-->>U: Show the progress
```

- Forms are built from the same schemas (`schemas/`) that CI uses for validation. Before submission, the server side runs the same validation as CI.
  It is as strict as CI (`--strict`; placeholder email addresses and the like are errors). Errors that are already in the current content were not caused by this request, so they are not reported (such as placeholder addresses in the demo environment; the real `main` passes the strict CI check).
- Approval is done in the portal by platform administrators. Approval = merging the PR. Who approved is kept in the portal's records.
- If approvers are set on the GitHub environment, one more approval on GitHub is needed before apply.

The code is `src/alzportal/request_kinds.py` (the kinds of request), `src/alzportal/forms.py` (forms, and reading and writing definitions), `src/alzportal/requests.py` (records, PRs, approval),
`src/alzportal/request_checks.py` (checks before sending) and `src/alzportal/request_progress.py` (progress).

### 10.1 Kinds

The kind of a request is decided by which items of a configuration file it changes.

| Kind | Items changed | Who can submit |
|:--|:--|:--|
| Subscription vending | A new definition (name, display name, person responsible, destination, budget, access, network, sets of services) | Signed-in people |
| VNet vending and expansion | `networks` | Owners and Contributors of that landing zone |
| AI services | `networks`, and `ai` in `services` | Same as above |
| Data services | `data` in `services` | Same as above |
| Databricks service | `databricks` in `services` | Same as above |
| Access grant | `access` (teams and apps are chosen from those that have a definition) | Same as above |
| Budget change | `budget` | Same as above |
| Display name and owner change | `display_name`, `owner` | Same as above |
| Policy exemption | `exemptions` | Same as above |
| Defender for Cloud plan change | `defender_plans` | Same as above |
| Subscription decommissioning | `decommissioned` | Same as above |
| Reservation purchase | `purchases` (add only) | Same as above |
| Private DNS zone creation | `private_dns_zones` (add only; cannot be submitted for sandbox) | Same as above |
| Firewall rules | `firewall_rules` (only for corp landing zones that have a VNet) | Same as above |
| Team creation | A new team definition (name, display name, description, team administrators, app registrations) | Signed-in people |
| Team change | `display_name`, `description`, `admins` of the team definition | Team administrators of that team and platform administrators |
| App registration | `applications` of the team definition (add, change; cannot be removed) | Same as above |
| Use AI | `ai` of the team definition | Same as above |
| Use data | `data` of the team definition | Same as above |
| Use Databricks | `databricks` of the team definition | Same as above |
| Account creation | (Not made into a PR. After approval, the portal creates it in Entra ID) | Same as above |
| Address reservation and release | `reservations` in the platform settings | Signed-in people |
| Platform settings | `regions`, `custom_dns_suffixes`, `budgets`, `contacts`, `notifications`, `agents`, `purchases`, `ai_models`, `tags` in the platform settings | Platform administrators |
| Platform configuration | `profile`, `toggles` in the platform settings | Platform administrators |
| Platform-wide exemptions | `benchmark_exemptions` in the platform settings | Platform administrators |
| Common firewall rules | `firewall_rules`, `dns_forwarding_rules` in the platform settings | Platform administrators |
| Question | (Not made into a PR) | Signed-in people |

- The 6 team kinds (from "Team creation" to "Use Databricks") change the team definition ([DES-008](DES-008-teams.en.md) 10.5). Creating an account does not
  change a definition.
  After approval, the portal creates it when the requester receives it (`POST /api/requests/{number}/account`; [DES-008](DES-008-teams.en.md) 10.6). The 5 kinds from "Address reservation and release"
  to "Common firewall rules" change the platform settings. The others change items of the landing zone definition.
- Platform administrators can submit for every landing zone.
- Who can submit is decided the same way as Home (chapter 4), by reading Azure roles. The portal keeps no permission records of its own.
- One landing zone (team) can have only one request in progress. If two proceed at the same time, the one merged later stops on the overlapping PR.
  A landing zone and a team with the same name are counted as different targets.
  The platform settings are also one file, so only one request can be in progress (counting the 5 kinds that change the platform settings together).
  What is counted is requests waiting to be approved or rejected.
- The following are not among the kinds of requests.

| Not a kind of request | Reason |
|:--|:--|
| DNS records, registering resource providers | Users are Owners of their own subscriptions, so they can do these themselves ([ADR-0033](../adr/ADR-0033-users-own-their-subscription.en.md)). Records in Private DNS zones created by request are also registered by Owners and Contributors themselves. They will be added if something needed on the platform side comes up |
| Cancelling a landing zone (`removed`) | It deletes VNets and other resources, so platform administrators do it with a PR ([OPS-004](../operations/OPS-004-vending.en.md)) |

### 10.2 Forms

- The screen receives the schema and builds the fields (`portal/src/components/SchemaForm.tsx`). No screen is made for each kind.
  When an item is added to the definition, it also appears in the form. Field names and descriptions are `title` and `description` in the schema.
- The initial values are the current definition on `main` in GitHub. The definitions in the release may be old, so they are not used.
- The choices of selection fields are the values written in the schema, as they are (their meaning is written in the field description).
- Items that you add with a name of your own (regions, common tags) are added with a name field and an "Add" button, and removed with "Remove".
  Fixed values (`deployed_by` of the common tags) are shown as fields that cannot be changed.
- When granting permissions, teams and apps are chosen by display name from those that have a definition. People and other identities are written as an
  Entra ID object ID.
- At submission, the server side checks in the following order. What to fix is returned all together, field by field.
  1. Whether it matches the schema. Whether a reason is written.
  2. Whether anything changes compared with the current definition.
  3. What cannot pass as a request however it is fixed. If found, only that is told (the next checks are not done).
     - Requests to a cancelled landing zone (`removed`) and to a decommissioned landing zone (`decommissioned`). For a decommissioned landing zone, only
       the request that takes the decommissioning back is accepted. What a cancelled landing zone made has been removed, and a decommissioned landing zone cannot make new resources.
     - Requests that remove a vended VNet. The resources in it are removed with it, so the user tidies up what is in it and asks a platform administrator to return it.
       Requests that make a VNet smaller, and requests that change whether it is for AI workloads (below).
     - Requests that change the size of a vended subnet. Subnets are left to the user after they are made, and changing the definition does not change Azure.
     - Requests that remove an app registration of a team ([DES-008](DES-008-teams.en.md)).
     - Requests that remove a set of AI services, data services or Databricks, that switch one between shared and dedicated, and that take away a team's place
       in data or Databricks, because the data inside would be deleted too.
  4. The same validation as CI (`alzkit validate`). Rules that cross files, such as overlaps with other landing zones, are also found here.
  5. Whether it matches the current state of Azure.
     - Whether a newly vended VNet, and what is added when growing one, fit in the current free space (9.3). If not, it tells the size that can be vended now.
     - Whether a subnet to remove is empty in Azure. If there are IP configurations (NICs and so on), private endpoints, or associations with services,
       it tells their counts and refuses (Azure cannot remove a subnet in use, and the apply fails).
     - Whether the subnets to add fit in the free space of the VNet in Azure. Subnets that users made also use the free space.
       When the same request grows the VNet, the free space grows, so this is not checked (the validation in 4 checks it on the definition).
     - Whether the VNet in Azure already has a subnet with the same name as one to add. If a user made one, the apply tries to overwrite it.
     - Whether it contends with requests in progress for other landing zones. In progress means waiting for approval, or approved and not yet applied
       (nothing has been made in Azure yet). A new landing zone that uses the same subscription, and a VNet that does not fit together with them, are refused.
     - Whether newly written principals of permissions are in Entra ID. For those written by object ID, whether the type (user, group,
       service principal) matches. Whether the same principal already has the same role on the subscription, assigned outside the landing zone definition
       (Azure cannot make two assignments of the same principal and role at the same scope, and the apply fails). Teams and apps are checked by their group and
       service principal. Teams and apps not yet in Entra ID (made by a request) are not checked.
     - Policy exemptions that are newly written or changed. Whether the expiry has passed (the pipeline silently skips expired ones).
       Whether the MCSB policies (`mcsb`) are in MCSB (v1, v2) (ones that are not fail a precondition in the plan).
       While the platform is deployed, also whether the assignment is in the platform (if not, the plan fails), whether the target policies (reference IDs) are in
       the initiative of that assignment (an assignment of a single policy takes no targets), and whether the resource group and resource are in the
       subscription (if not, the apply fails). While the platform is destroyed, there are no assignments and no exemptions are made, so
       these 3 are skipped (the plan after the deploy checks them).
     When something cannot be read (a temporary problem in Entra ID or Azure), only that check is skipped. The request is not stopped.
     For requests that change the platform settings, the checks in 10.6 are done instead. For purchasing reservations, the estimate in 10.7 is checked instead.
- The description of the VNet size field comes with the size that can be vended now in that region (the largest free block).
  The address range itself is not chosen by the user. IPAM decides it at apply time.
- For a vended VNet, "For AI workloads" is shown as a field that cannot be pressed, and its description says the current kind (for AI workloads, or a regular VNet).
  This is because it cannot be changed after vending (7.2 of DES-006). A request that tries to change it through the API is stopped at submission, and is told what to do with the check box and
  where a VNet for AI workloads can be had (the region that has one, if there is one; if not, a region without a VNet, or a new landing zone).
- Vended subnets are shown with name and size fields that cannot be pressed ("Remove" can be pressed). The description says that they cannot be changed and
  that they can be removed only when they are empty. When a larger subnet is needed, the user adds a subnet.
- When the free space cannot be read (a temporary problem in Azure and so on), it is not added to the description, and the free-space check in 5 is skipped. The request is not stopped.
  A size that does not fit is refused by IPAM at apply time, and the request becomes "Failed". When the VNet cannot be read, the check of subnets to add is skipped too.
  Subnets to remove cannot be confirmed empty, so the request is refused (the user waits a little and submits again).
- The portal rewrites the configuration file. Comments written by hand are not kept. The top of the file says that it was written by a portal request.
- In add-only requests (purchasing reservations, creating a Private DNS zone), existing items are not put in the form. The form values are added after the existing items.
  The existing items are shown above the form, for viewing only. The positions of what to fix are returned as positions within the form (the list of only the added items).

### 10.3 Progress

| State | How it is decided | Who acts next |
|:--|:--|:--|
| Checking | The PR checks have not finished | (Wait) |
| Check failed | At least one PR check failed | Platform administrators (reject, or rerun the checks) |
| Waiting for approval | All PR checks passed | Platform administrators |
| Applying | Approved and the PR merged. The vending pipeline has not finished | (Wait) |
| Done | The vending pipeline succeeded | - |
| Apply failed | The vending pipeline failed | Platform administrators (go on in the order shown on the screen; it also arrives as a GitHub issue) |
| Rejected | A platform administrator rejected it with a reason. This also happens when the PR was closed on the GitHub side | The requester (fix it and submit again) |
| Withdrawn | The requester withdrew it before approval | - |
| Not sent | After it was recorded, a PR could not be created on GitHub | The requester (submit again) |
| Ready to receive | The account creation was approved. The requester has not received it yet | The requester (receive it) |

- While a screen is open, the portal asks GitHub. The same request is asked at most once every 10 seconds, however many people are looking.
- Only those "Waiting for approval" can be approved. The merge specifies the PR content (commit) at the time of approval, so
  a PR that was rewritten after it was looked at is not merged.
- For a landing zone that creates a new subscription, the applying and done screens say that applying can take long (it waits until the
  permissions take effect; [DES-006](DES-006-vending.en.md)) and that the budget is added later.
- For a landing zone that uses an existing subscription, approval checks that the preparation is done
  (steps 1 and 2 of "Vend (use an existing subscription)" in [OPS-004](../operations/OPS-004-vending.en.md)):
  whether the subscription is under the top management group (Azure Resource Graph), and whether the vending identity is
  an owner of the subscription (role assignments; those at a resource group scope do not count). If not, it tells what is not done and
  does not merge. When these cannot be read, it does not merge either (wait a little and approve again).
  - This is checked at approval, not at submission, because the owner of that subscription (usually a platform administrator) prepares it after the request
    and before the approval.
  - The plan of the vending pipeline does not read inside the subscription, so it passes even when the preparation is not done,
    and the apply after the merge fails for lack of permissions.
- When a check fails, the request screen shows why on the row of that check, so that platform administrators and requesters can tell
  what to fix without opening the GitHub log.
  - The reasons are the annotations that the pipeline wrote to the job result (`::error::`). When the terraform plan fails,
    `alzkit ci annotate-terraform` writes the summary and the explanation of each error. `alzkit validate` and the plan checks (tests/plan)
    also write one for each problem. They are written only when running in GitHub Actions.
  - The portal reads the annotations of a failed check once per check and keeps them for a day (the annotations of a finished check do not change;
    a rerun is another check). At most 10 are shown for one check. Each text is cut at 1,500 characters.
  - The text is shown as the pipeline wrote it (not translated; the pipeline writes in the platform language, Japanese).
  - "Process completed with exit code N", which GitHub always adds to a failed step, is not a reason, so it is not shown.
    For a check that writes no reasons, and when the annotations cannot be read, only the link to the check log is shown.
- When the apply fails, the failed jobs and the reasons the pipeline wrote are shown under "What failed" on the request screen
  (the same mechanism as the reasons of failed checks; the requester sees them too). The pipeline retries temporary failures automatically (7.2).
  For when the retry does not start, and when it still does not pass, platform administrators are shown what to do next, in order.
  1. Press "Retry what failed". The portal asks GitHub to rerun the failed jobs of that run
     (`POST /actions/runs/<run>/rerun-failed-jobs`). The apply job starts again from the plan and runs with the latest definitions on `main`
     (`CHECKOUT_REF` in `.github/workflows/terraform.yaml`), so it does not roll back requests approved later
  2. If it fails at the same place again, read the reason, and if the content of the request is the cause, submit a corrected request
  3. If it cannot be fixed, report it as an issue on the template repository
  - Only requests applied by the vending pipeline can be retried. Requests that change the platform settings are applied by the platform pipeline
    with the commit that started it, so rerunning an old run could roll back later changes. Deploy again from the "Administration" screen (7.2).
  - When a later run of the platform pipeline (a merge into `main`, the daily run, a deployment started by a platform administrator) succeeds, the request becomes Done.
    Each of them applies the content of `main` as a whole, including landing zones and teams. While one is running, the request is shown as Applying.
  - When GitHub does not accept the retry (already running, or the run is older than 30 days), the portal says so.
- When a request stays in Checking or Applying, the portal does not keep people waiting. It shows why and what to do next.
  - The applying run is waiting for an approval of the GitHub environment (the state of the run is `waiting`): the portal tells platform administrators that approving on GitHub lets it continue
  - The first Databricks service in the company is waiting for an administrator to set it up (up to 1 hour): the portal shows the setup steps and the screens to open
  - The checks have not started after 15 minutes (the PR has no checks; the same when the PR was never created): the portal says to withdraw the request and submit it again
  - There is no applying run 15 minutes after the approval (GitHub sometimes does not create the run): the portal tells platform administrators to deploy from "Administration".
    When a later run of the platform pipeline succeeds, the request becomes Done (for the same reason as above)
- Approval, rejection, and withdrawal are first written to the portal's records, and then GitHub is operated. When the record cannot be written, nothing is done.
- The portal deletes the branch of a request after it is settled (merged, rejected, withdrawn).
- Creating an account is not made into a PR, so it goes Waiting for approval → Waiting for receipt → Done. If it cannot be created when received (the same sign-in
  name was used elsewhere), it becomes Apply failed.
- Requests that change the platform settings are applied by the platform pipeline (`landing-zone.yaml`). Read "the vending pipeline" in the table above
  as that.

### 10.4 Questions

Questions are only kept in the records and are not made into PRs. Platform administrators answer them in the portal. They can be submitted even while the platform is not deployed,
and even if the initial setup is not done. The text does not appear in the repository (FR-PRT-08).

### 10.5 Protection if the portal is hijacked

The portal can be used from the internet. Even if it is hijacked, it must not be able to change anything other than the landing zone and team definitions and the settings changed in operations (`config/settings.yaml`)
(NFR-SEC-05).

| Protection | Where it is |
|:--|:--|
| The App cannot change workflow files | The App's permissions (chapter 7). GitHub refuses |
| A change the App was involved in fails the checks if it changes anything other than `config/landing-zones/`, `config/teams/`, and `config/settings.yaml` | The first step of `.github/workflows/ci.yaml`. It is written directly in the workflow, before any repository code runs. It looks only at the locations of the changed files (it does not decide by reading their content) |
| A landing zone definition can express only a fixed range | Schemas and validation. Platform subscriptions cannot be used for vending. Only 3 fixed roles can be assigned |
| A team definition can express only a fixed range | Schemas and validation. App registrations cannot have secrets, and get no API permissions. Changes that delete groups and app registrations are stopped by the plan checks ([DES-008](DES-008-teams.en.md) chapter 7) |
| The platform settings can change only items changed in operations | The input for the whole platform is split into 2 files (10.6). The tenant, platform subscriptions, and trusted repository are in `config/platform.yaml`, and cannot be changed by a change the App was involved in. If the primary region and its short name differ from the seeding record, validation fails |
| A change that does not pass the checks does not get into `main` | The protection of `main` (PRs and passing the check `Static checks` are required). A repository administrator sets it once, and the portal checks whether it exists and reports it (7.1) |
| Code placed on a branch cannot use the identities that make changes | The trust conditions of the identities. Entra ID accepts only apply jobs that run the content of `main` ([ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md)) |

The checks treat a change as one "the App was involved in" when any of these is true: the App created the PR, the App pushed last, or the App started the checks (including reruns).
Dependabot is excluded, because it updates dependencies.

What we accept:

- A hijacked portal can pose as a platform administrator's approval and change landing zone definitions. What it can do is the range in the 3rd row of the table above.
  This includes purchasing reservations. The amount that can newly be bought in one change is up to the purchase limit (`purchases` in the platform settings). The limit is checked by the plan of the PR and
  the plan checks right before buying (the portal's checks are for the people using it, not a protection).
- In the same way, it can change the settings changed in operations. What it can do is: change notification recipients (notifications stop arriving), change budget amounts,
  add secondary regions (if deployed, the hubs and other resources of that region are created) or remove them (only while the platform is not deployed), add or remove address reservations,
  add or remove common tags, change the platform configuration (profile and toggles), add platform-wide exemptions (recommendations stop appearing),
  change the firewall common rules and the DNS forwarding rules, change the AI models, the agent limits and the suffixes for custom Private DNS zones,
  and raise the purchase limit.
  In the platform configuration, it can place costly parts (which cost money) or remove Defender plans and guardrails.
  The repository that the identities trust cannot be changed.
- A hijacked portal can also start the retry of a failed vending apply. What gets applied is only the definitions on `main`.
- Deploying and destroying the platform are features the portal is meant to have, so a hijacked portal can start them too. The subscriptions
  themselves are not removed. Of the users' resources, only those placed in the network resource groups of the vended subscriptions are removed with them.
  When "Also delete what normally stays" is chosen, the log export destination, the team groups and the app registrations are removed too
  ([OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md)).
- The protection of `main` cannot be set from the code of this repository. If it is not set, `main` can be changed without passing the checks above.
- The read-only identity (`plan`) can also be used from code placed on a branch. What it can read is the Azure configuration and the Terraform state.
- A hijacked portal can create accounts in the tenant without approval (`User.Create` is a tenant-wide permission). The accounts it creates
  have no roles, and can be added only to team groups that the portal's identity owns. Existing accounts cannot be changed or deleted.

### 10.6 Requests that change the platform settings

The input for the whole platform is split into 2 files (FR-PRT-27).

| File | Content | How to change it |
|:--|:--|:--|
| `config/platform.yaml` | What is decided at seeding. Top-level management group, tenant, platform subscriptions and the always-on part's subscription, repository, whether new subscriptions can be created | Change it with a PR and seed again ([OPS-001](../operations/OPS-001-initial-setup.en.md)). It cannot be changed from the portal |
| `config/settings.yaml` | What is changed in operations. Regions and address spaces, address reservations, budgets, notification recipients, scheduled notifications, AI models, agent limits, the suffixes for custom Private DNS zones, the reservation purchase limit, common tags, the platform configuration (the profile, and toggles changed from it), platform-wide exemptions, firewall common rules and DNS forwarding rules | Portal requests (the 5 kinds below). It can also be changed with a PR |

They are split so that what the portal can change is decided per file (10.5). If it were decided per item, CI would have to
read the content of a change to decide, and the protection would get complicated.

| Kind | Who can submit | Items changed |
|:--|:--|:--|
| Address reservation and release | Signed-in people | `reservations` (ranges used outside Azure; name, range, use) |
| Platform settings | Platform administrators | `regions`, `custom_dns_suffixes`, `budgets`, `contacts`, `notifications`, `agents`, `purchases`, `ai_models`, `tags` |
| Platform configuration | Platform administrators | `profile` (`free` / `production`) and `toggles` (toggles changed from the profile; [ADR-0035](../adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md)) |
| Platform-wide exemptions | Platform administrators | `benchmark_exemptions` (policies of Microsoft Cloud Security Benchmark excluded in all subscriptions of the platform; [DES-003](DES-003-governance.en.md) section 3.9) |
| Common firewall rules | Platform administrators | `firewall_rules` (traffic allowed from every spoke) and `dns_forwarding_rules` (the forwarding rules of DNS Private Resolver). 10.9 |

- Forms, checks, approval, and progress are the same as other requests. The form is built from `schemas/settings.schema.json`.
  It is applied by the platform pipeline. Reservations become static allocations in IPAM ([DES-005](DES-005-network.en.md) chapter 2).
- They can be submitted even while the platform is not deployed (decide first, then deploy). In that case it goes only as far as the merge, and nothing is created in Azure
  (the platform pipeline only runs plan). It is applied at the next deployment.
  What is needed is that the GitHub App initial setup is done, and that no platform deploy or destroy is running.
- At submission, in addition to the schema and the same validation as CI, the following are checked.
  - Whether new reservations, and reservations whose range changed, are within the currently free ranges of the pool they go into (the same reads as 9.3).
    Skipped when IPAM cannot be read or the pool does not exist yet. Overlapping reservations are refused by IPAM at apply time.
  - While the platform is deployed, whether the short names and address spaces of deployed regions have been changed, or regions removed.
    Short names and address spaces are part of resource names and pool ranges, so changing them would mean recreating the hubs and other resources.
    Removing a region needs the platform to be destroyed, because one apply cannot keep the order in which the network manager configuration is deleted
    (the plan checks refuse it too; DES-005 section 5). Regions can be added while the platform is deployed.
  - While the platform is deployed, whether the assignments newly written in the important policies of scheduled notifications (`notifications.policies`) are in the platform.
    An assignment that does not exist would never show in the notices.
  - Whether the policies of platform-wide exemptions that are newly written or changed are in MCSB (v1, v2).
  - While the platform is deployed, whether the SKU of the deployed Azure Bastion is lowered (Basic < Standard < Premium).
    Azure can raise it but cannot lower it, and the apply fails. To lower it, disable Bastion and apply, then
    enable it and choose the SKU.
- The primary region and its short name cannot be changed after seeding. They are part of the location and names of the always-on part (the portal, the place for state).
  Seeding records them in `config/seed.yaml`, and validation (`alzkit validate`) does not pass settings that differ from the record.
  CI runs the same validation, so a PR made by hand does not pass either.
- `config/settings.yaml` in the repository is kept in the form the portal writes (a test checks this).
  The difference in a request PR shows no lines unrelated to the request.

The platform configuration form:

- Every item is filled in with the values of the current profile, overlaid with the changed items.
  When the profile is chosen again, the values of that profile are filled in again.
- Only items that differ from the profile values are written. What changes is shown by which value it becomes, not by the difference in how it is written.
- Items that cost money show what costs money (`x-cost` in the schema).
- The same validation as CI is applied (for example, log replication and VM Insights cannot be chosen together; the gateways and the DNS Private Resolver can only be chosen together with the firewall).

What cannot be changed from the portal yet:

| What | Reason | How to change it now |
|:--|:--|:--|
| What is decided at seeding (the table above) | Changing it changes the trust of the identities and the place for state. The pipeline alone cannot apply it | A PR, and seeding again |
| The values of the profiles themselves (`config/profiles/`) | They define sets of values. Changing them affects every environment that uses the same profile | A PR |

### 10.7 Requests to purchase reservations

A request that adds new reservations to buy to `purchases` in the landing zone definition (FR-VND-10). How to write them and the kinds handled are in [DES-006](DES-006-vending.en.md) chapter 9,
and the reasoning is in [ADR-0037](../adr/ADR-0037-reservation-purchases.en.md). Reservations cannot be cancelled, so the amount is made visible before submission and before approval.

- An add-only request (10.2). What has been bought can be neither changed nor removed.
- The SKU field shows the selectable SKUs as suggestions (`GET /api/purchases/skus`). When the kind and region are chosen, they are read from the reservation catalog
  (`Microsoft.Capacity/catalogs`). They are kept for 1 hour per kind and region.
- "Get an estimate" shows an estimate before submission (`POST /api/purchases/estimate`).
- At submission, what is newly bought is estimated from retail prices (`alzkit.purchases.estimate`; the retail price of the catalog's meter,
  in the billing currency, × the quantity). The following are returned as things to fix.
  - Reservations whose amount cannot be calculated (SKUs not in the catalog, terms or payment options that cannot be chosen for that SKU). The position is the SKU field of that reservation.
  - The total going over the limit for one request (`purchases` in the platform settings).
- The estimate is kept in the request record, and shown on the request screen and in the PR body. The amount is decided by the definition and public retail prices, so it may be shown in the PR.
- When Azure cannot be read (a temporary problem, the catalog cannot be read), the estimate is skipped. The request is not stopped. The plan checks of the PR check it in the same way.
- The catalog is read for the vended subscription. Reader on that subscription is enough to read it (the portal's identity is Reader on the top-level
  management group). Azure's quote (`calculatePrice`) needs the Reservation Purchaser role directly on the subscription, so
  the portal does not use it. The plan right before buying gets a quote with the purchasing identity and compares it with the limit again.
- The approval confirmation says that the purchase cannot be cancelled.

The code is `src/alzportal/prices.py` (estimates and SKUs) and `portal/src/pages/RequestPurchase.tsx` (around the form).

### 10.8 Requests to create a Private DNS zone

A request that adds a custom Private DNS zone to `private_dns_zones` in the landing zone definition (FR-NET-17). How zones are created and the permissions are in
[DES-005](DES-005-network.en.md) 6.2, and the reasoning is in [ADR-0039](../adr/ADR-0039-private-dns-zones-in-landing-zones.en.md).

- An add-only request (10.2). A created zone cannot be removed by a request (its records would be removed too, so ask a platform administrator). It cannot be submitted for sandbox.
- The naming rules (under `custom_dns_suffixes` in the platform settings, not starting with `privatelink`, not overlapping with shared zones) are
  checked by the same validation as CI (4 in 10.2). The field description comes with the suffixes that can be used.
- The definitions in the release may be old, so overlaps with other landing zones (the same name, and names where one is under the other) are
  also checked against the definitions on `main` in GitHub. They must also not overlap with zones that other requests in progress are trying to add.
- The last protection is the PR validation (`alzkit validate`) and Azure (two zones with the same name cannot be created in the same resource group).
- The existing zones are shown above the form. Records after the zone is created are registered by users with the Azure portal or the Azure CLI.

### 10.9 Requests to open the firewall

A request that changes `firewall_rules` in the landing zone definition (FR-NET-18). How to write rules is in [DES-006](DES-006-vending.en.md) 7.1.

- This is not an add-only request. The existing rules are in the form, and they can be changed or removed (removing only stops traffic, so it can be undone).
- Above the form, traffic already allowed by the common rules is shown (so that the same traffic does not need to be requested). The content can be checked in the ledger.
- The combinations of kinds and items, how addresses and ports are written, overlapping names, being corp with a VNet, and the number that can be placed in the policy are
  checked by the same validation as CI (4 in 10.2).
- It can be submitted in free too (it stays in the definition and takes effect when Azure Firewall is placed). The form and the ledger show that it is not in effect.
- Common rules are changed by platform administrators with the "Common firewall rules" request (it changes the platform settings; 10.6).
  The forwarding rules of DNS Private Resolver (`dns_forwarding_rules`) are also changed with the same request.

## 11. Pipeline and tests

A third pipeline (`portal.yaml`) handles only the portal. It does not start the platform or vending pipelines.

| Stage | Content | Trigger |
|:--|:--|:--|
| Static checks | Formatting, lint, type checks, and build of the screen code | PR, push to `main` |
| Browser tests (the same form as locally) | Start the portal with sample data and operate it in a browser | Same as above |
| Building the release | Build the release with the screens that passed the tests. Pass it to the deploy job of the same run | Same as above |
| Plan and checks | The `portal` stack | PR |
| Publishing the introduction page | Put the introduction page and the setup screens on GitHub Pages (only in the template repository) | Push to `main` |
| Identities and permissions | Apply of the `bootstrap` stack (the CI identities, permissions, place for state) | Same as above |
| Evaluating the agents | Evaluate them with `agents.yaml` before the release. If they fail, nothing is released | Same as above (when the instructions, tools, models or evaluation questions were changed) |
| Apply | Put the release in storage, then apply the `portal` stack. A new revision is created | Same as above |
| Live specs | Check the Container App and the sign-in settings by reading them directly from Azure (`tests/spec/test_portal.py`) | After apply |
| Browser tests (live environment) | Actually sign in to the deployed portal and check it | Same as above |
| Reporting the result | Open an issue on failure, and close it on success | After any of the above has finished |

- Plan, checks, apply, and live specs use the same common workflow (`terraform.yaml`) as the platform stacks.
  The release is put in storage after the plan checks pass, right before apply.
- The `bootstrap` stack is also applied by the platform pipeline. Only one apply of the same stack runs at a time, so
  the one that runs first creates things, and the later one passes with no differences.
- In a PR that adds a stack, the stack's identity and place for state do not exist yet. Plan is made from an empty state, and
  apply runs after the merge, once the `bootstrap` stack has created the identity.
- Python formatting, lint, and unit tests of the API (`tests/unit/portal/`) are run by `ci.yaml` together with the other Python.
- The documents (`docs/`) and the configuration (`config/`, `schemas/`) are released inside the release. When they change, this pipeline also runs and
  releases the new content.
- Browser tests fail if even one error appears in the browser console.
  When a screen violates the security settings (CSP) that the portal returns, this is also found here.

There are 2 kinds of browser tests.

| | Sample data | Live environment |
|:--|:--|:--|
| Azure and GitHub | Recorded responses are returned | The real ones |
| Sign-in | Switches between roles such as user and platform administrator | The read-only CI identity (`plan`) |
| What is checked | All screen operations (requests, approval, display, what is shown depending on permissions) | That sign-in, permission checks, and reads from Azure also work for real |
| When | Every PR | Every deployment |

Starting with sample data also works locally with the same command. Neither Azure nor GitHub is needed.
The sample always runs with the `free` configuration, regardless of the profile chosen in the platform settings (`alzportal.demo_config.PROFILE`).
Switching to `production` does not change the assumptions of the browser tests and unit tests. For the unit tests,
CI also runs them with the settings switched to the profiles that are not chosen ([ADR-0007](../adr/ADR-0007-testing.en.md)).

The sample does not use the files of the repository that portal requests rewrite (the platform settings, the
landing zone definitions and the team definitions) either; it replaces them with those of the sample
(`alzportal.demo_config.sample_repo`). Changing a budget or the frequency of notifications in operations does not
change the screens of the sample or the tests that check them. What is decided in the design (policies, the
hierarchy, the contents of the profiles and so on) and what is decided at seeding are read from the repository.

## 12. Initial setup done by people

Until the portal is in use, the only things people do outside the portal are the following 2 (FR-PRT-26). Besides these, only when the company creates its first
data services and its first Databricks service, each needs one setup on its own administration screens ([OPS-004](../operations/OPS-004-vending.en.md)).
The steps are written in [OPS-001](../operations/OPS-001-initial-setup.en.md).

| Work | Why a person is needed |
|:--|:--|
| Run seeding once, on the setup screens (or with the command `alzkit seed apply`) | The first identity and place for state are needed before the pipeline can run. App registrations cannot be created with Azure Resource Manager |
| Create and install the GitHub App (on the setup screens, or in "Initial setup" in the portal), and protect `main` | GitHub requires a person to confirm creation and installation. Only a repository administrator can protect `main` (if the portal could, it would not be a protection) |

Seeding creates the following for the portal.

| What it creates | Notes |
|:--|:--|
| Resource group, storage account, container for releases | The storage account is protected by a policy that denies deletion (because it holds the request records) |
| Container Apps environment | The portal's host name is decided per environment |
| Table for records (`records`) | Chapter 6 |
| The portal's managed identity | Its Azure permissions are assigned by the `bootstrap` stack (chapter 4) |
| Foundry resource and project of the agents | 9.5. The models are placed by the `portal` stack |
| Key Vault | Holds the GitHub App key. Permissions are decided only by Azure roles. After deletion it can be restored for 7 days, and during that time it cannot be fully deleted |
| Role `<root_id>-portal-signing` | Can only import the key, read its public part and tags, and sign. It can be assigned only on the portal's resource group. The assignment to the portal's identity is done by the `bootstrap` stack |
| Role `<root_id>-portal-mail` | Can only send scheduled notification emails (read and write on the sending endpoint). Where it can be assigned and who assigns it are the same as above |
| Resource provider registrations | Registers, in the always-on part's subscription, what the portal's resources use (`Microsoft.App`, `Microsoft.Communication`, and others) |
| App registration and enterprise application | Registers the host name above as the sign-in URL. No secret is created |
| Assignment of the app role `admin` to the person who ran it | The first platform administrator |
| Tenant-wide consent to the permissions needed for sign-in (`openid`, `profile`, `email`) | Users are not asked for consent at their first sign-in. Sign-in works even in tenants that forbid user consent |

Seeding writes the app registration ID, the client ID of the read-only identity (`plan`), the portal's host name, and the region where the always-on part is
placed (the primary region) and its short name to `config/seed.yaml`.
They are not secrets. They are committed.

Key Vault and the roles are created by seeding, not by Terraform, so that the CI identities are not given the right to create
Key Vaults or role definitions. If a CI identity could recreate the place where the key is kept, there would be one more way to reach the key.
