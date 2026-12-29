---
id: LRN-007
title: Finding your way around the code
status: approved
updated: 2026-12-29
summary: A map of the repository, how settings connect to deployment, the test layers, and examples of changes
minutes: 40
source_hash: "b1a646968cee"
---

# Finding your way around the code

This chapter explains what is where in the repository, and how the pieces connect.
Then it walks through three common changes (adding a toggle, adding a policy, adding a screen to the portal) in the order of the files you touch.
Platform administrators fix things themselves and keep things up to date themselves. If you know what changes when you touch what, you can keep changes small and safe.

## What you will learn in this chapter

- You can explain the role of each directory in the repository, and how settings connect to Azure
- You know the `alzkit` commands, and where the test layers (unit, plan, live, screens, agents) are
- You know which files to touch when adding a toggle, a policy assignment or exemption, or a portal screen and API
- You can explain the rules for keeping the documents (the Japanese source and the English versions), and their commands

Prerequisites: [LRN-001 Overview and philosophy](LRN-001-overview.en.md), [LRN-006 Pipelines and identities](LRN-006-pipelines-and-identities.en.md)

## 1. A map of the repository

| Location | Contents | Language |
|:--|:--|:--|
| [config/](../../config/) | All inputs. `platform.yaml`, `settings.yaml`, `profiles/`, the list of stacks, the management group hierarchy, the policy settings, landing zone and team definitions | YAML |
| [schemas/](../../schemas/) | JSON Schemas for the inputs and for the documents' front matter. The portal's forms are also built from them | JSON Schema |
| [stacks/](../../stacks/) | Terraform stacks. One directory is one state | Terraform |
| [modules/](../../modules/) | Modules the stacks use. `config` (settings and naming rules), `policy`, `management-groups`, `firewall-rules`, `subscription-settings`, the services created in landing zones (`ai-service`, `data-service`, `databricks-service`), and their parts (`encrypted-storage`, `private-endpoint`) | Terraform |
| [lib/](../../lib/) | The library the `alz` provider reads. The versions of the ALZ and AMBA libraries, the hierarchy definition (generated from the settings), and the policies only this platform has | JSON |
| [src/alzkit/](../../src/alzkit/) | Tools. Validating settings and documents, seeding, the plan checks, helpers for the pipelines, the Azure clients | Python |
| [src/alzportal/](../../src/alzportal/) | The portal's API. It uses `alzkit` | Python (FastAPI) |
| [src/alzsetup/](../../src/alzsetup/) | The GitHub Actions side of the initial setup that starts from the introduction page. It runs the seeding of `alzkit` | Python |
| [portal/](../../portal/) | The portal's screens. `portal/site/` holds the introduction page placed on GitHub Pages, and the screens for the initial setup, protecting `main`, and taking in the template's changes | TypeScript (React) |
| [tests/](../../tests/) | Six layers: `unit`, `plan`, `combinations`, `spec`, `e2e`, `agents` | Python (pytest) |
| [docs/](../README.en.md) | Documents. Requirements, design, ADRs, operating procedures, user guides, and this course | Markdown |
| [.github/](../../.github/) | Workflows, shared steps (`actions/`), the rules for `main`, Dependabot | YAML |
| [samples/](../../samples/) | The sample app used for end-to-end checks. Not part of the platform | Bicep and others |

The Python tools become two commands, `alzkit` and `alzportal`, through [pyproject.toml](../../pyproject.toml) (the workflow runs `alzsetup` with `python -m alzsetup`).
The tools are set up with `uv sync` ("Set up" in [CONTRIBUTING.md](../../CONTRIBUTING.md)).

## 2. How the parts connect

```mermaid
flowchart LR
  cfg["YAML in config/"] --> sch["Validated with schemas/"]
  sch --> kit["alzkit<br>Validation, tests, portal"]
  cfg --> mod["modules/config<br>Settings and naming rules"]
  mod --> stk["stacks/"]
  lib["lib/ and the ALZ library"] --> stk
  stk -- "Pipelines" --> az["Azure"]
  kit -- "Plan checks, live specs" --> az
  ptl["Portal"] -- "Requests as PRs" --> cfg
  ptl -. "Reads only" .-> az
```

