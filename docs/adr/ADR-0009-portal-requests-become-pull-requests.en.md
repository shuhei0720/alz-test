---
id: ADR-0009
title: The portal turns requests into PRs and does not change Azure directly
status: approved
updated: 2026-12-29
source_hash: "bd55e08dde66"
---

# ADR-0009: The portal turns requests into PRs and does not change Azure directly

## Context

The self-service portal can be used from the internet.
If the portal had permissions to change Azure, a defect in the portal would lead directly to changes to the platform.
There would also be two paths for changes, through the portal and through the repository, and the configuration and the live environment would drift apart.

## Decision

- The portal has no permissions to change the Azure resources of the platform and the vendings. In Azure, it has only read access and the permissions
  it needs to work (storing records, signing, starting the scheduled notifications, sending email, using the agents). In Entra ID, it directly does only two things:
  adding and removing team members, and creating approved accounts ([ADR-0038](ADR-0038-teams-in-entra.en.md)).
- A request becomes a PR as a change to configuration files. Checks, approval by a platform administrator, and apply go through the same path as a PR made by hand.
- The portal creates the PR. As a GitHub App, it creates branches, commits, and PRs.
- A platform administrator approves in the portal. On approval, the portal merges the PR. On rejection, it closes the PR.
- For changes the portal was involved in (it created the PR, pushed, or started the checks), CI fails if the change touches anything other than the landing zone definitions (`config/landing-zones/`),
  the team definitions (`config/teams/`), and the settings changed in operation (`config/settings.yaml`). This check is written directly in the workflow file.
  The GitHub App is not given permission to change workflow files.
- The key is kept in Key Vault in a form that cannot be exported, and the portal asks for signatures with its managed identity.
- The requester's name, reasons, and the text of questions are kept in the portal's database. A PR shows only the request number and the technical diff.

## Reasons

- There is a single path for changes. Every change goes through checks, plan, approval, and live specs.
- A request becomes a PR right when it is submitted (FR-PRT-09).
- Platform administrators can handle the content of a request, the plan result, and the approval on one screen of the portal (FR-PRT-26).

At first, the portal was going to send only a signal to GitHub, and GitHub Actions would create the PR. We changed this for the following reasons.

- A PR that GitHub Actions creates with its own token does not start the check workflows. Starting them would need the key of another App after all.
- To complete approval in the portal, the portal must be able to merge the PR.
  Even with signal-only permissions, we would still be trusting the portal, which is the entry point for approvals.
- There are fewer parts. No signal workflow, no API to pick up requests, and no scheduled run to catch missed ones are needed.

## Consequences

- One GitHub App key remains (an exception to [ADR-0010](ADR-0010-no-secrets.en.md)).
- If the portal is taken over, changes to the landing zone definitions (`config/landing-zones/`), the team definitions (`config/teams/`), and
  the settings changed in operation (`config/settings.yaml`) can be made into PRs and merged. The pipeline applies them.
  What can be done is limited to what these three can express (adding and changing vending, adding and changing teams and app registrations, notification recipients, budgets,
  the secondary region, address reservations, common tags, the profile and the toggles of parts, the common firewall rules,
  platform-wide exemptions, the settings of the agents and the AI models, and so on). App registrations cannot have secrets and are not given API permissions
  (consent is given by a platform administrator in the Microsoft Entra admin center).
  Code, workflows, and the other files under `config/` (including the tenant, subscriptions, trusted repositories, the contents of the profiles,
  and the definitions of CI identities and roles) cannot be changed (NFR-SEC-05). Which profile is used and the toggles of parts were moved to
  `config/settings.yaml` in [ADR-0035](ADR-0035-toggles-can-be-changed-one-by-one.en.md). Deletion of protected resources is stopped by the plan checks (NFR-OPS-03).
- At first, the whole of `config/` could be changed. `config/` also holds the definitions of CI identities and roles, so
  we narrowed it to the landing zone definitions only. When we built the feature that changes the platform configuration from the portal (FR-PRT-27), we split the input for the whole platform
  into two files and added only the one changed in operation (`config/settings.yaml`). We do not decide this per item
  (CI would then have to read the content of the change to decide).
- Deploying and destroying the platform are features of the portal, so a portal that has been taken over can start them too.
  Only the content of `main` can be started. Code placed on a branch cannot use the identities that make changes
  ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).
- To defend this one layer deeper, set required reviewers on the GitHub environment. Then one more human approval in GitHub comes before apply.
- On `main`, set branch protection that requires a PR and passing checks. Without it, changes can be made without going through the checks above.
  A person sets this once in the repository settings ([OPS-001](../operations/OPS-001-initial-setup.en.md)).
- A person checks the creation of the GitHub App once on the GitHub screens.
