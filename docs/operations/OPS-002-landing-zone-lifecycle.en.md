---
id: OPS-002
title: Deploying and destroying the platform
status: approved
updated: 2026-12-29
source_hash: "4b768df0e373"
---

# Deploying and destroying the platform

How to deploy and destroy the platform (management groups, log platform, network, policies) as a whole. The always-on part (state, CI identities,
the top-level management groups) is out of scope and remains after destroy. The design is in chapter 4 of [DES-003](../design/DES-003-governance.en.md).

## Prerequisites

| What you need | How to check |
|:--|:--|
| Seeding and the `bootstrap` stack are done | "Verify" in [OPS-001](OPS-001-initial-setup.en.md) |
| In the last run of the workflow "Landing zone" on `main`, `bootstrap` succeeded | Actions in GitHub |
| You are a platform administrator of the portal. The initial setup of the portal (GitHub App) is done | "Administration" in the portal shows "The initial setup is done" ([OPS-001](OPS-001-initial-setup.en.md)) |

To start from GitHub without the portal, instead of the portal you need permission to run the repository's workflows manually.

## Deploy

1. Open "Administration" in the portal.
2. Press "Deploy the platform", check the explanation that appears, and press "Start deploying".
   With `production`, a notice says that the log archive will be locked. **A lock cannot be undone, and the archive stays for 365 days even if you
   destroy the whole platform.** If you are only trying it out, first disable "Log export to immutable storage" in "Change platform configuration".
3. The stacks are applied from the top in order: the always-on part (`bootstrap`), the canary hierarchy (management groups → policies), then production
   (management groups → log platform → network → policies → teams and app registrations → vending → reservation purchases). For each stack, plan, plan checks,
   apply, and live specs run. If any of them fails, the later stacks do not run. If you have set required reviewers on the GitHub environment, it stops for approval before apply.
4. Progress is shown on the same screen. The deployment continues even if you close the screen. Open it again to see where it is.
   It is finished when everything is "Succeeded" and the status is "Deployed". From nothing, it takes about an hour and a half with `free`.
   `production` takes one to two hours longer, because the firewalls and gateways are created.

#### When it stops

The screen shows why it has stopped and what to do next.

| Screen | What is happening | What to do |
|:--|:--|:--|
| It stays "Queued" and shows "… is running first" | The platform pipeline runs one at a time. A merge to `main` or the daily run is running first | Wait. It starts by itself when the earlier run finishes |
| It shows "Waiting for approval on GitHub" | The repository environments have required reviewers, and the run has stopped before applying | Open "See on GitHub" and approve under "Review deployments" |
| "Failed" | A stack failed. The stacks after it did not run | Go through the steps below |
| "Cancelled" | It was stopped on GitHub, or it gave way to a run that started later | Run it again if you need to |
| It shows "“Apply changes” failed" (or "Daily run") | A run started by a merge into `main`, or the daily run, failed. Part of the settings on `main` may not be applied to Azure | Read the reason shown and choose "Deploy the platform" (it applies everything on `main` again). If it fails at the same place again, continue from step 2 below |

When it fails, what has been created stays as it is. If the failure was temporary, the pipeline retries by itself after a few minutes (up to twice).
If that does not start, or it still does not pass, go through these steps in order.

1. Deploy again. If the failure was temporary on the Azure or GitHub side, it continues from where it stopped and finishes.
2. If it fails at the same place again, read the reason shown on the row of the failed stack (open "Log" if none is shown).
   If a setting is the cause (address range, budgets, contacts and so on), fix it under "Platform settings", then deploy again.
3. If settings cannot fix it, or the reason is unclear, report it in an issue on the template repository and paste the reason text.
   When a fix lands in `main` of your repository (a request that changes settings works the same way), deploy again.

Resources that were already created keep costing money while the run is stopped. If you will not use them for a while, destroy the platform.

Neither a merge into `main` nor the daily run applies the platform stacks to a platform whose deploy or destroy stopped
part-way (they only plan). After the automatic retries are over, the rest is not created and what was destroyed is not created again. You decide
whether to build the rest or remove the rest, by running a deploy or a destroy again. Whether the platform is deployed is checked
with the `policy` stack (before the teams and the vendings in a deploy, after the vendings in a destroy). When a deploy fails after `policy`,
or a destroy fails before `policy` is removed, the platform counts as deployed, and merges and the daily run apply what is on `main`.

While it is running, the next deploy or destroy cannot be started. Who started it and when are shown in the history of "Administration".

To start from GitHub (when the portal cannot be used): Actions → "Landing zone" → Run workflow, select `main` as the branch and
`deploy` as `action`. On the command line, it is as follows. What runs is the same as when it is started from the portal.

```bash
gh workflow run landing-zone.yaml --ref main -f action=deploy
```

## Apply changes

Changes to settings and code are made with a PR merged into `main`.

