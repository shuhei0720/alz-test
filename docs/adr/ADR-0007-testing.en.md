---
id: ADR-0007
title: Tests are written with pytest, and live specs are written first
status: approved
updated: 2026-12-29
source_hash: "d69b98c1c76e"
---

# ADR-0007: Tests are written with pytest, and live specs are written first

## Context

Tests that use Terraform mocks can only check "whether the code produces the intended plan".
Whether a policy actually takes effect, whether a route is actually added, and whether a name resolves to a private IP cannot be known without looking at the deployed environment.

## Decision

Tests are divided into six kinds, and all are written with pytest.

| Kind | Location | What it checks | Connection to Azure |
|:--|:--|:--|:--|
| Unit tests | `tests/unit` | Validation of the settings, resolution of toggles, behavior of the tools | Not needed |
| Plan checks | `tests/plan` | The plan does not contain changes that must be stopped | Needed to create the plan |
| Plans of the combinations | `tests/combinations` | Every stack can be planned with every combination that the platform settings allow | Not needed |
| Live specs | `tests/spec` | Azure after deployment meets the specification | Needed (read) |
| Browser end-to-end tests | `tests/e2e` | The portal can be used through its screens, as a user would | Not needed with the sample data. Needed (read) when checking the deployed portal |
| Evaluation of the agents | `tests/agents` | The agents' answers meet the criteria of each question ([ADR-0036](ADR-0036-agents-on-foundry-projects.en.md)) | Needed (the real models) |

- In each phase, the live specs are written first. Passing them in the live environment is a condition for completing the phase.
- Live specs do not use Terraform state or outputs; they read Azure Resource Manager directly.
- A deny by policy is checked by an actual deny of a deployment that violates it.
- Each test is marked with the ID of the requirement it covers, with `@pytest.mark.req`.
- Unit tests are written so that they pass whichever profile is chosen in the platform settings
  (`config/settings.yaml`). A test sets the toggles it assumes by itself. CI switches to the profiles that are not
  chosen and runs the unit tests once more (`ci.yaml`). This keeps a pull request that changes the profile from
  failing the tests and becoming impossible to merge.
- Tests do not depend on the settings that change in operation (the platform settings, the landing zone
  definitions and the team definitions; portal requests rewrite all of them). This keeps the pull request of
  a request that changes a budget or the frequency of notifications, or that decommissions or removes a
  landing zone, from failing the tests and becoming impossible to merge. The tests of the portal (unit tests
  and tests through the screen) run on a configuration where these are replaced with those of the sample
  (`alzportal.demo_config.sample_repo`). Other tests place the definitions they need themselves. The settings of
  the repository themselves are checked by the validation of the configuration (`alzkit validate`).
- There are no Terraform mock tests that check the contents of a plan (there were at first, but they were
  dropped). Stacks are checked by the static checks (`uv run alzkit terraform check`: formatting, `validate`,
  TFLint) and the plan checks. That the module that reads the settings (`modules/config`) produces the same
  values as Python is checked by a unit test (`tests/unit/test_terraform_parity.py`) that runs Terraform.
- Mock providers (`mock_provider` of `terraform test`) are used only to check that a plan can be made with
  every combination that can be chosen (the plans of the combinations). For each thing the platform settings
  allow (the pairs and the number of regions, the profiles, each toggle changed one at a time, the smallest
  and the largest address space), the test rewrites the sample settings, runs the validation, and plans the
  stacks from an empty state. The test answers, with samples, the values that are read from Azure and
  Entra ID. A combination that the validation refuses is skipped, after checking that a reason is given.
  CI runs these only for changes that can change a plan (stacks, modules, schemas, the code that reads the
  settings), and not for the pull requests of requests.

## Reasons

- Reading without going through Terraform finds both mistakes in Terraform and changes made outside Terraform.
- The tools and the portal are written in Python, so the tests can use the same language, with the same clients and data structures ([ADR-0008](ADR-0008-python.en.md)).
- Existing tools for testing live environments are not adopted. awspec is only for AWS. InSpec supports Azure, but is distributed under the Chef license agreement.

## Consequences

- Live specs run only in CI, where there are credentials for Azure. Locally, only collection and syntax checks can be done.
- Tests that check a deny try to deploy to the live environment. They use a dedicated resource group, and include the cleanup in the test.
- Tests of disabled parts are skipped. On `free`, specifications that assume a part exists cannot be checked.
- The plans of the combinations cannot check the policy stacks (the alz provider reads the built-in
  definitions from Azure), the checks azapi makes on a request body, or what Azure refuses at apply (services
  that are not offered, overlapping addresses and so on). Real plans and real runs check these. This is why
  only the region pairs that passed a real run can be chosen (`alzkit.config.VERIFIED_REGIONS`).
