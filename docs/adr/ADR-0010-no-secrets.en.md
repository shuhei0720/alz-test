---
id: ADR-0010
title: Authenticate with managed identities and OIDC, and keep no secrets
status: approved
updated: 2026-12-17
source_hash: "511648aed4e5"
---

# ADR-0010: Authenticate with managed identities and OIDC, and keep no secrets

## Context

Secrets and certificates leak, expire, and need rotation. In a public repository, committing one by mistake also does more damage.

## Decision

| Path | Method |
|:--|:--|
| GitHub Actions → Azure | User-assigned managed identity, federated with GitHub OIDC |
| Between Azure resources | Managed identity |
| User → portal | One Entra ID app registration. No client secret is set; only the ID token is received |
| GitHub Actions → portal API | Entra ID token obtained with OIDC |

The initial setup uses the same methods. The only thing people do is "seeding".

1. Create the first managed identities (`plan`, `bootstrap`, `directory`).
2. Add to those identities a federation for the GitHub environments of this repository.
3. Assign to those identities the roles that the initial setup needs.

The storage for the state and the portal's app registration are also created by seeding.
Everything after that (the place for each stack's state, the other identities, role assignments) is applied by the pipeline as the `bootstrap` stack.

## Reasons

- If no secret is stored, nothing can leak or expire.
- If the initial setup is done by the pipeline, the steps are recorded and can be repeated. The time a person works with Owner rights is kept to a minimum.

## Consequences

- Seeding is done once by hand, by a person who can create role assignments at the top of the tenant. The pipeline cannot do this,
  because the one who grants rights must have rights first.
- Besides Azure roles, seeding grants two more rights:
  a billing role to create new subscriptions, and a Microsoft Graph permission to create app registrations.
  Both are separate from Azure role assignments, and each is granted by its own administrator.
- User sign-in needs an app registration. A managed identity cannot replace it.
- There is one exception: the key of the GitHub App that the portal uses to turn requests into pull requests ([ADR-0009](ADR-0009-portal-requests-become-pull-requests.en.md)).
- The GitHub settings (environments, approvers, branch protection) are made by a repository administrator. A workflow token cannot set them.
