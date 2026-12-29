---
id: LRN-006
title: Pipelines and identities
status: approved
updated: 2026-12-29
summary: How a change reaches Azure. Workflows, plan and apply, CI identities, and seeding
minutes: 40
source_hash: "76cc28881f15"
---

# Pipelines and identities

On this platform, neither people nor the portal change Azure directly. Every change is applied by a GitHub Actions pipeline, with a CI identity.
This chapter explains which workflow runs what, how far each identity can make changes, and why those identities can be used only from `main`.
It is the foundation both for reading a failed run and for adding a new stack.

## What you will learn in this chapter

- You can explain how the workflows are split (by who makes the change), and what starts each of them
- You can explain the flow of plan, apply, and live specs for one stack, and the order of deploy and destroy
- You can explain the CI identities, and the OIDC conditions that trust only the apply job on `main`
- You can explain what seeding and the GitHub App create, and why a person does them
- You know where the code is that turns a portal request into a PR and gets it applied

Prerequisites: [LRN-001 Overview and philosophy](LRN-001-overview.en.md)

## 1. The list of workflows

The workflows are in `.github/workflows/`.

| Workflow | Name | Started by | What it does |
|:--|:--|:--|:--|
| [ci.yaml](../../.github/workflows/ci.yaml) | CI | Every PR, a push to `main`, by hand | Static checks and unit tests (job name `Static checks`) |
| [landing-zone.yaml](../../.github/workflows/landing-zone.yaml) | Landing zone | PRs and pushes of platform files, daily, by hand (plan, deploy, destroy) | Handles the always-on part, the canary hierarchy, the production platform, and all landing zones in order |
| [vending.yaml](../../.github/workflows/vending.yaml) | Vending | PRs and pushes of `config/landing-zones/` and `config/teams/` | Handles only the landing zones and teams whose definitions changed |
| [portal.yaml](../../.github/workflows/portal.yaml) | Portal | PRs and pushes of portal files, by hand | Checks and builds the screens, deploys and checks the portal |
| [terraform.yaml](../../.github/workflows/terraform.yaml) | Terraform | Called from the other workflows | Plan, apply, and live specs of one stack |
| [updates.yaml](../../.github/workflows/updates.yaml) | Updates | Mondays 09:17 (Japan time), by hand | Checks how old the versions, models, and translations are, and reports in Issues |
| [agents.yaml](../../.github/workflows/agents.yaml) | Agents | From the portal's pipeline, Mondays 10:41 (Japan time), by hand | Evaluates the agents with the real models |
| [retry.yaml](../../.github/workflows/retry.yaml) | Retry | When the platform, vending or portal pipeline fails on `main` | Runs only the failed jobs again, up to twice (a failed Terraform apply is retried inside the apply job, so it is not run again here) |
| [setup.yaml](../../.github/workflows/setup.yaml) | Setup | The setup screens of the introduction page, by hand | Seeding and the deployment of the portal (initial setup). When it is started with the top management group ID filled in, it deletes the portal and the always-on part completely |
| [samples.yaml](../../.github/workflows/samples.yaml) | Samples | By hand | Deploys, checks, and deletes the sample app with the permissions of a team's app (not a platform pipeline) |

### Split by who makes the change

The platform pipeline (`landing-zone.yaml`) and the vending pipeline (`vending.yaml`) are separate workflows.
[ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md) decided to split them in two by who makes the change.

| | Platform pipeline | Vending pipeline |
|:--|:--|:--|
| Whose change | Platform administrators | Users' requests |
| How often | Rarely | Often |
| What it runs | Always-on part → canary hierarchy → production platform → all landing zones → reservation purchases | Only the landing zones whose definitions changed (also the team stack if teams changed, and purchases if there are any) |
| Identities used for apply | One identity per stack | vending, directory, purchasing |

Previously, the vending jobs were chained to the end of the platform workflow. One request ran the plan and live specs of every platform stack,
and when a platform test failed, unrelated requests stopped too. The reasons for splitting them are these.

- The boundary of the split is the same as the boundary of state and identities. A request's run reads and writes only the state of that landing zone.
  The identity it uses is also the vending identity, so there is no path for a request to change other stacks.
- The time a request takes depends neither on the number of platform stacks nor on the number of other landing zones.
- Platform changes form a single line that starts with the always-on part and passes through the canary hierarchy. Identities and permissions added there can be used by later stacks in the same run.

Which one runs is decided by the files that changed. The `paths` of `landing-zone.yaml` exclude the landing zone and team definitions, and the portal files.

