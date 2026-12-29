---
id: OPS-003
title: Operations design
status: approved
updated: 2026-12-29
source_hash: "ffdd5b61717e"
---

# Operations design

The platform is used through users' self-service. The routine work of platform administrators is kept as small as possible (NFR-OPS-07).
This document decides what runs automatically and what is left to people.

## 1. Principles

- People do only what needs judgment: approving requests, responding to notifications, and checking updates.
- People's operations are completed in the portal (FR-PRT-26). The only thing left outside the portal is the initial setup, done once at the start.
- What can be done by a fixed procedure runs automatically: deployment, remediation, drift detection, update checks, and expiry warnings.
- Nothing is reported when things are healthy. Notifications are sent only on failure and when a person's judgment is needed (NFR-OPS-08).
- Azure is not changed by hand. Changes are made by changing the settings files, through pull requests. What is changed by hand is put back to the settings by the daily scheduled run.

## 2. Work left to people

| Work | Frequency | What to do |
|:--|:--|:--|
| Approving requests | When a request comes in | It appears on the portal home or in "Requests". Check the content (the difference between now and the request), the reason, and the results of the checks, then approve it, or reject it with a reason. Once approved, it proceeds automatically up to apply ([OPS-004](OPS-004-vending.en.md)) |
| Answering questions | When a question comes in | It appears in the same list. Answer in the portal |
| Responding to notifications | When a notification comes in | Follow the table in chapter 4 |
| Checking updates | Up to once a week | Merge update pull requests if their checks pass. For update issues, read the content and decide what to do |
| Initial setup | Once at the start | [OPS-001](OPS-001-initial-setup.en.md) |
| Taking in the template's changes | When the template has a new version | "Taking in the template's changes" below |
| Deploying and destroying the platform | When needed | Start it from "Administration" in the portal, and check the progress on the same page. The portal records who started it ([OPS-002](OPS-002-landing-zone-lifecycle.en.md)) |
| Checking scheduled notifications | When needed | See the run records in "Administration" → "Scheduled notifications" in the portal. If there is a failure or "Stopped partway", follow the table in chapter 4. When starting email, and when told that emails do not arrive, check with "Test email" |
| Changing the platform settings (regions, budgets, contacts, scheduled notifications, common tags) | When needed | Submit it as a request from "Administration" → "Platform settings" in the portal, and approve it. The platform pipeline applies it. The tenant, subscriptions, repository and billing scope are changed by a pull request and seeding again ([OPS-001](OPS-001-initial-setup.en.md)) |
| Changing the platform configuration (profile, whether each part exists and its SKU, features) | When needed | Submit it as a request from "Administration" → "Change platform configuration" in the portal, and approve it. For toggles that cost money, what costs money is shown. In a change that removes a part, the sides using it detach from it automatically before the connectivity stack (what is detached is shown in "What the policies detach" and "What the landing zones detach" of the plan job; [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)). The internet egress and name resolution of vended subscriptions stop until the vending stack finishes |
| Checking the recommendations for the whole platform | When needed | "Administration" → "See recommendations" in the portal. What is accepted for the whole platform is submitted as a request from "Exempt for the whole platform", and approved. The recommendations of each vending are fixed or requested by the person responsible for it |
| Checking before switching to `production` | When switching | In the Azure Firewall known issues (Learn), check that the region to be used has no restriction on new deployments (in Japan East, new deployments that specify zones are refused. This platform does not specify zones, so the firewall can be created; [DES-005](../design/DES-005-network.en.md) 8.9) |
| Connecting to on-premises (when gateways are placed on `production`) | When adding a connection | The platform creates everything up to the gateway. The connection (the connection to the ExpressRoute circuit, the VPN peer device and the pre-shared key) needs the peer's information and secrets, so the platform administrator creates it in the Azure portal. Name it `con-<root_id>-<peer>-<short name>`, and do not add the tag `deployed_by` (it shows as something outside IaC) |
| Changing the common firewall rules and the DNS forwarding rules | When needed | A request in "Common firewall rules" in the portal (`firewall_rules` and `dns_forwarding_rules` in `config/settings.yaml`). A pull request also works. Rules for each vending come in through users' requests to open ports. Check both in the "Firewall" ledger |
| Extending the retention period of the log export destination | When the period required by regulations changes (rare) | "Extending the retention period" below |
| Preparing to vend an existing subscription | At that time | Assign Owner of that subscription to the identity for vending ([OPS-004](OPS-004-vending.en.md)). Not needed for vending that creates a new subscription |

