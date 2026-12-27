# alz-platform

[![CI](https://github.com/shuhei0720/alz-platform/actions/workflows/ci.yaml/badge.svg)](https://github.com/shuhei0720/alz-platform/actions/workflows/ci.yaml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

English | [日本語](README.ja.md)

An Azure landing zone — management groups, policies, shared network and log platform — built and run
with Terraform, together with a self-service portal through which people in the organization start
using Azure on their own.

The environment is used for learning and verification, so the landing zone is created and destroyed
many times. The self-service portal and the base of the pipeline (state, CI identities) are kept
outside the landing zone as a permanent control plane, and the landing zone is deployed and destroyed
from the administrator pages of the portal.

What the portal does is shown with real screen recordings on the
[introduction page](https://shuhei0720.github.io/alz-platform/). The recordings were taken with sample data (fictional people and companies).

<p>
  <img src="portal/public/media/consult.en.gif" width="49%" alt="Configuration advice: describe what you want to build, and an agent proposes a configuration and a monthly estimate">
  <img src="portal/public/media/request.en.gif" width="49%" alt="Request and approval: a user requests, a platform administrator approves, and the pipeline applies it to Azure">
</p>

## Getting started

Create the portal in your own tenant. No local tools are needed.

**Open the [introduction page](https://shuhei0720.github.io/alz-platform/) and press "Get started".** It also works on a phone.

1. Create your own repository and connect it.
2. Sign in to Azure by entering the code on the page in a Microsoft page.
3. Choose the settings and press "Run" (about 10 minutes of screens so far, then about an hour of automated work).
4. Your portal is ready. Choose the composition of the platform (`free` or `production`) and press "Deploy the platform".
   Everything after that is done in the portal.

![The setup screens: connect GitHub, sign in, choose the settings and run, and the portal is created](portal/public/media/setup.en.gif)

You need a Global Administrator account, four subscriptions and a GitHub account.
Up to the portal, it costs a few dollars a month (see [Configuration](#configuration) for the cost after deploying the platform).
To stop using it, destroy the platform in the portal, then delete the rest with "Setup" in GitHub Actions.
The details are in the [initial setup procedure](docs/operations/OPS-001-initial-setup.en.md).

## Highlights

- **Terraform with official providers only**: `azapi`, `alz`, `msgraph` and `fabric` from Microsoft, and `databricks` from Databricks. No third-party modules.
- **Two profiles**: `free` leaves out the costly parts but keeps every no-cost setting (policy
  enforcement included) the same as `production`. Each part can also be switched on its own.
- **Canary first**: changes to the management group hierarchy and to policies are applied to a canary
  hierarchy and pass its live specs before they reach production.
- **No secrets**: Azure is reached with managed identities and GitHub OIDC; identities that can change
  Azure only trust jobs that run the content of `main`.
- **Self-service portal**: requests become pull requests, approvals merge them, the pipeline applies
  them. Ledgers, cost/security/compliance dashboards, IP address management, notifications, and three
  agents (configuration advice, questions, administrator investigation).
- **Tested at every layer**: unit tests, checks on Terraform plans, live specs against Azure, browser
  end-to-end tests of the portal, and evaluations of the agents.

## Status

**Phases 0 to 7 are done. Both the `free` and the `production` configurations were deployed to a live
tenant and verified. The environment normally runs on `free`.**

| Phase | Content | Status |
|:--|:--|:--|
| 0 | Repository skeleton, configuration and schemas, validation tool, test framework, static CI, document framework | Done |
| 1 | Control plane base (seeding, CI identities, pipeline that plans and applies stacks) | Done |
| 2 | Management groups, policies, workflow that deploys and destroys the whole landing zone | Done (deploy, re-run without changes, destroy, and redeploy after destroy verified live) |
| 3 | Log platform, security (Defender for Cloud) | Done (`free` and `production` verified live) |
| 4 | Network | Done (`free` and `production` verified live) |
| 5 | Subscription vending | Done (vending to existing subscriptions verified live: create, change, decommission, cancel. Creating new subscriptions not verified because of an account limit) |
| 6 | Self-service portal, user guides, introduction page, course for platform administrators | Done (the GitHub App was created and installed from the portal's setup page. Pressing "Deploy the platform" in the portal started the pipeline through the GitHub App, and the run passed on the first attempt in the live environment (2026-12-21). Requests were also submitted and approved in the portal: the GitHub App created and merged the PR, and the vending pipeline applied it (a request to vend and grow a VNet, 2026-12-21). Destroying has not been started from the button yet. The pipelines after the start were verified with the same start the portal sends. [Section 13 of the portal detailed design](docs/design/DES-007-portal.en.md)) |
| 7 | End-to-end check with mock users and a sample app, overall review | Done |
| 8 | Initial setup from the introduction page, and removing everything ([ADR-0051](docs/adr/ADR-0051-setup-from-the-introduction-page.en.md)) | Built. The end-to-end check in a live environment is next |

- Switching configurations: `free` → `production` → `free` was verified live on 2026-12-20
  ([ADR-0047](docs/adr/ADR-0047-detach-before-removal.en.md)).
- Destroying and rebuilding the whole landing zone: on the `free` configuration, a destroy in one run, then a deploy
  in one run 40 minutes later, was verified live on 2026-12-20 (both with the same start the portal sends).
  Destroying while on `production` was not verified because of its cost (switch back to `free` first,
  and only verified steps remain).

## Documents

Requirements, design and the reasons behind decisions are in [docs/](docs/README.en.md). The documents
are written in Japanese, and each has an English version next to it (`*.en.md`); a translation that fell
behind its Japanese source is marked in the portal and reported every week (see
[CONTRIBUTING.md](CONTRIBUTING.md#documents)). Start with these five:

- [Requirements](docs/requirements/REQ-001-requirements.en.md)
- [Architecture](docs/design/DES-001-architecture.en.md)
- [Initial setup](docs/operations/OPS-001-initial-setup.en.md)
- [Deploying and destroying the landing zone](docs/operations/OPS-002-landing-zone-lifecycle.en.md)
- [Operations design (what runs automatically, and what is left to people)](docs/operations/OPS-003-operations.en.md)

## Repository layout

What each directory holds is described in
[chapter 2 of the architecture document](docs/design/DES-001-architecture.en.md).

| Directory | Content |
|:--|:--|
| `stacks/` | Terraform root modules, one per trust boundary (state and identity) |
| `modules/` | Shared Terraform modules |
| `lib/` | Azure Landing Zones library overrides and custom policies |
| `config/` | Input for the whole platform, and one file per landing zone or team |
| `schemas/` | JSON schemas for the configuration |
| `src/alzkit/` | Python tooling: seeding, validation, CI helpers, documents |
| `src/alzportal/`, `portal/` | The self-service portal: API (FastAPI) and screens (React). Also the introduction page and the setup screens (`portal/site/`) |
| `src/alzsetup/` | The work of the initial setup. It runs in GitHub Actions of the user's repository |
| `tests/` | Unit tests, plan checks, live specs, end-to-end tests, agent evaluations |
| `docs/` | Requirements, design, ADRs, operations, user guides |

## Configuration

Input for the whole platform is written in two files. The repository is public, so the IDs and
addresses written there can be read by anyone.

| File | What to write | How to change it |
|:--|:--|:--|
| `config/platform.yaml` | Tenant, platform and control plane subscriptions, repository, whether new subscriptions can be created | The initial setup screens. Later, a pull request, then seed again |
| `config/settings.yaml` | Regions and address spaces, address reservations, budgets, contacts, notifications, common tags, the platform configuration (profile and toggles) | A request in the portal (a pull request also works) |

There are two profiles. They differ only in the parts that cost money; no-cost settings such as policy
enforcement are the same. After choosing one, each part and SKU can be changed one by one (portal:
**Administration → Change the platform configuration**). The differences per part are in
[chapter 3 of the architecture document](docs/design/DES-001-architecture.en.md).

| Profile | Content | Monthly estimate (list prices, December 2026) |
|:--|:--|:--|
| `free` | Leaves out the costly parts (Azure Firewall, gateways, Bastion, and so on) | About USD 65–75, plus about USD 5 per landing zone (about USD 20 with a virtual network) |
| `production` | All parts | About USD 7,800, plus log ingestion |

## Checks and tests

You need [uv](https://docs.astral.sh/uv/), Terraform 1.17 or later, and
[TFLint](https://github.com/terraform-linters/tflint) (without it, that check is skipped).

```bash
uv sync
```

```bash
uv run ruff format --check . && uv run ruff check .
```

```bash
uv run alzkit validate --strict
```

```bash
uv run alzkit docs check
```

```bash
uv run pytest
```

```bash
uv run alzkit terraform check
```

```bash
uv run pytest tests/combinations
```

The last command plans every combination that the platform settings allow (no connection to Azure; it takes
a few minutes).

CI (`.github/workflows/ci.yaml`) runs the same commands, plus checks on the workflows themselves
(actionlint, zizmor).

Compare the pinned versions (Azure APIs, ALZ library, Terraform, uv, TFLint) with the latest, and
rewrite them if they differ:

```bash
uv run alzkit versions check
```

```bash
uv run alzkit versions update
```

Commands that connect to Azure:

```bash
uv run alzkit seed plan
```

```bash
uv run pytest tests/plan --plan-json tfplan.json --stack bootstrap
```

```bash
uv run pytest tests/spec --live
```

- `validate --strict` fails while placeholder values (`00000000-...` IDs, `example.invalid` addresses) remain.
- `seed plan` shows, read-only, what the initial setup (seeding) would create or change.
- `tests/plan` checks the output of `terraform show -json`. The pipeline runs it on every plan.
- `tests/spec --live` connects read-only to the configured tenant. Without `--live`, it does not connect.
  The after-destroy checks (`test_destroyed.py`) run only with `--after-destroy`.

## Portal

The self-service portal is an API (`src/alzportal/`, Python) and screens (`portal/`, React).
The design is in the [portal design document](docs/design/DES-007-portal.en.md).

It runs locally with sample data, without Azure or GitHub. You need Node.js 26.

```bash
(cd portal && npm ci && npm run build)
```

```bash
uv run alzportal --demo
```

Open <http://127.0.0.1:8000>. The bar at the top switches who is looking (a user, a platform
administrator, and so on) and the platform state.

To work on the screens, keep the API running and start the screens in development mode
(<http://127.0.0.1:5173>):

```bash
(cd portal && npm run dev)
```

Checks and browser end-to-end tests:

```bash
(cd portal && npm run check)
```

```bash
uv run --group e2e playwright install chromium
```

```bash
uv run --group e2e pytest tests/e2e
```

The API unit tests (`tests/unit/portal/`) are part of `uv run pytest`. The pipeline
(`.github/workflows/portal.yaml`) runs the same commands for every pull request. On a merge to `main`
it builds a release with the checked screens, deploys it to Azure Container Apps, and checks the
deployed portal the same way. No container image is built
([ADR-0032](docs/adr/ADR-0032-portal-release-without-registry.en.md)).

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). How the repository is kept up to date is in
[MAINTAINING.md](MAINTAINING.md). Report security problems privately as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
