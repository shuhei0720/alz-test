---
id: ADR-0025
title: One repository corresponds to one platform. To deploy to another environment, copy it from the template
status: approved
updated: 2026-12-29
source_hash: "278974646da0"
---

# ADR-0025: One repository corresponds to one platform. To deploy to another environment, copy it from the template

## Context

This repository is public. We want other people to be able to deploy the same platform to their own environment (whether the billing type is MCA or EA).
We want each platform administrator to have their own platform (project), choose which parts are present and their SKUs, and complete all operations in the portal.

Deploying the platform needs permissions close to the top of the tenant (management groups, policies, role assignments).
We have to decide whose property those permissions are given to.

## Decision

- One project corresponds to one repository, one platform in one tenant, and one portal.
- When other people use it, they create their own repository from the template and do the initial setup once in their own tenant
  (revised in [ADR-0051](ADR-0051-setup-from-the-introduction-page.en.md); at first, they were to fork it).
  The initial setup creates the identities for the pipeline and the place for state in their tenant. The pipeline creates the portal after that.
- Operations after the initial setup are done in the portal. The platform settings (regions, which parts are present and their SKUs,
  notification recipients, budgets and so on) are chosen in portal forms and become a pull request as a change to `config/`.
- Values specific to an environment are kept only in `config/`. They are not written in code, workflows or documents.
- Which parts are present and their SKUs are chosen with toggles. `free` and `production` are sample sets of those values,
  and you can add your own set (`config/profiles/<name>.yaml`).
- Creating new subscriptions in vending accepts billing scopes of both MCA and EA.
  It is also possible to use only existing subscriptions.

## Reasons

- The deployment identities trust only the GitHub Actions of one repository ([ADR-0010](ADR-0010-no-secrets.en.md)).
  It is safe to give those permissions only to a repository you manage yourself.
- We do not take the form where one portal also handles other people's tenants.
  - The owner of the portal and the repository would be able to change everyone's tenant.
  - The authentication and state of each tenant would be held in one place.
  - Settings, state, identities, workflows and tests would all need to distinguish "which project". This goes against the simplicity rule (NFR-MNT-04).
- The portal scales down to 0 when there is no access (NFR-CST-05). Running one per project does not increase fixed costs.

## Consequences

- The very first initial setup is done outside the portal (a person with permissions at the top of the tenant does it
  in the screens of the introduction page, or with a command).
  It is the operation that hands over the permissions to create the portal, so it cannot be done from the portal.
- Fixes to the template are taken in from the screens of the introduction page, as a pull request in your own repository
  ([ADR-0052](ADR-0052-template-updates-with-a-throwaway-app.en.md)).
  `config/` is changed by both the template and your own repository, so it can conflict when items are added.
- It has not been verified in an EA environment. Only the verification tenant (MCA) can be used for checks.
- A tenant cannot have two or more platforms (technically they could sit side by side by changing `root_id`, the name of the top management group,
  but settings that exist only once per tenant, such as the default placement, would conflict).