Apart from these, there is no work done on fixed dates.

### Taking in the template's changes

Your repository is a copy of the template, and changes to the template do not reach it by themselves
([ADR-0052](../adr/ADR-0052-template-updates-with-a-throwaway-app.en.md)).

1. In the portal, choose Admin, then "Take in the template's changes". A page of the public introduction site opens.
2. If there are changes to take in, choose "Start on GitHub", then on GitHub choose "Create GitHub App", select only your repository
   and choose "Install". Back on the page, a branch with the changes (`update/<version>`) is placed. This can take a few minutes.
3. Choose "Open a pull request on GitHub" on the page and create the pull request.
4. Look at the checks (Static checks) and the plan (what changes in Azure), and merge it. The pipelines on `main` apply it to the platform and the portal.

What the page shows.

| Shown | Meaning | What to do |
|:--|:--|:--|
| Files you had also changed were set to the template's version | Files outside `config/` that you had changed were set to the template's version | Put the changes you want to keep back on the branch of the pull request. The previous content is on `main` |
| Some settings also changed in the template | Files under `config/` also changed in the template. Your settings are kept as they are | Follow the listed links to see what changed in the template, and add the items you need to your settings. If an item is missing, the checks of the pull request say so |
| The version taken in before is unknown | The base could not be decided, for example because the repository was not made from the template. Every file outside `config/` was set to the latest version | Files the template deleted remain. Check the diff of the pull request |

The GitHub App used for the update is removed from the repository at the end and can do nothing. You may delete it from the link on the page.
You can also take the changes in with Git commands. In that case, write the number of the template commit you took in to
`.github/template-version` (the next update compares from there).

### Extending the retention period

The retention period of the log export destination ([ADR-0042](../adr/ADR-0042-log-archive.en.md)) is not changed after Terraform first sets it.
After it is locked, it can only be extended, and it can be extended at most 5 times per container. It cannot be undone, so a person decides and runs it.

1. Open a pull request that extends `immutable_export.retention_days` in `config/logging.yaml`, and merge it (the rule that deletes blobs past the period changes to the new period).
2. Extend the period for each container. In an environment that is not locked (an environment where the export is not enabled), rewrite it with
   `create --period <days> --allow-protected-append-writes true` instead of `extend`.

```bash
rg=rg-alz-archive-jpe
account=$(az storage account list -g "$rg" --query "[0].name" -o tsv)
for container in $(az storage container-rm list -g "$rg" --storage-account "$account" --query "[?starts_with(name, 'am-')].name" -o tsv); do
  etag=$(az storage container immutability-policy show -g "$rg" --account-name "$account" -c "$container" --query etag -o tsv)
  az storage container immutability-policy extend -g "$rg" --account-name "$account" -c "$container" --period <new number of days> --if-match "$etag"
done
```

3. Check that the live specs of the next run (`tests/spec/test_log_archive.py`) pass.

The key the portal uses to operate GitHub (the private key of the GitHub App) has no expiry. It cannot be taken out of the key vault,
so it is not rotated regularly either. It is replaced only when the App is recreated. If the App is deleted in GitHub, "Administration" in the portal
guides you through recreating it ("Create the GitHub App" in [OPS-001](OPS-001-initial-setup.en.md)).

## 3. What runs automatically

"Status" is as of when this document was updated.