### Two implementations that read the settings

Terraform reads the settings as YAML. There are no variable files (`.tfvars`).
[modules/config/main.tf](../../modules/config/main.tf) reads them, and every stack goes through this module.

```hcl
  platform = merge(
    yamldecode(file("${var.config_dir}/platform.yaml")),
    yamldecode(file("${var.config_dir}/settings.yaml")),
  )

  # The toggle values are decided by the profile. Only the items written in toggles of settings.yaml
  # replace the profile's values (ADR-0035).
  toggles = merge(
    yamldecode(file("${var.config_dir}/profiles/${local.platform.profile}.yaml")).toggles,
    try(local.platform.toggles, {}),
  )
```

(lines 7 to 17 of [modules/config/main.tf](../../modules/config/main.tf))

Python's [src/alzkit/config.py](../../src/alzkit/config.py) returns the same values by the same rules (`effective_toggles` and others).
The naming rules also exist in both Terraform (`modules/config`) and Python ([src/alzkit/naming.py](../../src/alzkit/naming.py)).
This is the one exception to the rule of not writing the same thing in two places, because Terraform needs them for deployment, and Python for validation, tests, and the portal.
[tests/unit/test_terraform_parity.py](../../tests/unit/test_terraform_parity.py) checks that they match.

### The shape of a stack

Every stack first calls `module "config"` and takes the values it needs into `locals`.

```hcl
module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}
```

(lines 15 to 18 of [stacks/connectivity/main.tf](../../stacks/connectivity/main.tf))

After that, toggles such as `local.toggles.firewall` decide whether to place a part.
Resources are `azapi_resource`, with the Azure Resource Manager type and API version written as they are ([ADR-0002](../adr/ADR-0002-azapi-only.en.md)).

- **Stacks do not read the state of other stacks.** The IDs they need are built from the naming rules (`module.config.platform_resources` and others).
  Values decided at run time, such as the firewall's private IP, are read from the live environment.
- **`for_each` keys are values known at plan time.** If an ID that is unknown until the resource is created is used as a key, the plan cannot be made.
  Names built from the naming rules are known even before the resource exists.
- **Temporary failures are absorbed by `azapi` retries.** For example, `retry_not_ready` in the connectivity stack waits and retries on the error where a just-created resource group cannot be seen yet. It waits only on writes. If it also waited on reads, the plan would keep waiting for something that was deleted by hand, fail, and never recreate it.
  For a resource with `retry`, `azapi` does not retry a dropped connection (a connection reset and the like) by itself. Every `retry` includes the pattern for transport errors (`module.config.retry.transport`).
  This is to finish in one apply.

The stacks and the resource types they may handle are written in [config/stacks.yaml](../../config/stacks.yaml). When you add a new resource type, add it here too.
If you do not, the plan checks ([tests/plan/test_resource_types.py](../../tests/plan/test_resource_types.py)) fail.

### From the portal to the settings

The portal does not write settings files directly. The request forms (`KINDS` in [src/alzportal/request_kinds.py](../../src/alzportal/request_kinds.py))
decide which files may be changed (landing zone and team definitions, `config/settings.yaml`) and which fields.
[src/alzportal/requests.py](../../src/alzportal/requests.py) turns a request into a PR (chapter 7 of [LRN-006](LRN-006-pipelines-and-identities.en.md)).
The input fields of a form are built from the schemas in `schemas/` by the screen component [portal/src/components/SchemaForm.tsx](../../portal/src/components/SchemaForm.tsx).

## 3. The alzkit commands

The list of commands is at the top of [src/alzkit/__main__.py](../../src/alzkit/__main__.py), and the commands themselves are in `src/alzkit/cli/`. Run them with `uv run alzkit <command>`.

### Used locally