- In a PR, the plan and checks of all stacks run. The diff is shown in the job summary.
  While the platform is destroyed, the plan of the vending stack still passes. It skips the parts that read what is in
  the platform (the assignments that exemptions target, and the hub), so that plan is only for reading. The apply is
  done by a run after the platform is deployed.
- A change only to landing zone definitions (`config/landing-zones/`) and team definitions (`config/teams/`) does not run this workflow.
  The vending workflow "Vending" applies just that one ([OPS-004](OPS-004-vending.en.md)).
- On merge, apply runs **only when the platform is deployed**. Newly added stacks are also deployed at this time.
  While the platform is not deployed, nothing changes.
- Apply proceeds in the same order as deploy. If the apply to the canary hierarchy or its live specs fail, production does not change.
  An Issue (`landing-zone-failure`) is opened, so submit a PR that fixes the cause.
- If you merge several times while a run is in progress, only the newest run waits (older waiting runs are cancelled).
  Every run applies the whole content of `main` at that time, so what a cancelled run would have applied is applied by
  the next one.
- When the Azure Firewall SKU (`firewall_sku`) changes, the traffic allowed by the rules of each landing zone stops for up to about 35 minutes within the same run (because the policy is created again; [ADR-0049](../adr/ADR-0049-firewall-sku-change.en.md)). Merge at a time of little use.

## Destroy

1. Do not merge pull requests until the destroy is finished (vending PRs or any other).
   Only one run of this workflow runs at a time, and only one can wait (a GitHub rule).
   If you start a destroy while a run is in progress and merge another pull request while it waits, the newer run
   takes the waiting place and the waiting destroy is cancelled. If it was cancelled, press the button again.
2. Open "Administration" in the portal and press "Destroy the platform".
3. Check the explanation that appears and the list of user resources in the network resource groups of the vended subscriptions (see after the table below),
   enter the top-level management group ID (`root_id` in `config/platform.yaml`), and
   press "Start destroying". When you stop using the platform, also choose "Also delete what normally stays" (see "Also delete what normally stays" below). It cannot be started while a vending apply (a run of "Vending") is running. Press it again after that finishes.
4. The stacks are destroyed from the bottom in order (vending → policies → network → log platform → management groups,
   then the policies → management groups of the canary hierarchy). At the end, it checks that nothing remains and
   that the always-on part is intact.
5. Progress is shown on the same screen. It is finished when everything is "Succeeded" and the status is "Not deployed".

To start from GitHub (when the portal cannot be used): first check that no run of "Vending" is in progress.
Actions → "Landing zone" → Run workflow, select `main` as the branch and `destroy` as `action`, and enter the top-level management group ID in `confirm`.
To also delete what normally stays, select `everything` too.

```bash
gh workflow run landing-zone.yaml --ref main -f action=destroy -f confirm=<root_id>
```

What destroy deletes, and what remains:

| Deleted | Remains |
|:--|:--|
| Management groups below the top level (production, canary) | The top-level management groups (`alz`, `alz-canary`) and the management group settings |
| Policy assignments, custom definitions, role assignments for the remediation identities | The state storage, the CI identities and their permissions |
| The placement of the platform subscriptions (they go back directly under `alz`) | The subscriptions themselves |
| The resource group of the log destination (workspace, data collection rules, notification recipients, alerts) | The logs of the workspace. For 14 days after deletion, creating it again with the same name brings them back |
| Budgets of the platform subscriptions, diagnostic settings of the management groups | Actual costs, resource provider registrations |
| Paid Defender for Cloud plans (they go back to the free tier), the notification recipient settings, and the scan settings and roles that Defender placed by itself | The free foundational features of Defender for Cloud |
| The settings that send the activity log and Entra ID logs, service health notifications (`rg-<root_id>-service-health-<region>`) | The log export destination (`rg-<root_id>-archive-<region>`) * |
| AMBA alerts (when `amba` is on). Their location (`rg-<root_id>-amba-<region>`) and the rules the policies created | |
| The network resource groups of the vended subscriptions (`rg-<landing zone>-network-<region>`) and what is placed in them | The vended subscriptions, and the resources that users created in other resource groups |
| What vending created (permissions, budgets, exemptions, the connection to the hub, firewall rules, flow logs, subscription tags) | Team groups (with their members) and app registrations * |
| The sets of AI services, data services and Databricks (with the data in them), and the agent project of each vending | The Entra ID identities of agents made in the AI services (they are not used. "Delete everything" deletes them) |
| Custom Private DNS zones (with the records that users wrote) | |

\* is deleted when "Also delete what normally stays" is chosen.

The network resource group of a vended subscription is created by the vending stack, and is deleted with what users placed in it.
The destroy confirmation lists the resources that users placed there (the VNet, NSG and route table that the vending stack created, and the AMBA rules, are not listed).
If something should be kept, ask the users to move it to another resource group before destroying.
If something uses a vended VNet (a NIC, a private endpoint and so on), in whichever resource group, the subnets cannot be deleted,
so destroying stops at vending. Ask the users to remove it, and destroy again.