| Trigger | What runs | How the result is reported | Status |
|:--|:--|:--|:--|
| Pull request | Static checks, unit tests, plan, plan checks | Results of the pull request checks | Running |
| Merge to `main` (other than landing zone and team definitions) | Apply to the always-on part. If the platform is deployed, apply to all stacks (in the order: always-on part, canary hierarchy, production, all vendings), and live specs | An issue on failure | Running |
| Merge to `main` (landing zone or team definitions) | If the platform is deployed, apply only to the teams and app registrations and the vendings whose definitions changed, and live specs | An issue on failure | Running |
| Merge to `main` (changes that concern the portal: the portal, documents, settings and so on) | Screen tests, building and deploying the portal release, screen tests of the deployed portal | An issue on failure | Running |
| After apply of `policy` | Remediation of policies with automatic remediation | Same as above | Running |
| Daily (03:37) | Drift detection (always-on part, platform, all vendings). Differences are put back to the settings by apply | An issue if there are differences | Running |
| Daily (same run) | Remediation of policies with automatic remediation | An issue on failure | Running (vended subscriptions are included) |
| Daily (same run) | Live specs | An issue on failure | Running |
| Weekly (Monday 09:00) | Dependency updates (GitHub Actions, Python packages, npm packages of the portal screens, Terraform providers) | Update pull requests (Dependabot) | Running |
| Weekly (Monday 09:17) | Update checks (Azure APIs, ALZ and AMBA libraries, Terraform, uv, TFLint) | An issue if there is a difference | Running |
| Weekly (same run) | Checks of the agents' models (new versions, successor models, models with less than 90 days until retirement, differences between unit prices and retail prices) | An issue if any | Running |
| Weekly (same run) | Checks of the English documents (documents without an English version, and documents whose Japanese version changed after translation) | An issue if any | Running |
| Weekly (Monday 10:41), and when a change to the agents is merged to main (before release) | Evaluation of the agents (the questions in `tests/agents` are asked to the real models, and checked by machine judgment and a grading model; a few tens of yen per run) | "Last evaluation" on the administration pages. An issue on failure (if it is the evaluation before release, the portal is not released) | Running |
| At any time | Retrying a failed pipeline (apply and destroy inside the job; for the others, only the failed jobs. Up to twice each. Reservation purchases are not retried) | If it passes, the failure issue is closed too | Running |
| During the month | Budget overrun and forecast overrun | Email (`contacts.platform_alerts`) | Running |
| At any time | Azure Service Health | Email (for the platform subscriptions, same as above; for vended subscriptions, the person responsible for each) | Running |
| At any time (when `amba` is enabled) | AMBA alerts (resource anomalies) | The same recipients as the Service Health notifications | Running |
| Daily (same run) | Expiry of policy exemptions: those within 30 days of expiry, and those past expiry | An issue. The people responsible for vendings are also told through the notices of the scheduled notifications (and email) | Running |
| Daily (same run) | Deleting exemptions past expiry | None (they are deleted during apply to the vendings) | Running |
| Weekly (Monday 08:17) or daily (08:17), as set | Scheduled notifications: collect high-risk items, rewrite the notices in the portal, and record the secure score (a scheduled job of the portal) | "Notices" on the portal home. If turned on in the settings, email to the people in charge of the subscriptions | Running |

Times are Japan time. While the platform is not deployed, the daily run changes nothing.

An issue is open only while there is something to report. There is one per kind; its body is rewritten when the situation changes, and it is closed automatically when resolved.
A run that was cancelled does not close an issue (it did not check everything).
Issue notifications are received through GitHub's notification settings (Watch on the repository).

