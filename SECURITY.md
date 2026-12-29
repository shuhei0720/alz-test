# Security policy

[日本語](SECURITY.ja.md)

## Supported versions

Only the latest commit on `main` is supported. There are no release branches; fixes land on `main`
and reach a deployment through the pipeline (see [OPS-002](docs/operations/OPS-002-landing-zone-lifecycle.en.md)).

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately through GitHub:
[Security → Report a vulnerability](https://github.com/shuhei0720/alz-platform/security/advisories/new).
Include what is affected (file, stack, workflow, or portal page), how to reproduce it, and the impact you expect.

You can expect a first answer within 7 days. If the report is confirmed, the fix is made in a private
fork of the advisory, merged to `main`, and the advisory is published with credit to you (unless you
prefer otherwise).

## Scope

In scope:

- Terraform stacks and modules (`stacks/`, `modules/`, `lib/`), and the identities and permissions they grant
- GitHub Actions workflows (`.github/`), including what a pull request from a fork can reach
- The self-service portal (`src/alzportal/`, `portal/`): sign-in, authorization, request handling, agents
- The tooling in `src/alzkit/`, and the initial setup (`src/alzsetup/`, `portal/site/`)

Out of scope:

- Findings that need an already compromised Azure tenant owner or repository administrator
- The values in `config/` (tenant and subscription IDs are public on purpose, see
  [ADR-0001](docs/adr/ADR-0001-public-repository.en.md))
- Vulnerabilities in Azure, GitHub, or third-party packages themselves — report those to their owners.
  Dependency updates are tracked by Dependabot.

## Design principles that limit impact

- No secrets are stored: Azure is reached with managed identities and GitHub OIDC
  ([ADR-0010](docs/adr/ADR-0010-no-secrets.en.md)).
- Identities that can change Azure only trust jobs that run the content of `main`
  ([ADR-0034](docs/adr/ADR-0034-apply-identities-trust-only-main.en.md)).
- The portal never changes the platform or landing zones directly; every change becomes a pull request
  ([ADR-0009](docs/adr/ADR-0009-portal-requests-become-pull-requests.en.md)). The only things it does itself
  are adding and removing team members and creating approved accounts in Entra ID.
