---
id: ADR-0001
title: Make the repository public
status: approved
updated: 2026-12-17
source_hash: "687d5a00975f"
---

# ADR-0001: Make the repository public

## Context

To keep apply from running without a person's approval, we need GitHub's "required reviewers" for environments
and branch protection. On the free plan, both are enforced only in public repositories.

## Decision

Make the repository public.

## Reasons

- Approvals and branch protection actually take effect, at no extra cost.
- The environment is for verification, so nothing is lost for the business if someone sees the settings.

## Consequences

- Anyone can read the subscription IDs, addresses, firewall rules and plan logs.
  Values that should be secret are not put in the configuration. Authentication uses no secrets, so there are no
  credentials to leak ([ADR-0010](ADR-0010-no-secrets.en.md)).
- The requester's name, reason and the text of questions are not put in the repository
  ([ADR-0009](ADR-0009-portal-requests-become-pull-requests.en.md)).
- Pull requests from forks arrive. Pull requests from forks get no Azure credentials, and no plan runs for them.
- Self-hosted runners are not used. GitHub does not recommend them for public repositories.
  Because of this, the pipeline cannot reach private resources. The state storage is used through its public
  endpoint with Entra authentication.