| Label | Meaning |
|:--|:--|
| `landing-zone-failure` | In the platform pipeline, apply, remediation, the live specs or the check of exemption deadlines failed |
| `portal-failure` | In the portal pipeline, the deployment to `main` (including reading the settings) or the screen tests of the deployed portal failed. Closed by the next successful run |
| `updates-failure` | The weekly check for updates (versions, models, translations) itself failed midway. Closed by the next successful run |
| `vending-failure` | In the vending pipeline (users' requests), apply or the live specs failed. Closed by the next successful vending run. A vending that is not fixed is applied again by the daily run, or reported with `landing-zone-failure` |
| `landing-zone-drift` | The scheduled run found differences between the settings and the live environment, and put them back |
| `updates` | There is a new version |
| `agent-models` | An agent's model has a new version or a successor, is close to retirement, or has a unit price different from the retail price |
| `agent-evaluation` | An agent failed its evaluation (closed when it passes) |
| `translations` | There are documents without an English version, or documents whose Japanese version changed after translation. Fix the `.en.md` and run `uv run alzkit docs translated <file>` ([ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md)) |
| `exemptions` | There are policy exemptions within 30 days of expiry or past expiry. To continue, open a pull request that extends the expiry; to stop, open a pull request that deletes the entry ([OPS-004](OPS-004-vending.en.md)) |

### What the version checks cover

| Target | What checks it | How to update |
|:--|:--|:--|
| GitHub Actions, Python packages, npm packages of the portal screens, Terraform providers | Dependabot | Merge the update pull requests |
| Azure API versions (written in `.tf`) | `alzkit versions check`. Compares with the latest stable version known to the pinned azapi | Run `uv run alzkit versions update` and create a pull request |
| ALZ and AMBA libraries, Terraform, uv, TFLint | Same as above. Compares with the latest tag on GitHub | Same as above. When a library is upgraded, the plan checks that the assignment names in `config/policy.yaml` exist in the library |

- Preview API versions are not used. The only exceptions are types without a stable version, and types whose reason is written in `src/alzkit/versions.py`.
- The API versions used when Python reads Azure (seeding, live specs) are not covered by the checks.
  For the same types as in `.tf`, they are matched to the same version by hand.
- The Python version (`.python-version`) and the Node.js version (`portal/.node-version`) are not covered by the
  checks.
- No plan is created on Dependabot pull requests (so that they cannot use the identity that reads Azure).
  To see the differences before merging a provider update, start the platform workflow manually on that branch (`plan`).
- GitHub stops scheduled runs when there is no activity in the repository for 60 days. If they stop, enable them again on the Actions page.

## 4. Responding to notifications

| Notification | Meaning | What to do |
|:--|:--|:--|
| Failure issue | Apply, remediation or the live specs failed | The pipeline retries by itself up to twice, and the issue is closed when that succeeds. If it stays open, read the run record linked in the issue. If it is a mistake in the settings, fix it with a pull request. Remediation failures are mostly caused by the roles of the remediation identity, or the state of the target resource (failures in vended subscriptions do not fail the run; the run record shows a warning). The issue is closed when the next run succeeds |
| Failure issue (the live specs fail with "no setting that sends the activity log", "the plan is not enabled", "the notification contact differs from the settings" and so on) | Among the per-subscription settings, those placed by overwriting (the setting that sends the activity log, the Defender for Cloud plans and notification contacts) were deleted or changed from outside. The "Sensitive data discovery" extension of a plan stays disabled, without an error, when the identity that places it cannot assign roles (fixed by making the CI identities Owner. [ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)). This does not show as a difference in the plan, so it is not put back automatically | If someone changed it, tell them to change settings by request. Open a pull request that increases the placement number (`placement`) in `modules/subscription-settings/main.tf` by one, and merge it. All subscriptions are placed again on the next run |
| Drift issue | The scheduled run found a mismatch between the settings and the live environment, and put it back to the settings | Check what had changed in the plan in the run record. If someone changed it by hand, tell them to change the settings (by pull request). If the same difference appears every day, it is a change on the Azure side, so align the settings with it. The issue is closed when there are no more differences |
| Update pull request | There is a new version | If the checks pass, merge it. If not, read the results of the pull request checks |
| Update issue | There is a new version (of something Dependabot does not watch) | Run `uv run alzkit versions update` and create a pull request. If the checks pass, merge it |
| Failure issue (`updates-failure`) | The check for updates itself failed midway (mostly a network failure). Whether there is a new version has not been checked | Read the reason of the failed job in the run record linked in the issue. If it is a temporary failure, run "Updates" in Actions again. If it continues, report it in an issue of the template repository |
| Model issue | An agent's model has a new version or a successor, is close to retirement, or has a different unit price | For the unit price, open a pull request that sets `price` in `config/agents.yaml` to the retail price. To change the version or the model, open a pull request that rewrites `version` or `name` (also `agents` of the agents that use it, and `judge` of the evaluation). When merged, the portal pipeline evaluates it before release, and releases only what passes. Even if it is not changed when the retirement date is near, Azure moves it to a new version on that date, so it does not stop |
| Evaluation issue | An agent failed its evaluation. If it is the evaluation before release, the portal keeps running as before | In the table in the issue, see the failed questions and the reasons (missing tools, words that must not be included, the grading reasons). Read the answers themselves in the pipeline record. Decide whether to fix the instructions (`src/alzportal/agents/instructions/`), the tools or the model (`config/agents.yaml`), and open a pull request. If the criteria of a question are too strict, fix `tests/agents/cases.yaml`. When merged, it is evaluated again, and if it passes, it is released and the issue is closed. If it did not run to the end because Azure was busy, run "Agents" in Actions by hand |
| Failure issue (the live specs fail with "the period differs from the settings file") | The retention period of the log export destination differs from `config/logging.yaml` | If you extended the setting, do step 2 of "Extending the retention period" in chapter 2. If you did not, someone changed the period. After locking it cannot be shortened, so align the settings file with the actual period |
| Budget notification | The cost exceeded the budget, or is forecast to exceed it | Check what increased on the cost page of the portal. For the management subscription, check which tables increased their ingestion in the `Usage` table of the workspace (chapter 4 of [DES-004](../design/DES-004-management.en.md)). Billing does not stop |
| Service Health notification | An outage or planned maintenance on the Azure side | Check the impact on the platform. The people responsible for vended subscriptions receive the same notification directly |
| AMBA alert | A resource of the platform (firewall, gateway, workspace and so on) or a resource of a vended subscription exceeded the recommended threshold | For the platform subscriptions, investigate that resource (the administrator investigation agent in the portal can also be used). Alerts for vended subscriptions go directly to the person responsible for each. Unneeded alerts are not created if the tag `MonitorDisable` (value `true`) is added to the resource |
| A scheduled notification run record shows "Failed" or "Stopped partway" | The scheduled job of the portal did not finish | In the Azure portal, check the run records and logs of the job (`caj-<root_id>-notify`). If it is temporary, rerun it with "Run now". The notices are rewritten by the next successful run |
| "Could not send to" in scheduled notifications | Emails could not be sent (sending limit, wrong address) | For a wrong address, submit a request that fixes `owner` of the landing zone definition, or `contacts.security`. For the limit, they are sent next time. If there are too many recipients to send to every time, set it not to send by email, or consider a custom domain ([ADR-0017](../adr/ADR-0017-dashboards-and-notifications.en.md)) |

## 5. What is not set

The following two are repository settings, and cannot be set from the code of this repository. The protection of `main` is included in the initial setup procedure,
and "Administration" in the portal checks whether it is set and reports it. Whether to set environment approvers is decided by the platform administrator.

| Setting | When it is not set | How to set it |
|:--|:--|:--|
| Branch protection of `main` (requiring pull requests and checks) | Direct pushes to `main` are possible. If the portal is taken over, `main` can be changed without passing the check that limits the portal's changes to the landing zone and team definitions and `config/settings.yaml` (10.5 of [DES-007](../design/DES-007-portal.en.md)) | [OPS-001](OPS-001-initial-setup.en.md) |
| Approvers of the GitHub environment | Apply and destroy proceed without approval | Same as above |
