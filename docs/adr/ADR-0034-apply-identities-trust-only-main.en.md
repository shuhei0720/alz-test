---
id: ADR-0034
title: Identities that make changes trust only apply jobs that run the content of main
status: approved
updated: 2026-12-18
source_hash: "fa7ad2217928"
---

# ADR-0034: Identities that make changes trust only apply jobs that run the content of main

## Context

The CI identities trust GitHub Actions OIDC tokens ([ADR-0010](ADR-0010-no-secrets.en.md)).
Until now, the only trust condition was "a job of this repository that runs in the environment of the same name".
A GitHub environment can be claimed by a workflow on any branch. This made the following possible.

- A person who can write to the repository uses an identity that makes changes, with code or a workflow placed on a branch.
- If the portal (GitHub App) is taken over, an attacker places code on a branch, starts a workflow, and
  uses an identity that makes changes. The App cannot change workflow files, but it can change the code that the workflows run
  (Terraform, `alzkit`, `.github/actions/`). Even if a condition checking for `main` is written inside the workflow,
  it can be bypassed by creating a branch from a commit from before that condition existed.

The identities that make changes have permissions that reach across the whole tenant. Code that has not gone through `main` must not be allowed to use them.

## Decision

- The trust of the identities that make changes (all except `plan`) is narrowed to tokens where all three of the following match exactly.

  | Token claim | Value | What it narrows |
  |:--|:--|:--|
  | `sub` | `repo:<owner>@<owner ID>/<repository>@<repository ID>:environment:<identity name>` | The repository and the GitHub environment |
  | `repository_id` | The repository ID | Another repository that took over the name |
  | `job_workflow_ref` | `<owner>/<repository>/.github/workflows/terraform.yaml@refs/heads/main` | That the job belongs to the apply workflow on `main` |

- The conditions are written as Entra ID "flexible federated identity credentials" (`claimsMatchingExpression`).
  Entra ID makes the decision; it relies neither on GitHub settings nor on how the workflows are written.
- The expressions do not use wildcards (`matches` with `*` or `?`). With `*`, the condition can be bypassed with a branch
  named like `x@refs/heads/main`.
- The read-only identity (`plan`) trusts only the environment, as before. It is used for the plan of a PR.
- The only jobs that use an identity that makes changes are the apply job of `terraform.yaml` and the jobs in which
  the side that uses a part lets go (`detach-policy` with governance, `detach-landing-zones` with vending;
  [ADR-0047](ADR-0047-detach-before-removal.en.md)) (checked by `tests/unit/test_ci.py`).
- However, the portal identity (`portal`) alone also trusts the evaluation job (`evaluate`) of `agents.yaml` on `main`.
  A second credential (`github-agents`) has the same conditions, except that `job_workflow_ref` is `<owner>/<repository>/.github/workflows/agents.yaml@refs/heads/main`.
  This is to evaluate the agents with the real models before release and once a week
  ([ADR-0036](ADR-0036-agents-on-foundry-projects.en.md)). The evaluation uses only permissions the portal identity already has
  (model deployments, Foundry agents, the release package container); no permissions are added.
- `main` itself is protected by a repository ruleset (requiring a PR and passing the `Static checks` check).
  The ruleset is put in `.github/rulesets/main.json`, and a repository administrator imports it once.
  The portal checks whether the ruleset exists and shows it on the "Administration" screen.

## Reasons

- The protection comes in through code, from the very first run. Another way is to set "deployment branches" on the GitHub environments, but
  a person sets it for each environment, and every time an environment is added it can be forgotten. An environment is created without protection on its first run.
- It can be checked in the live environment. Using an identity without any permissions, we checked that an exchange from a branch that matches the expression succeeds, and that
  an exchange from a branch for an identity that trusts only `main` is refused with `AADSTS7002131`.
  A live spec (`tests/spec/test_bootstrap.py`) checks the trust of all identities every day.

## Consequences

- Flexible federated identity credentials are in preview (API version `2025-05-31-preview`).
  Trust written with expressions cannot be seen from the stable API (it does not appear in the list). The live spec counts with the preview version.
  If the offering changes, the pipeline will not be able to sign in (it does not fail open).
  In that case, redo the seeding, or switch to setting "deployment branches" on the GitHub environments.
- The read-only identity (`plan`) can also be used by code placed on a branch or in a PR. What it can read is the Azure configuration and
  the Terraform state (no secrets are put in it; [ADR-0010](ADR-0010-no-secrets.en.md)). It is not passed to PRs from forks or from Dependabot.
- The ruleset for `main` cannot be set from the code of this repository. Without it, commits can be pushed directly to `main`.
  For a private repository, using rulesets needs a paid GitHub plan.
- The name of the default branch is fixed to `main`.
