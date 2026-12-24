---
id: ADR-0019
title: Check the whole path from request to use with mock users and a sample app
status: approved
updated: 2026-12-20
source_hash: "8aa79baa22a2"
---

# ADR-0019: Check the whole path from request to use with mock users and a sample app

## Context

The platform and the portal only become valuable when real users make requests and run workloads.
If we check only with platform administrator permissions, we cannot notice problems that happen with user permissions (cannot see, cannot request, denied).

At first, we planned to create an account for a person playing the user and operate with its permissions. However, changing Azure with a person's account
needs multifactor authentication (mandatory multifactor authentication for Azure management operations). It cannot be automated with a password alone,
and we also want to avoid holding a password at all ([ADR-0010](ADR-0010-no-secrets.en.md)).

## Decision

- The mock user is a team app ([ADR-0038](ADR-0038-teams-in-entra.en.md)). The app `web` of the team for the sales portal (mock)
  gets a federated credential that trusts the GitHub Actions environment `sample-sales-portal` of this repository,
  and the landing zone definition gives that app a role with `application` in `access`. There is no secret and no password.
  This is the same shape as a user deploying from their own repository with their own app.
- The portal screens as a person sees them (what is visible, requests, permission decisions) are checked by screen tests of the portal with sample data (in the role of a person) and of the deployed portal
  (the reader CI identity) (NFR-TST-07).
- The sample app is put in `samples/`. It is not part of the platform; it is treated as code that the user owns, and
  it is deployed to the vended subscription with the permissions of the team app (`.github/workflows/samples.yaml`).
  It is written in Bicep and the Azure CLI, to match the tools that users use.
- The first sample is an internal one in corp (one virtual machine, and storage used only through a private endpoint).
  Inside the virtual machine, it checks name resolution, reading and writing data with a managed identity, and that it cannot freely reach the internet.
  This sample itself produces recommendations and noncompliance (virtual machine backup, updates, and so on).
- An internet-facing sample (online) needs vending of a new subscription, so it is done together with that check.
- The scenario to check (request, vending, deployment, checking costs and compliance, exemptions, decommissioning) and the results are recorded in a document.

## Reasons

- To find problems that only show up when operating with user permissions for real.
- A person's account cannot be automated because of multifactor authentication. With a team app, we can check repeatedly within the same permissions as a user.
- The screens for costs, recommendations, and noncompliance cannot be checked without real resources.

## Consequences

- The sample app costs money. It uses the smallest SKUs and is deleted when the check is done (the virtual machine costs about JPY 13 per hour).
- Problems that happen only with a person's account (multifactor authentication registration, Conditional Access) are not found by this check.