| Command | What it does | Connects to |
|:--|:--|:--|
| `validate [--strict]` | Validates the settings with the schemas, and with rules the schemas cannot express. `--strict` fails on placeholder values | Nothing |
| `docs check` | Validates the documents' front matter, IDs and file names, links, the format of the quizzes, code excerpts, translations, and generated blocks | Nothing |
| `docs generate` | Rewrites the generated blocks (the list of documents, the table of toggles, the mapping of requirements to tests) | Nothing |
| `docs translations` | Lists the documents that have no English version, and those whose translation is outdated | Nothing |
| `docs translated <file>` | Writes the hash of the current Japanese body into an English version whose translation was fixed | Nothing |
| `terraform check` | `terraform fmt -check`, `init -backend=false` and `validate` for each stack, and `tflint` | Nothing |
| `lib generate` | Rebuilds `lib/architecture_definitions/` from `config/management-groups.yaml` | Nothing |
| `versions check` / `versions update` | Shows the difference between the pinned versions (Azure API versions, the ALZ and AMBA libraries, Terraform, and so on) and the latest ones / rewrites them to the latest | GitHub tags (no Azure credentials) |
| `models check` | Shows new versions, successors, planned retirements, and unit price differences of the agents' models | Azure (read) |
| `seed plan` / `seed apply` / `seed remove` | Seeding (chapter 5 of [LRN-006](LRN-006-pipelines-and-identities.en.md)), and deleting the whole always-on part and the portal after the platform is destroyed | Azure and Entra ID (a person's permissions) |

### Used by the pipelines

| Command | What it does |
|:--|:--|
| `ci ready`, `ci env`, `ci client-id`, `ci backend`, `ci state-exists`, `ci platform-deployed` | Whether the initial setup is done, sign-in settings, the identities' client IDs, the state location, whether the platform is deployed |
| `ci landing-zone-mode`, `ci vending-mode` | What this run does |
| `ci landing-zones [--changed-from]` | The names of the landing zones to handle |
| `ci new-subscription <landing zone> [--wait]` | Whether a new subscription is created first, and the wait until it can be used |
| `ci annotate-terraform` | Turns the errors in Terraform's output into GitHub Actions annotations |
| `ci reapply [--always]` | Runs a failed Terraform again from where it stopped. Failures that waiting solves (a read right after creation, a newly created Databricks) are retried for up to 1 hour. With `--always`, other failures are also retried, up to twice |
| `ci release build` / `upload` / `evaluation`, `ci portal-url`, `ci agents-changed` | The portal's release, URL, and the evaluation of the agents |
| `policy remediate`, `policy exemptions` | Policy remediation, exemptions that are close to or past expiry |
| `amba cleanup`, `vm-monitoring cleanup`, `detach <side>` | Cleanup when a part is removed, and the steps that let go of it ([ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)) |
| `leftovers before` / `after`, `capacity wake` / `sleep`, `databricks …` | Cleaning up what Terraform does not delete in a destroy, running a stopped data capacity only during the apply, and what is done before and after a Databricks apply |

Each file in `src/alzkit/` is one topic. For example, `plan.py` is the content of the plan checks, `seed.py` is seeding (what it creates is in `seed_resources.py`),
`docs.py` is document validation, and `arm.py` and `graph.py` are the clients for Azure and Microsoft Graph.

## 4. The test layers

[ADR-0007](../adr/ADR-0007-testing.en.md) decided to write tests with pytest, and to write the live specs first (for the reasons, see chapter 5 of [LRN-001](LRN-001-overview.en.md)).

| Layer | Location | What it checks | Azure | Where it runs |
|:--|:--|:--|:--|:--|
| Unit tests | [tests/unit](../../tests/unit/) (the portal's API in `tests/unit/portal`) | Settings validation, the tools, the workflow rules, the portal's API | Not needed | CI (`uv run pytest`) |
| Plan checks | [tests/plan](../../tests/plan/) | That the plan has no change that should be stopped | Needed to make the plan | Plan and apply in `terraform.yaml` |
| Combination plans | [tests/combinations](../../tests/combinations/) | That every stack can be planned with any combination the platform settings allow | Not needed | CI (when Terraform or the settings change) |
| Live specs | [tests/spec](../../tests/spec/) | That Azure after deployment meets the specification | Read | After apply, daily, after destroy |
| Screen tests | [tests/e2e](../../tests/e2e/) | Operate the portal, started with sample data, in a browser and check it | Not needed (`test_deployed.py` uses the deployed portal) | `portal.yaml` |
| Agent evaluation | [tests/agents](../../tests/agents/) | Ask the real models fixed questions, and check the answers | Needed | `agents.yaml` |

- The unit tests are the default of `uv run pytest`, through `testpaths` in `pyproject.toml`.
- CI checks only that `tests/plan` and `tests/spec` can be loaded (there is no plan and there are no credentials, so all of them are skipped).
- For live specs, there is a `tests/spec/test_<stack>.py` for each stack. They do not use the Terraform state, and read Azure Resource Manager directly.
  They run only with `--live`. Checks after a destroy use `--after-destroy`, and those that check denials in the preflight validation of a deployment use `--preflight`.
- Tests carry the IDs of the requirements they cover with `@pytest.mark.req("...")`. `alzkit docs check` checks that the IDs are in the requirements specification,
  and `docs generate` builds the table that maps requirements to tests in the [requirements specification](../requirements/REQ-001-requirements.en.md).

The static checks for Terraform are `uv run alzkit terraform check`. Locally, without tflint, it skips tflint (in CI it is required).

> **Try it**
>
> Run the portal with sample data, without connecting to Azure or GitHub.
>
> ```bash
> (cd portal && npm ci && npm run build)
> ```
>
> ```bash
> uv run alzportal --demo
> ```
>
> Open <http://127.0.0.1:8000>. The band at the top of the screen switches the viewer (a user, a platform administrator, and so on) and the state of the platform.

## 5. Examples of changes

The three examples from here are lists of the files you touch. In all of them, opening a PR runs CI and the plan, and the merge lets the pipelines apply the change.

### Example 1: Adding a toggle

This is the case of making a new part that costs money something you can place with a toggle.

| Step | File | What to do |
|:--|:--|:--|
| 1 | [schemas/toggles.schema.json](../../schemas/toggles.schema.json) | Add the item. `title`, `description`, the type (`type` or `enum`). `x-cost` if it costs money |
| 2 | [config/profiles/free.yaml](../../config/profiles/free.yaml), [production.yaml](../../config/profiles/production.yaml) | Write a value in both. A profile needs a value for every item. Items without `x-cost` get the same value |
| 3 | `stacks/<stack>/*.tf` | Switch `for_each` or values with `local.toggles.<item>` |
| 4 | [config/stacks.yaml](../../config/stacks.yaml) | Add any new resource types or resource provider registrations |
| 5 | [config/policy.yaml](../../config/policy.yaml) | If a policy turns on a feature that costs money, tie it to the item with `gated_assignments` |
| 6 | [src/alzkit/plan.py](../../src/alzkit/plan.py) | If the resource is of a type protected from deletion (`PROTECTED_TYPES`), add its Terraform address and the item to `TOGGLED_RESOURCES`. This keeps the checks from stopping the deletion when the item is turned off |
| 7 | [src/alzkit/detach.py](../../src/alzkit/detach.py) | If the side that uses the part must let go of it before it is removed ([ADR-0047](../adr/ADR-0047-detach-before-removal.en.md)) |
| 8 | `tests/spec/test_<stack>.py` | That it exists when on, and does not exist when off (for example, `COSTLY_TYPES` in [tests/spec/test_connectivity.py](../../tests/spec/test_connectivity.py)) |
| 9 | Documents | Rebuild the table of toggles in the [architecture design](../design/DES-001-architecture.en.md) with `uv run alzkit docs generate`. Record the decision in an ADR |

Terraform's `modules/config` and Python's `alzkit.config` do not hard-code items by name, so they need no change.
The portal's "Platform configuration" screen also builds its input fields and the "costs money" explanation from the schema, so it needs no change either.

How to check:

- `uv run alzkit validate`: reports items that have no value in a profile as problems.
- `uv run pytest`: `test_free_differs_from_production_only_where_it_costs_money` stops differences in items without `x-cost`.
- The PR's plan: shows what is added in which stack. If the item is off in the current profile, nothing is added.

### Example 2: Adding a policy assignment, adding an exemption

#### Adding an assignment

What is assigned to which management group is decided by the ALZ library and the archetypes in `lib/`.
An **archetype** is a bundle of policies attached to a management group. Assignments only this platform has are written in the `*_custom` archetypes.

```json
{
  "$schema": "https://raw.githubusercontent.com/Azure/Azure-Landing-Zones-Library/main/schemas/archetype_definition.json",
  "name": "landing_zones_custom",
  "policy_assignments": [
    "Deny-AI-Unapproved-Model",
    "Deny-Spoke-Dns-Zones",
    "Deny-VNet-Without-Ipam"
  ],
  "policy_definitions": [],
  "policy_set_definitions": [],
  "role_definitions": []
}
```

([lib/archetype_definitions/landing_zones_custom.alz_archetype_definition.json](../../lib/archetype_definitions/landing_zones_custom.alz_archetype_definition.json))

| Step | File | What to do |
|:--|:--|:--|
| 1 | `lib/policy_definitions/<name>.alz_policy_definition.json` | Add the definition if it is not built in or in ALZ. Also list it in `policy_definitions` of the `root_custom` archetype |
| 2 | `lib/policy_assignments/<name>.alz_policy_assignment.json` | Add the assignment. Follow the shape of an existing assignment (for example, `Deny-VNet-Without-Ipam`) |
| 3 | `lib/archetype_definitions/<archetype>_custom.alz_archetype_definition.json` | Add the name to `policy_assignments` |
| 4 | [modules/policy/settings.tf](../../modules/policy/settings.tf) | Pass platform values (such as the ID of the log destination). Build them from the naming rules; do not read the state of other stacks |
| 5 | [config/policy-roles.yaml](../../config/policy-roles.yaml) | If the remediation identity needs a role that is not in the list, add it |
| 6 | [config/policy.yaml](../../config/policy.yaml) | `gated_assignments` if it turns on a feature that costs money. `removed_assignments` if an ALZ assignment is not used |
| 7 | `tests/spec/test_policy.py`, `tests/spec/policy_checks.py`, and others | For a policy that denies, check that violating content is actually denied ([ADR-0007](../adr/ADR-0007-testing.en.md), 3.2 of [DES-003](../design/DES-003-governance.en.md)) |

If an assignment name in `config/policy.yaml` is misspelled, the `postcondition` in [modules/policy/main.tf](../../modules/policy/main.tf) stops the plan.
When you change the structure of management groups, fix [config/management-groups.yaml](../../config/management-groups.yaml) and run `uv run alzkit lib generate`.
After the merge, the change goes into the canary hierarchy with `policy-canary`, and after it passes the live specs, into production with `policy`.

#### Adding an exemption for a landing zone

Exemptions for each landing zone are written in `exemptions` of that landing zone's definition. Usually, users request them with "Policy exemption" in the portal.

```yaml
exemptions:
- name: disks-without-customer-key
  assignment: landingzones/Enforce-Encrypt-CMK0
  policies:
  - Deny-OsAndDataDisk-Cmk
  category: waiver
  reason: 模擬の営業ポータルは検証用で、守るべきデータを置かない。ディスクは、Azure が管理する鍵で暗号化する。
  expires: '2027-06-30'
```

(From `config/landing-zones/sales-portal.yaml`. Requests rewrite this file, so it is neither linked nor pinned to line numbers.)

- The meaning of the fields is in `exemption` of [schemas/landing-zone.schema.json](../../schemas/landing-zone.schema.json). `expires` is optional.
- `uv run alzkit validate` stops entries that name a management group that does not cover that landing zone.
  Naming an assignment that does not exist, or a policy that is not in the assignment, makes the plan fail.
- [stacks/landing-zones/exemptions.tf](../../stacks/landing-zones/exemptions.tf) creates them. Those past their expiry go away on the next run.
  Those within 30 days of expiry appear in the daily `exemptions` Issue.

To exempt a Defender for Cloud recommendation in all subscriptions of the platform, write it in `benchmark_exemptions` of `config/settings.yaml`
("Platform-wide exemptions" in the portal; [modules/policy/benchmark.tf](../../modules/policy/benchmark.tf) creates them).
Exemptions for resources the platform creates itself are in `modules/policy/hub-exemptions.tf` and other files.

### Example 3: Adding a screen and an API to the portal

Using the "Private DNS zones" ledger as an example, we follow the path from the API to the screen.

| Step | File | What to look at in the example |
|:--|:--|:--|
| 1 | `src/alzportal/<topic>.py` | The content. `dns` in [src/alzportal/ledger.py](../../src/alzportal/ledger.py) |
| 2 | `src/alzportal/api/<topic>.py` | The route. `@router.get("/api/ledger/dns")` in [src/alzportal/api/ledger.py](../../src/alzportal/api/ledger.py). Add a new file to [src/alzportal/app.py](../../src/alzportal/app.py). Make the argument type `Signed` for anyone signed in, or `Admin` for platform administrators only |
| 3 | `src/alzportal/demo*.py` | Sample data. `uv run alzportal --demo` and the screen tests read this instead of Azure and GitHub |
| 4 | `tests/unit/portal/test_<topic>.py` | Unit tests for the API |
| 5 | [portal/src/api.ts](../../portal/src/api.ts) | Types, and the loading hook. `useDnsLedger` |
| 6 | `portal/src/pages/<screen>.tsx` | The screen. [portal/src/pages/DnsLedger.tsx](../../portal/src/pages/DnsLedger.tsx). The list of a ledger (filters, CSV, rows that open) is the shared `portal/src/components/LedgerList.tsx` |
| 7 | [portal/src/app.tsx](../../portal/src/app.tsx) and [portal/src/components/Shell.tsx](../../portal/src/components/Shell.tsx) | The screen's route (`/ledger/dns`), and the menu (`ITEMS`) |
| 8 | [tests/e2e/test_ledgers.py](../../tests/e2e/test_ledgers.py) | Checks through the screen, with sample data |
| 9 | Documents | [DES-007](../design/DES-007-portal.en.md), [GUIDE-001](../guide/GUIDE-001-portal.en.md) for a user's screen, and requirement IDs |

```python
@router.get("/api/ledger/dns")
def dns_ledger(services: Served, principal: Signed) -> dict[str, Any]:
    """Private DNS ゾーンの台帳（FR-PRT-31）。共有のゾーンと、見られる払い出しのゾーン。"""
    return services.ledger.dns(principal)
```

(lines 32 to 35 of [src/alzportal/api/ledger.py](../../src/alzportal/api/ledger.py))

![The ledgers (subscriptions, permissions, DNS, firewall, exemptions)](../../portal/public/media/ledger.en.gif)

Do not add an API through which the portal changes the platform or the landing zones in Azure. The portal's identity only reads them ([ADR-0009](../adr/ADR-0009-portal-requests-become-pull-requests.en.md)).
When you want to change Azure, add a kind of request (`KINDS` in `request_kinds.py`), and make it a PR as a change to a settings file.

How to check:

```bash
cd portal && npm run check && npm run build
```

```bash
uv run pytest tests/unit/portal
```

```bash
uv run --group e2e pytest tests/e2e
```

`npm run check` is Biome and the TypeScript type check. For the screen tests, first install the browser with `uv run --group e2e playwright install chromium`.
After the merge, `portal.yaml` builds the release, deploys it, and checks the deployed portal with the screen tests.

## 6. Keeping the documents

### The rules for documents

[ADR-0013](../adr/ADR-0013-documentation.en.md) decided to place the documents in `docs/` of this repository as Markdown, and to change them in the same PR as the code.
This gives one source for each document, and keeps reviews and history with the same mechanism as the code. The portal shows the documents included in the release.

| Rule | Contents |
|:--|:--|
| Front matter | `id`, `title`, `status`, `updated` in the YAML at the top. The course also has `summary` and `minutes`. The shape is [schemas/doc-frontmatter.schema.json](../../schemas/doc-frontmatter.schema.json) |
| File name | `<ID>-<name>.md`. The ID's prefix decides the location (`LRN` is `docs/learn/`) |
| Generated blocks | The parts between `<!-- generated:NAME:start -->` and `end`. Do not fix them by hand; use `uv run alzkit docs generate` |
| Design decisions | Recorded in ADRs. To change one, write a new ADR and mark the old one as superseded |
| Quizzes | The ```` ```quiz ```` blocks of the course. Lines of `? question`, `- choice`, `+ correct choice` (one), `> explanation` |
| Code excerpts | Writing `(Lines 3 to 11 of [name](path))` right after a code block makes the validation check that it is the same as those lines of that file. When the code changes and the lines move, it tells you the current line numbers. English versions may translate the comments, so only the source and line numbers are compared with the Japanese version |

### The Japanese source, and the English versions

[ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md) decided to make Japanese the source, and to place an English version next to it as `<name>.en.md`.

- The front matter of an English version holds the hash of the Japanese body at the time of translation (`source_hash`).
  The hash is made from the body without the front matter and the contents of generated blocks, so a change of only the date or of a generated table does not make the translation outdated.
- `docs check` fails on a document that has no English version. A document whose translation is outdated is not a failure; it is shown as a warning.
- Links from an English version to a document point to the English version, if the document has one.
- The documents directly under the repository root (README, CONTRIBUTING, SECURITY, MAINTAINING) are `<name>.md` in English and `<name>.ja.md` in Japanese.
- Terms follow the glossary table of ADR-0048.

When you change a Japanese document, fix the English version, and write the hash again.

```bash
uv run alzkit docs translated docs/learn/LRN-007-code-walkthrough.en.md
```

Translations not yet fixed are collected in the `translations` Issue by the weekly `updates.yaml`. `uv run alzkit docs translations` shows the same list.

![On the portal's documents screen, reading the documents and this course, and switching the language](../../portal/public/media/docs.en.gif)

## 7. Keeping up to date

How to follow outside changes is summarized in [MAINTAINING.md](../../MAINTAINING.md).

| Notice | What to do |
|:--|:--|
| Dependabot PRs (GitHub Actions, Python and npm packages, Terraform providers) | Merge them if the checks pass |
| The `updates` Issue (Azure API versions, the ALZ and AMBA libraries, Terraform, uv, TFLint) | Run `uv run alzkit versions update` and open a PR |
| The `agent-models` Issue | Fix `config/agents.yaml`. The portal's pipeline evaluates it before releasing |
| The `translations` Issue | Fix the `.en.md` and run `uv run alzkit docs translated <file>` |

When you raise the ALZ and AMBA libraries, read the definitions and assignments that are added or removed in the plans of `policy` and `policy-canary`.
If an assignment name used in `config/policy.yaml` is not in the library, the plan fails. For renamed ones, fix the overrides in `lib/`.

GitHub Actions are pinned by commit SHA, with the version in a comment (`uses: owner/action@<sha> # vX.Y.Z`).
A release is a tag on `main` (`vYYYY.MM.DD`); move **Unreleased** in [CHANGELOG.md](../../CHANGELOG.md) under that version.
The tag is a marker for people; what gets deployed is `main`.

## Check your understanding

```quiz
? You added a new toggle to schemas/toggles.schema.json, but forgot to write its value in config/profiles/free.yaml. Where do you find out?
+ uv run alzkit validate reports it as a problem: an item with no value
- Only partway through terraform apply
- You do not. An item with no value is treated as false
> A profile must have a value for every item, and alzkit validate (_check_profile) checks this.
> validate --strict also runs in CI's static checks, so it is stopped at the PR stage.
```

```quiz
? Stack A wants to use the ID of a resource that stack B created. What do you do?
- Read B's state with terraform_remote_state
+ Build the ID from the naming rules in modules/config
- Copy B's outputs into config/ by hand
> Stacks do not read the state of other stacks (ADR-0003). The reading side would need permission to read the whole state of the other stack.
> Names and IDs are built from the naming rules, and only values decided at run time are read from the live environment.
```

```quiz
? You want to add a button to the portal that lets users create a VNet subnet on the spot. How do you build it?
- PUT to Azure from the portal's API, with the portal's managed identity
+ Build it as a kind of request (KINDS in request_kinds.py), and make it a PR that changes the landing zone definition
- Have users create it in the Azure portal
> The portal's identity only reads the platform and the landing zones, and has no permission to change them (ADR-0009).
> Every change goes through checks, approval, and the pipelines as a PR to a settings file. Subnets can already be added with the "VNet vending and expansion" request.
```

```quiz
? You fixed a Japanese document and merged it without fixing the English version. What happens?
- CI's docs check fails, and you cannot merge
+ docs check only shows a warning, and it appears as an outdated translation in the weekly translations Issue
- The English version is translated again automatically
> A document with no English version is a failure, but an outdated translation is only a warning (ADR-0048).
> Outdated translations are found with source_hash, and reported in the translations Issue. After fixing it, write the hash again with alzkit docs translated.
```

```quiz
? You added a new policy assignment to lib/ and merged it to main. Where is it applied first?
+ To the canary hierarchy, with the policy-canary stack
- To the production hierarchy, with the policy stack
- Directly to every landing zone
> Changes that target management groups go into the canary hierarchy first, and move on to production only after they pass the live specs (ADR-0027).
> policy-canary and policy use the same modules/policy, changing only the target hierarchy.
```

## Summary

- The inputs are the YAML in `config/`, validated with `schemas/`. Terraform reads the same values with `modules/config`, and Python with `alzkit.config`.
- A stack takes its values from `module "config"`, does not read the state of other stacks, and builds IDs from the naming rules.
- `alzkit` has both local validation and helpers for the pipelines. The tests have six layers: unit, plan, combination plans, live, screens, and agents.
- For a change, first think whether YAML and the schemas are enough. Toggles, policies, and portal screens each have a set way of being touched.
- Japanese is the source of the documents, and English versions are tracked with `source_hash`. Generated blocks are rebuilt with `docs generate`.

## Learn more

- [Architecture design](../design/DES-001-architecture.en.md): the repository layout (chapter 2), settings and profiles (chapter 3), CI/CD and tests (chapter 11)
- [ADR-0007](../adr/ADR-0007-testing.en.md): the kinds of tests, and writing live specs first
- [ADR-0008](../adr/ADR-0008-python.en.md): writing the tools and the portal in Python
- [ADR-0013](../adr/ADR-0013-documentation.en.md): placing documents in the repository and validating them
- [ADR-0048](../adr/ADR-0048-bilingual-documents-and-portal.en.md): the Japanese source and the English versions, and the glossary
- [DES-003](../design/DES-003-governance.en.md): how policies are put together, how platform values are passed, exemptions
- [DES-007](../design/DES-007-portal.en.md): the design of the portal's API and screens
- [CONTRIBUTING.md](../../CONTRIBUTING.md): setup, check commands, and the rules for PRs and documents
- [MAINTAINING.md](../../MAINTAINING.md): how to keep up to date, and how to raise the libraries
- [docs/README.en.md](../README.en.md): the list of documents, and the rules for managing them