```yaml
      - config/**
      - "!config/landing-zones/**" # Users' requests are handled by vending.yaml
      - "!config/teams/**" # Team requests are also handled by vending.yaml
```

(lines 43 to 45 of [.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml))

Changes to `config/settings.yaml` (requests from the portal's "Platform settings" or "Platform configuration") are handled by the platform pipeline,
because they are settings that affect the whole platform.

## 2. The platform pipeline

### What to do this time

The first job, `Settings`, decides what this run does (plan, apply, or destroy).
The decision is made by `landing_zone_mode` in [src/alzkit/ci.py](../../src/alzkit/ci.py).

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

(lines 324 to 334 of [src/alzkit/ci.py](../../src/alzkit/ci.py))

| Started by | Platform stacks | Always-on part (`bootstrap`) |
|:--|:--|:--|
| PR | plan | plan |
| A push to `main`, daily | apply if the platform is deployed, otherwise plan | apply |
| Manual deploy | apply | apply |
| Manual destroy | destroy | Does not run |
| Manual plan | plan | plan |

- "Deployed" means that the state of the stack deployed just before the landing zones (`policy`) has resources.
  A platform whose deploy or destroy stopped partway is not seen as deployed. After a destroy, an empty state remains.
- Apply and destroy can run only from `main`. Destroy runs only when `confirm` holds the top management group ID (`root_id` in `config/platform.yaml`).
- The always-on part is applied on merges and in the daily run even when the platform is not deployed (`control_plane_mode`).
  This prepares in advance the identities and state locations that later stacks use. It is never destroyed.

With this mechanism, everyday changes (PRs and merges) never build the platform anew or delete it.
Only a manual deploy builds it, and only a manual destroy deletes it. When a new stack is added to a deployed platform, the merge deploys that stack too.

### The order of deployment

The order of the jobs is the same as [config/stacks.yaml](../../config/stacks.yaml). The unit test
`test_landing_zone_workflow_follows_the_stack_list` ([tests/unit/test_ci.py](../../tests/unit/test_ci.py)) checks that they match.

```mermaid
flowchart LR
  s["Settings<br>Decides what to do"] --> b["bootstrap<br>Always-on part"]
  b --> c["Canary hierarchy<br>Management groups → policies"]
  c --> p["Production<br>Management groups → log export destination → management → connectivity → policies"]
  p --> e["entra<br>Teams"]
  e --> l["landing-zones<br>In parallel, one per landing zone"]
  l --> u["purchases<br>One per landing zone with purchases"]
  u --> r["Report<br>Failures and drift as Issues"]
```

- When an earlier stack fails, the later stacks do not run. A change that fails in the canary hierarchy does not reach production
  ([ADR-0027](../adr/ADR-0027-canary-first.en.md)).
- `landing-zones` and `purchases` run once per landing zone (`matrix`, `fail-fast: false`).
  One failure does not stop the other landing zones. The state is also per landing zone ([ADR-0026](../adr/ADR-0026-one-run-per-landing-zone.en.md)).
- `alzkit ci landing-zones` gives the landing zones to handle: those that have a definition, plus those whose definition is gone but whose state remains.
  For the latter, the apply deletes what was created.
- The `policy` stack is called with `remediate: true`. After the apply, remediation tasks fix the non-compliance of policies that remediate automatically.

### The order of destruction

A manual destroy deletes only the platform stacks, in the reverse order of deployment.

```mermaid
flowchart LR
  a["All landing zones"] --> b["policy<br>Policies"] --> c["connectivity<br>Connectivity"] --> d["management<br>Management"]
  d --> e["management-groups<br>Hierarchy"] --> f["policy-canary<br>Canary policies"] --> g["management-groups-canary<br>Canary hierarchy"]
  g --> h["Check that nothing is left"]
```

- What is not destroyed: `bootstrap` and `portal` (the always-on part), and `purchases` (`destroy: never`). `entra` and `log-archive` (`destroy: on_request`) are
  destroyed after `landing-zones` and after `management`, only when "Also delete what normally stays" is chosen.
- What remains in Azure although Terraform did not create it (such as the settings Defender for Cloud placed by itself) is looked for and deleted
  by each apply job after it destroys the stack (`alzkit leftovers`). The same happens when only one landing zone is withdrawn.
  `test_landing_zone_workflow_follows_the_stack_list` also checks that the order of the destroy jobs is the reverse of the stacks to destroy.
- Policies are deleted first because they protect the platform's resources from deletion ([ADR-0024](../adr/ADR-0024-policy-after-platform-resources.en.md)).
- If there are no landing zones, the first job is skipped. The later jobs use `!cancelled() && !failure()` as their condition,
  so that they run even when the earlier one was skipped (without a condition, a job whose earlier job was skipped is skipped too).
- The last job, `Verify nothing is left`, uses [tests/spec/test_destroyed.py](../../tests/spec/test_destroyed.py) and others to check
  that nothing of the platform is left, and that the always-on part is intact.

### The daily run

Every day at 03:37 (Japan time), it does the same thing as a merge to `main`.

- It puts back anything changed by hand to match the settings (**drift detection**). Stacks that had drift are reported in a `landing-zone-drift` Issue.
- It runs policy remediation and the live specs. Failures are reported in a `landing-zone-failure` Issue.
- It checks the expiry of policy exemptions (`alzkit policy exemptions`). Those within 30 days of expiry, and those past it, are reported in an `exemptions` Issue.

[.github/actions/report](../../.github/actions/report/action.yaml) and [.github/actions/issue](../../.github/actions/issue/action.yaml) open and close the Issues.
When things are back to normal, the open Issue is closed.

## 3. Handling one stack

Every pipeline leaves the processing of one stack to [terraform.yaml](../../.github/workflows/terraform.yaml).
The inputs include the name of the stack (`stack`), the name of the landing zone (`instance`), the identity used for apply (`identity`), and `mode`.

```mermaid
flowchart LR
  plan["Plan<br>Read-only identity"] --> detach["Detach<br>Management and connectivity stacks only"]
  plan --> apply["Apply<br>The stack's identity"]
  detach --> apply
  apply --> spec["Live spec<br>Read-only identity"]
```

### Plan

It runs with the read-only identity (`plan`; the GitHub environment is also `plan`).

1. `alzkit ci state-exists` checks whether the state exists. If not, it makes the plan from an empty local state.
   This identity cannot write the state, so this keeps `terraform init` from writing an empty state.
2. `terraform plan -lock=false -detailed-exitcode` makes the differences. This identity cannot take the lock, so it does not take it.
3. If there are differences and the stack is deployed, the step `Differences found` runs.
   The portal's architecture diagram reads whether this step ran to show "Drifted". Do not rename it.
4. `uv run pytest tests/plan` checks the plan (the **plan checks**). They stop resources of types other than those declared, deletion or replacement of protected resources,
   role assignments that are not allowed, and so on.

### Apply

It runs when `mode` is not plan and there are differences (even without differences, it runs when the daily run needs remediation, when AMBA or VM monitoring cleanup is needed,
when a destroy left something behind, and when the plan cannot read the differences from the live environment, as for a landing zone with data services or the Databricks service).
The GitHub environment is the name of `identity` (for example, `governance`).

1. It makes the plan again with the stack's identity (`-lock-timeout=30m`).
2. It passes the same plan checks once more.
3. It runs `terraform apply` on that plan.
4. If it fails, it repeats 1 to 3 automatically ([reapply.py](../../src/alzkit/reapply.py)). A failure known to be solved by waiting
   (for example, Azure still answers "not found" for something just created) is retried every minute for up to 1 hour. Other failures are retried twice, after 2 minutes and after 5 minutes.
   What was already created is put in the state first. Otherwise the next apply is refused with "already exists".
   Only reservation purchases (`purchases`) are never retried automatically, so that nothing is bought twice.

The plan file is not saved as an artifact, because in a public repository anyone can download artifacts.
So the apply job makes the plan on the spot, passes the same checks, and then applies it.
A plan that has not passed the checks is never applied (chapter 11 of the [architecture design](../design/DES-001-architecture.en.md)).

### Live spec

In a run whose `mode` is apply, when the apply succeeds, or when there were no differences and the apply was skipped, the live specs run with the read-only identity.
They are `tests/spec/test_tenant.py` and the `tests/spec/test_<stack>.py` that matches the stack.
For the vending stack, `--instance` checks only that landing zone.

### Detach

This step exists only for the management and connectivity stacks. When a part that costs money (for example, Azure Firewall) is removed with a toggle,
the side that uses it (policies and landing zones) lets go of it first, before the apply.
This was decided in [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md). If the side that uses it does not let go first, Azure refuses the deletion.
The connectivity stack's identity has no permission to change policy assignments, or the inside of vended subscriptions.
So each is let go of by the identity that created it. The jobs run with the policy identity (`detach-policy`) and the vending identity (`detach-landing-zones`).
If there is nothing to let go of, neither job runs.

### Only the stacks that requests change run on the latest content of the branch

`terraform.yaml` normally checks out the commit that started the workflow. Only the stacks whose definitions requests change (teams, vending, purchases of reservations), except in PRs, check out the latest content of the branch (`CHECKOUT_REF`).
This keeps a request merged after the run started from being rolled back by the old definition from when the run started.

## 4. CI identities

### The list of identities

The CI identities are user-assigned managed identities. Their names are `id-<root_id>-cicd-<name>`, and the name is the same as the GitHub environment.
[ADR-0003](../adr/ADR-0003-stacks-and-identities.en.md) decided to separate the identity for plan (read-only) from those for apply, and to split the apply identities by stack boundary.
This keeps a compromised identity from reaching outside its boundary.

| Identity | Where it is used | Created by | Summary of permissions |
|:--|:--|:--|:--|
| `plan` | Every plan, live specs | Seeding | Reader on the top management group, and reading the state |
| `bootstrap` | `bootstrap`, `management-groups-canary`, `management-groups` | Seeding | Creating identities and state locations, role assignments, creating the hierarchy and placing subscriptions |
| `directory` | `entra` | Seeding | Team groups and app registrations (Microsoft Graph). It can change only what it created |
| `governance` | `policy-canary`, `policy` | The `bootstrap` stack | Policy definitions and assignments, and assigning only certain roles |
| `management` | `log-archive`, `management` | Seeding | Owner of the management and security subscriptions |
| `connectivity` | `connectivity` | The `bootstrap` stack | Owner of the connectivity subscription |
| `vending` | `landing-zones` | Seeding | Creating and placing subscriptions, the initial configuration of vended subscriptions |
| `purchasing` | `purchases` | The `bootstrap` stack | Reservation purchaser. Only for the subscriptions of landing zones with purchases |
| `portal` | `portal` | The `bootstrap` stack | Managing Container Apps in the portal resource group, and writing releases |

Which stack uses which identity is written in `identity` in [config/stacks.yaml](../../config/stacks.yaml).
[stacks/bootstrap/main.tf](../../stacks/bootstrap/main.tf) creates the identities from this list, except the five that seeding creates (`plan`, `bootstrap`, `directory`, `management`, `vending`).

The governance identity can assign only the roles in [config/policy-roles.yaml](../../config/policy-roles.yaml), and only to service principals.
An identity that can create role assignments is a path to widen permissions, so it is narrowed with conditions.

management and connectivity are Owner without conditions, but only of the platform subscriptions they are responsible for.
"Sensitive data discovery" of Defender for Cloud assigns roles to a scanning identity with the permissions of the identity that enabled it,
so with Contributor it stays disabled without an error ([ADR-0016](../adr/ADR-0016-defender-for-cloud.en.md)).

The identity the running portal uses to read Azure (`id-<root_id>-portal`) is separate from the CI identities.
It cannot be used from GitHub Actions. It is a reader on the top management group and cannot change anything in the platform or the landing zones.

### The trust conditions (OIDC)

The CI identities have no passwords or secrets. GitHub Actions passes the OIDC token that GitHub issues for each run to Entra ID,
and exchanges it for a token of the identity. The **federated credential** on the identity's side decides which tokens it accepts.

The identities for changes (all except `plan`) accept only tokens that match all of the following conditions.

```hcl
      claimsMatchingExpression = {
        languageVersion = 1
        value = join(" and ", [
          "claims['sub'] eq '${module.config.oidc_subject_prefix}${each.key}'",
          module.config.oidc_main_only,
        ])
      }
```

(lines 81 to 87 of [stacks/bootstrap/main.tf](../../stacks/bootstrap/main.tf))

```hcl
output "oidc_main_only" {
  description = "変更用の ID が受け付ける OIDC トークンの条件のうち、subject のほか。main の内容で動く apply のジョブだけに絞る。"
  value = join(" and ", [
    "claims['repository_id'] eq '${local.github.repository_id}'",
    "claims['job_workflow_ref'] eq '${local.github.owner}/${local.github.repository}/.github/workflows/terraform.yaml@refs/heads/main'",
  ])
}
```

(lines 131 to 137 of [modules/config/outputs.tf](../../modules/config/outputs.tf))

| Token claim | What it narrows |
|:--|:--|
| `sub` | The repository (including the IDs of the owner and the repository), and the name of the GitHub environment |
| `repository_id` | A different repository that took over the name |
| `job_workflow_ref` | That the job belongs to `terraform.yaml` on `main` |

This was decided in [ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md). Entra ID makes the decision, so it depends neither on GitHub's settings nor on how the workflows are written.
Rewriting a workflow on a branch does not get a token that matches the conditions. There are two reasons.

- The protection is in place, in code, from the very first run. With the method of setting "allowed branches" on GitHub environments, a person sets it per environment,
  and there is room to forget. Environments are created without protection on their first run.
- It can be checked in the live environment. It has been checked that an exchange from a branch to an identity that trusts only `main` is refused with `AADSTS7002131`.

The expressions use no wildcards such as `*`. With `*`, a branch named like `x@refs/heads/main` could slip through the conditions.

The read-only `plan` trusts only the `sub` of the environment `plan`, so that it can be used for the plans of PRs.
Only the portal identity also trusts `agents.yaml` on `main`, with a second credential (`github-agents`). This is for evaluating the agents before a release and once a week.

The unit test `test_identities_that_change_azure_are_used_only_by_the_apply_job` ([tests/unit/test_ci.py](../../tests/unit/test_ci.py))
checks the jobs that use identities for changes. Only these are allowed: `apply` in `terraform.yaml`, the two jobs that let go,
`evaluate` in `agents.yaml`, and `samples.yaml`, which runs with a team's app.
A live spec ([tests/spec/test_bootstrap.py](../../tests/spec/test_bootstrap.py)) checks the trust of every identity daily.

### Sign-in settings

The `Sign-in settings` step of the workflows turns the output of `uv run alzkit ci env` into environment variables.
It outputs only the tenant ID, the control plane subscription, the client ID, and the markers for using OIDC (such as `ARM_USE_OIDC=true`). There are no secrets.

- The client ID of the `plan` identity is in `config/seed.yaml`, which seeding writes.
- The client IDs of the other identities are read by `alzkit ci client-id <identity name>`, which asks Azure based on the naming rules. They are not written in settings files.

## 5. Seeding and the GitHub App

### Seeding

**Seeding** is the work of creating once, with a person's permissions, the minimum needed until the pipelines can run on their own.
The permission to grant permissions is needed first, so the pipelines cannot do it. It is done on the setup screens, started from the public introduction page.
The work is done by the workflow "Setup" in your own repository, with the permissions of the person who signed in ([ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)). The same can be done with commands. The steps are in [OPS-001](../operations/OPS-001-initial-setup.en.md).

The person who runs it needs Global Administrator in Entra ID, and Owner at the topmost scope of the tenant.
On the screens, "Setup" assigns Owner only while it works, and removes it when it is done.

```bash
uv run alzkit seed plan
```

```bash
uv run alzkit seed apply
```

`seed plan` only reads, and shows what will change. What `seed apply` creates is summarized at the top of [src/alzkit/seed.py](../../src/alzkit/seed.py).

- The storage for the state, and the container for the state of the `bootstrap` stack. A policy that prevents its deletion ([ADR-0022](../adr/ADR-0022-state-storage-protected-by-policy.en.md))
- The CI identities `plan`, `bootstrap`, `directory`, `management`, and `vending`, and their trust, and the portal identity. These need permissions that only a tenant administrator can grant
  (Microsoft Graph, the Entra ID diagnostic settings, the billing role)
- The top management groups (`<root_id>`, `<root_id>-canary`), and the tenant-wide management group settings
- The portal's location (resource group, storage, Container Apps environment), the app registration for sign-in, the tables for records,
  the key vault that holds the GitHub App's key, and a role that can only sign
- The agents' location (Foundry)

The result is written to `config/seed.yaml`. It holds things such as the client ID of the plan identity and the portal's host name, and none of it is secret. It is committed through a PR.
After the merge, the `bootstrap` stack creates the remaining identities and state locations, and the portal's pipeline deploys the portal.

Seeding gives the same result however many times it runs. Run it again when you change `config/platform.yaml` and when you change the seeding code (`src/alzkit/seed.py` and `src/alzkit/seed_resources.py`).
The reverse (deleting the whole always-on part) is `uv run alzkit seed remove`, and can also be done by starting the workflow "Setup" by hand.

### GitHub App

The portal, as a GitHub App, turns requests into PRs and starts the platform deployment and destruction.
The App is created once on the setup screens, and installed only on your own repository (when seeding was run with commands, it is created from the portal's "Administration").

The App's permissions are fixed by `permissions` in [src/alzportal/github.py](../../src/alzportal/github.py).

| Permission | What it is used for |
|:--|:--|
| `actions: write` | Starts the workflows that deploy and destroy the platform. Reads the run status |
| `checks: read` | Reads the check results of request PRs |
| `contents: write` | Turns a request into a branch and a commit. Merges an approved PR |
| `metadata: read` | Comes with every App |
| `pull_requests: write` | Turns a request into a PR |

The permission to change workflow files (`workflows`) is not given. The portal imports the App's private key into the key vault.
It is placed in a form that cannot be taken out, and the portal only asks for signatures with its managed identity ([ADR-0010](../adr/ADR-0010-no-secrets.en.md)).

Finally, protect `main`. "Protect main" on the last screen of the setup or on the portal's Admin page sets the rules in [.github/rulesets/main.json](../../.github/rulesets/main.json).
The portal's App does not get this permission; a throwaway App is used instead ([ADR-0051](../adr/ADR-0051-setup-from-the-introduction-page.en.md)).
Getting into `main` then requires a PR, and passing the check `Static checks`.

If you set approvers (Required reviewers) on the GitHub environments (other than `plan`), approval on GitHub is needed before an apply.
This is optional. Even without it, the identities trust only the apply job on `main`, so no change can be made from a branch.

## 6. Not running at the same time

Two applies must not change the same state at the same time. GitHub Actions' `concurrency` limits what runs at the same time.

| Where | Group | Cancel in progress? |
|:--|:--|:--|
| `landing-zone.yaml` | `landing-zone-<PR number or branch>` | No. Merges to `main`, the daily run, deploy, and destroy run in turn |
| `vending.yaml` | `vending-<PR number or commit>` | No. Requests do not wait for each other |
| The apply in `terraform.yaml` | `state-<stack>[-<landing zone>]` | No. Applies to the same state run one at a time. Waiting ones are not cancelled either (`queue: max`) |
| `portal.yaml` | `portal-<PR number or branch>` | Only for PRs |
| `ci.yaml` | `ci-<PR number or branch>` | Yes (does not touch the state) |
| `updates.yaml` | `updates` | Yes (only reads) |
| `retry.yaml` | `retry-<failed run>` | No |
| `agents.yaml` | `agent-evaluation` | No |
| `setup.yaml` | `setup` | No |
| `samples.yaml` | `samples-sales-portal` | No |

Stopping an apply midway leaves the state half-done. That is why anything that changes Azure has `cancel-in-progress: false`.
In addition, the apply waits for the state lock to be released with `-lock-timeout=30m`.

The platform pipeline and the vending pipeline can run at the same time. The vending state is per landing zone, so the apply group `state-landing-zones-<name>` puts them in order.
While a landing zone apply is running, the portal does not start destroying the platform. This prevents what was deleted from being created again and left behind.

## 7. From a request to a PR to an apply

[ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md) decided that a request becomes a PR as a change to settings files (for the reasons, see chapter 5 of [LRN-001](LRN-001-overview.en.md)).
The code that turns a request into a PR is in [requests.py](../../src/alzportal/requests.py), the checks before it is submitted are in [request_checks.py](../../src/alzportal/request_checks.py),
and the progress is in [request_progress.py](../../src/alzportal/request_progress.py) (all in `src/alzportal/`).

```mermaid
sequenceDiagram
  participant User
  participant Portal
  participant GitHub
  participant Pipeline
  User->>Portal: Submits a request
  Portal->>Portal: Validates and records it
  Portal->>GitHub: Creates a branch, a commit, and a PR
  GitHub->>Pipeline: PR checks and plan
  Portal->>GitHub: On approval, merges the PR
  GitHub->>Pipeline: Apply on the push to main
  Pipeline-->>Portal: The portal reads the result of the run
```

1. **Submit** (`submit`): The portal checks the form against the definition's schema, and checks the reason (10 to 2000 characters).
   If the same target already has a request in progress, it refuses. After applying the change to the definition, it checks the same validation as CI, free IP addresses, reservation quotes, and so on, and writes to the table of records.
2. **Make a PR** (`_send`): It creates a branch `request/<request number>` from `main`, writes the definition file, and creates a PR whose title holds the request number and its kind (the title is in Japanese, the repository's language).
   The PR body holds only the request number, the kind, the files to change (also the quote for reservation purchases), and a link to the request's screen in the portal.
   The requester's name and the reason are not put in the repository.
3. **Wait for the checks**: The portal reads the results of the PR checks (`Static checks` and the plan) from GitHub.
   The state on the screen goes Checking, Check failed, or Waiting for approval.
4. **Approve** (`approve`): Only requests that are Waiting for approval can be approved. The portal first records who approved,
   and then merges with squash, naming the head commit of the PR. If the record cannot be kept, it does not merge.
   Reject and withdraw close the PR.
5. **Follow the apply**: It reads the run on the merge commit. For landing zone and team requests that is `vending.yaml`;
   for requests that change the platform settings (`config/settings.yaml`) it is `landing-zone.yaml`. The state on the screen goes Applying, Apply failed, or Done.

There is one exception. Creating an account for a team member does not become a PR. After approval, the portal creates it when the requester receives it.

![A platform administrator checks the content of a request and the check results, and approves it](../../portal/public/media/approve.en.gif)

Platform settings and configuration follow the same flow. Choosing toggles in "Administration" → "Change platform configuration" makes a PR that changes `config/settings.yaml`.

![Changing toggles in the portal makes a PR](../../portal/public/media/settings.en.gif)

### The files a portal PR may change

In case the portal is taken over, CI checks the files changed by PRs that the App was involved in.

```bash
          if [ "${#apps[@]}" -eq 0 ]; then exit 0; fi
          changed="$(git diff --name-only --no-renames origin/main...HEAD)"
          outside="$(grep -v -e '^config/landing-zones/' -e '^config/teams/' -e '^config/settings\.yaml$' <<< "$changed" || true)"
          if [ -n "$outside" ]; then
            echo "::error::${apps[0]} が、払い出しとチームの定義（config/landing-zones/、config/teams/）と config/settings.yaml のほかを変えています。"
            echo "$outside"
            exit 1
```

(lines 54 to 60 of [.github/workflows/ci.yaml](../../.github/workflows/ci.yaml))

This check is written directly in the first step, before any of the repository's code runs. It takes effect if any of the PR's author, the person who ran it (`actor`), or the person who re-ran it (`triggering_actor`)
is a `[bot]` (except Dependabot).
The protection of `main` requires `Static checks` to pass, so a change that does not pass this check does not get into `main`.

### Deploying and destroying the platform from the portal

"Deploy the platform" and "Destroy the platform" in "Administration" call `start` in [src/alzportal/pipeline.py](../../src/alzportal/pipeline.py).

- If a platform deployment or destruction is running, it refuses. Destroy is also refused while a landing zone apply is running.
- It first records who started it. If the record cannot be kept, it does not start.
- It starts `landing-zone.yaml` on `main`, with `action`, `confirm`, `request` (the number that ties it to the record), and also `everything` when "Also delete what normally stays" was chosen for a destroy.
  The run's title (`run-name`) shows `action` and the number, so the portal can tell which run came from whose operation.
- The confirmation input for destroy is checked both by the API and by the workflow.

![Deploying and destroying the whole platform from the Administration screen](../../portal/public/media/deploy.en.gif)

> **Try it**
>
> Run the tests that check the pipeline rules, without connecting to Azure.
>
> ```bash
> uv run pytest tests/unit/test_ci.py
> ```
>
> Next, locally change `identity: connectivity` of the `connectivity` job in [.github/workflows/landing-zone.yaml](../../.github/workflows/landing-zone.yaml)
> to `identity: management`, and run it again.
> The identity no longer matches `config/stacks.yaml`, so `test_landing_zone_workflow_follows_the_stack_list` fails. After checking, put the file back.

## 8. Weekly checks

| What | Where | How it reports |
|:--|:--|:--|
| GitHub Actions, Python and npm packages, Terraform providers | Dependabot ([.github/dependabot.yml](../../.github/dependabot.yml), Mondays 09:00) | PRs |
| Azure API versions in `.tf`, the ALZ and AMBA libraries, Terraform, uv, TFLint | `alzkit versions check` in `updates.yaml` | An `updates` Issue |
| The agents' models (new versions, successors, retirements, unit prices) | `alzkit models check` in `updates.yaml` | An `agent-models` Issue |
| Documents with no English version, and outdated translations | `alzkit docs translations` in `updates.yaml` | A `translations` Issue |
| The agents' behavior | `agents.yaml` | An `agent-evaluation` Issue |

How to respond to each Issue is in [MAINTAINING.md](../../MAINTAINING.md) and [OPS-003](../operations/OPS-003-operations.en.md).

## Check your understanding

```quiz
? A user's request changed config/landing-zones/shop.yaml, and it was merged to main. What runs?
- landing-zone.yaml applies every stack in order
+ vending.yaml plans only that landing zone, and applies it if the platform is deployed
- The portal creates it directly in Azure with its managed identity
> Of the platform and vending pipelines, a change to a landing zone definition starts only vending.yaml (ADR-0028). The paths of landing-zone.yaml exclude config/landing-zones/.
> The portal has no permission to create landing zones.
```

```quiz
? Someone rewrote terraform.yaml on a branch and tried to use the governance identity in the apply job. What happens?
- If the environment governance has no approvers, the apply works
- As with the plan of a PR, it can at least read
+ Entra ID refuses the token exchange, and the sign-in fails
> The identities for changes accept only tokens whose job_workflow_ref is terraform.yaml on main (ADR-0034).
> Entra ID makes the decision, so rewriting the workflow or changing environment settings cannot get around it. Not even read permission is given.
```

```quiz
? Why does the apply job make the plan again instead of using the plan file made in the PR?
- Because making it again is faster
+ Because the plan file is not saved as an artifact (anyone can download artifacts in a public repository), so it is made again and passes the same checks
- Because the plan of a PR has no checks
> A plan file contains setting values, and anyone can download the artifacts of a public repository.
> So the apply job makes it again with the stack's identity, and passes the tests/plan checks once more before applying.
```

```quiz
? When destroying the whole platform, there was not a single landing zone (landing-zones). Why do the later destroy jobs still run?
- Because the destroy jobs have no needs
+ Because the later jobs use !cancelled() && !failure() as their condition, so they run even when the earlier one was skipped
- Without landing zones, destroy does not run
> In GitHub Actions, without a condition, a job whose needs were skipped is skipped too.
> The destroy jobs use "nothing failed or was cancelled" as their condition, so they go on in order even when there are no landing zones.
```

```quiz
? Why does the bootstrap stack, and not seeding, create the trust of a newly added identity?
- Because seeding cannot create identities
+ Because people do only the minimum until the pipelines run, and the pipelines apply the rest and leave a record
- Because the bootstrap stack can be applied even from a PR
> Seeding creates only what needs the permission to grant permissions first (the plan, bootstrap, directory, management, and vending identities, the state location, and so on) (ADR-0010).
> After that, the bootstrap stack creates things with an apply from main. A PR only plans.
```

## Summary

- The workflows are split by who makes the change. Platform administrators' changes go to `landing-zone.yaml`, users' requests to `vending.yaml`, and the portal to `portal.yaml`.
- `terraform.yaml` handles one stack in this order: plan and checks, (the step that lets go), apply of a plan made again, and live specs.
- Platform stacks are deployed in the order of `config/stacks.yaml`, and destroyed in reverse order. The always-on part, and the stacks marked to stay (`destroy`), are normally not destroyed.
- The identities for changes trust only the job of `terraform.yaml` on `main`, with conditions in Entra ID. There are no secrets.
- A person does seeding once, and the pipelines create the rest. The portal, as a GitHub App, turns requests into PRs and merges them on approval.

## Learn more

- [ADR-0028](../adr/ADR-0028-pipelines-by-who-changes.en.md): splitting the pipelines by who makes the change
- [ADR-0003](../adr/ADR-0003-stacks-and-identities.en.md): splitting state and identities per stack
- [ADR-0034](../adr/ADR-0034-apply-identities-trust-only-main.en.md): the identities for changes trust only the apply on `main`
- [ADR-0027](../adr/ADR-0027-canary-first.en.md): passing through the canary hierarchy first
- [ADR-0047](../adr/ADR-0047-detach-before-removal.en.md): before a part is removed, the side that uses it lets go
- [ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md): requests become PRs
- [ADR-0010](../adr/ADR-0010-no-secrets.en.md): no secrets
- [DES-002](../design/DES-002-control-plane.en.md): details of the always-on part, identities and permissions, and the plan checks
- Chapters 5 and 11 of the [architecture design](../design/DES-001-architecture.en.md): identities and permissions, CI/CD and tests
- [OPS-001](../operations/OPS-001-initial-setup.en.md): the steps for seeding and the GitHub App
- [OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md): the steps for deploying and destroying the platform
- [OPS-003](../operations/OPS-003-operations.en.md): what runs automatically, and responding to alerts