The rules that the AMBA policies created are not deleted when the assignments are removed, and they are also created in users' resource groups.
Before deleting the `management` stack, the pipeline looks for them under the top-level management group and deletes them (`alzkit amba cleanup --destroy`,
[ADR-0044](../adr/ADR-0044-amba.en.md)).

Even after the plans go back to the free tier, what Defender for Cloud placed by itself (scan settings, data discovery settings, and roles for their identities)
and the tags of the vended subscriptions remain in Azure. Terraform did not create them, so the pipeline looks for them and deletes them
after destroying the stacks (`alzkit leftovers`). Only the tag of a landing zone that bought reservations is kept (the reservations stay, and they are found by the tag).

Nothing the platform placed in the platform subscriptions remains, except those marked *. The live spec after destroy (`tests/spec/test_destroyed.py`)
checks that nothing remains (and that those marked * do remain, or are gone).
For the settings that send the activity log, Azure can return old content for about 30 minutes, both after they are placed and after they are deleted.
During that time, the test waits (up to 35 minutes). Even if you deploy again right after destroying, it does not fail
([ADR-0029](../adr/ADR-0029-subscription-settings-by-terraform.en.md)).

### Also delete what normally stays

A normal destroy leaves the log export destination, and the team groups and app registrations. The export destination holds audit logs, so it continues to be used when the platform is rebuilt.
Deleting a group loses its members for good.

When you stop using the platform, choose "Also delete what normally stays" in the destroy screen. They are deleted in the same run, in the order teams → … → export destination.
The export destination is deleted after the retention policies of its containers are removed. **If the retention policies are locked (`immutable_export.locked` in `config/logging.yaml`),
nobody can delete it until the retention period has passed** ([ADR-0042](../adr/ADR-0042-log-archive.en.md)). In that case only the export destination is left, and the rest of the destroy continues.

The record of reservation purchases (the state of the `purchases` stack) is not deleted even then. A reservation is a transaction that cannot be undone, so the record is deleted together with the always-on part.

To delete the always-on part too (the portal, the state, the CI identities, the top-level management groups), continue with "Delete everything" in [OPS-001](OPS-001-initial-setup.en.md).

If the plan waits for 5 minutes and fails with `context deadline exceeded, last retryable error: GET … ResourceGroupNotFound`,
a resource group that the platform created has been deleted by hand. Create an empty resource group with the same name, and run it again
(the contents are recreated by the next apply; checked on 2026-12-22 with the resource group of the export destination).

```bash
az group create --subscription <subscription ID> --name <resource group name> --location <region>
```

If the confirmation input does not match, the portal refuses to start. When started from GitHub, if `confirm` does not match,
or if it is run from a branch other than `main`, it stops in the first job and deletes nothing.

## Entra ID logs

The Entra ID audit logs (records of changes to users, groups, apps, and roles) and sign-in logs are sent to the operations log
workspace and kept for 365 days. The kinds to send are set in `entra_id_logs` of `config/logging.yaml`.
This is a tenant-wide setting, but the `management` stack places it together with the other settings, and destroying removes it. There is nothing for a person to do.

Check whether the logs are arriving in "Administration" → "Entra ID logs" in the portal. It takes about 15 minutes until they start arriving.

- Audit logs, and sign-in logs of people and managed identities, arrive even in a tenant without Entra ID licenses
  (checked in the verification tenant on 2026-12-19). There are no app sign-ins unless there is an app that signs in
  with a secret or certificate. Microsoft Graph activity logs (P1 or higher) and risk detections (P2) are
  added to `entra_id_logs` when there are licenses.
- The volume in the verification tenant is about 6 MB per day (mostly managed identity sign-ins). It fits within the free ingestion allowance
  (5 GB every month).
- If another Entra ID diagnostic setting made by hand sends to the same workspace, the logs are ingested twice. If you do not need it,
  delete it in the Entra admin center under "Monitoring & health" → "Diagnostic settings".

## Verify

After deploy:

```bash
uv run pytest --live tests/spec/test_management_groups_canary.py tests/spec/test_policy_canary.py \
  tests/spec/test_management_groups.py tests/spec/test_management.py \
  tests/spec/test_connectivity.py tests/spec/test_policy.py \
  tests/spec/test_log_archive.py tests/spec/test_entra.py tests/spec/test_landing_zones.py
```

After destroy:

```bash
uv run pytest --live --after-destroy tests/spec/test_tenant.py tests/spec/test_destroyed.py tests/spec/test_bootstrap.py
```

## See only the diff

In Actions in GitHub → "Landing zone" → Run workflow, select `plan` for `action` to show the diff between
the settings and the live environment without changing anything. It can be run from any branch.
