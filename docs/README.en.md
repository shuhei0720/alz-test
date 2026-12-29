# Documents

The requirements, design and operations procedures of the platform, and the guides for users, are managed here.
The same content can also be read in the self-service portal ("Documents" and "Course").

## List of documents

<!-- generated:index:start -->
| ID | Title | Status | Updated |
|:--|:--|:--|:--|
| ADR-0001 | [Make the repository public](adr/ADR-0001-public-repository.en.md) | Approved | 2026-12-17 |
| ADR-0002 | [Use only the azapi provider for Terraform](adr/ADR-0002-azapi-only.en.md) | Approved | 2026-12-19 |
| ADR-0003 | [Separate stacks, state and identities by trust boundary](adr/ADR-0003-stacks-and-identities.en.md) | Approved | 2026-12-29 |
| ADR-0004 | [Input is written in YAML, and costly parts are switched with profiles](adr/ADR-0004-yaml-and-profiles.en.md) | Approved | 2026-12-29 |
| ADR-0005 | [Manage the network with Azure Virtual Network Manager](adr/ADR-0005-network-manager.en.md) | Approved | 2026-12-19 |
| ADR-0006 | [Enable fallback to the internet for Private DNS](adr/ADR-0006-dns-internet-fallback.en.md) | Approved | 2026-12-29 |
| ADR-0007 | [Tests are written with pytest, and live specs are written first](adr/ADR-0007-testing.en.md) | Approved | 2026-12-29 |
| ADR-0008 | [Write code other than Terraform in Python](adr/ADR-0008-python.en.md) | Approved | 2026-12-29 |
| ADR-0009 | [The portal turns requests into PRs and does not change Azure directly](adr/ADR-0009-portal-requests-become-pull-requests.en.md) | Approved | 2026-12-29 |
| ADR-0010 | [Authenticate with managed identities and OIDC, and keep no secrets](adr/ADR-0010-no-secrets.en.md) | Approved | 2026-12-17 |
| ADR-0011 | [Enforce what agents can read with Azure permissions and filtering in the portal](adr/ADR-0011-agent-read-scope.en.md) | Approved | 2026-12-19 |
| ADR-0012 | [Place AI workloads in the existing management group hierarchy](adr/ADR-0012-ai-workloads.en.md) | Approved | 2026-12-29 |
| ADR-0013 | [Keep documents in the repository and show them in the portal](adr/ADR-0013-documentation.en.md) | Approved | 2026-12-29 |
| ADR-0014 | [Keep the always-on part outside the platform, so that the platform can be created and destroyed](adr/ADR-0014-control-plane-outside-landing-zone.en.md) | Approved | 2026-12-29 |
| ADR-0015 | [Allocate the platform cost in proportion to each user's cost](adr/ADR-0015-platform-cost-allocation.en.md) | Approved | 2026-12-29 |
| ADR-0016 | [Terraform sets the Defender for Cloud plans and notification contacts, and exemptions are managed with requests and pull requests](adr/ADR-0016-defender-for-cloud.en.md) | Approved | 2026-12-29 |
| ADR-0017 | [The portal builds the cost and compliance dashboards and the scheduled notifications by reading Azure](adr/ADR-0017-dashboards-and-notifications.en.md) | Approved | 2026-12-29 |
| ADR-0018 | [Choose the cheaper method when it meets the same requirements](adr/ADR-0018-cost-efficiency.en.md) | Approved | 2026-12-29 |
| ADR-0019 | [Check the whole path from request to use with mock users and a sample app](adr/ADR-0019-mock-users-and-sample-apps.en.md) | Approved | 2026-12-29 |
| ADR-0020 | [The architecture diagram is drawn every time from the live environment and the run status](adr/ADR-0020-live-architecture-diagram.en.md) | Approved | 2026-12-18 |
| ADR-0021 | [Build the management group hierarchy with the bootstrap identity, and let governance handle only policies](adr/ADR-0021-hierarchy-is-built-by-bootstrap.en.md) | Approved | 2026-12-23 |
| ADR-0022 | [The state storage is protected from deletion by a policy, not a delete lock](adr/ADR-0022-state-storage-protected-by-policy.en.md) | Approved | 2026-12-18 |
| ADR-0023 | [Each stack declares and registers its resource providers](adr/ADR-0023-resource-providers-declared-per-stack.en.md) | Approved | 2026-12-20 |
| ADR-0024 | [Deploy policies after the platform resources, and destroy them first](adr/ADR-0024-policy-after-platform-resources.en.md) | Approved | 2026-12-20 |
| ADR-0025 | [One repository corresponds to one platform. To deploy to another environment, copy it from the template](adr/ADR-0025-one-repository-per-platform.en.md) | Approved | 2026-12-29 |
| ADR-0026 | [Vending runs one stack, once for each landing zone](adr/ADR-0026-one-run-per-landing-zone.en.md) | Approved | 2026-12-29 |
| ADR-0027 | [Platform changes go through the canary hierarchy before they reach production](adr/ADR-0027-canary-first.en.md) | Approved | 2026-12-29 |
| ADR-0028 | [Split the pipeline in two by who makes the change](adr/ADR-0028-pipelines-by-who-changes.en.md) | Approved | 2026-12-29 |
| ADR-0029 | [Terraform places the per-subscription settings, instead of policy remediation](adr/ADR-0029-subscription-settings-by-terraform.en.md) | Approved | 2026-12-20 |
| ADR-0030 | [Enforce the service guardrails in both profiles](adr/ADR-0030-service-guardrails.en.md) | Approved | 2026-12-19 |
| ADR-0031 | [The portal puts a Python API and React screens in one container, on Container Apps](adr/ADR-0031-portal-on-container-apps.en.md) | Approved | 2026-12-29 |
| ADR-0032 | [Do not use a container registry to release the portal](adr/ADR-0032-portal-release-without-registry.en.md) | Approved | 2026-12-18 |
| ADR-0033 | [Users are given Owner of the subscription, and what users create is not put in the state](adr/ADR-0033-users-own-their-subscription.en.md) | Approved | 2026-12-29 |
| ADR-0034 | [Identities that make changes trust only apply jobs that run the content of main](adr/ADR-0034-apply-identities-trust-only-main.en.md) | Approved | 2026-12-18 |
| ADR-0035 | [Let toggles be changed one by one in the portal](adr/ADR-0035-toggles-can-be-changed-one-by-one.en.md) | Approved | 2026-12-29 |
| ADR-0036 | [Agents use Foundry projects as the unit of read scope, and their definitions and models are decided in the repository](adr/ADR-0036-agents-on-foundry-projects.en.md) | Approved | 2026-12-29 |
| ADR-0037 | [Reservation purchases are written in the landing zone definition and bought by a dedicated stack after approval](adr/ADR-0037-reservation-purchases.en.md) | Approved | 2026-12-19 |
| ADR-0038 | [Teams and app registrations are created from definitions with the msgraph provider, and team administrators change the members in the portal](adr/ADR-0038-teams-in-entra.en.md) | Approved | 2026-12-22 |
| ADR-0039 | [Users' subscriptions hold only the Private DNS zones that services create; the platform creates other zones in the connectivity subscription](adr/ADR-0039-private-dns-zones-in-landing-zones.en.md) | Approved | 2026-12-29 |
| ADR-0040 | [Enable Microsoft Sentinel on a dedicated workspace in the security subscription, and send it only free logs and Entra ID logs](adr/ADR-0040-sentinel.en.md) | Approved | 2026-12-21 |
| ADR-0041 | [Collect VNet flow logs on every VNet, regardless of the profile. The destination is per-region storage in the operations log resource group](adr/ADR-0041-flow-logs.en.md) | Approved | 2026-12-24 |
| ADR-0042 | [The immutable export destination for audit logs belongs to a stack that is kept when the platform is destroyed. Retention policies are locked only when export is on](adr/ADR-0042-log-archive.en.md) | Approved | 2026-12-24 |
| ADR-0043 | [Do not put the platform's PaaS inside a Network Security Perimeter](adr/ADR-0043-no-network-security-perimeter.en.md) | Approved | 2026-12-29 |
| ADR-0044 | [AMBA alerts are created by the library's policies; Terraform owns the notification recipients and the cleanup](adr/ADR-0044-amba.en.md) | Approved | 2026-12-21 |
| ADR-0045 | [VNets for AI workloads keep the Azure default DNS and link directly to the zones and the ruleset](adr/ADR-0045-ai-workload-network.en.md) | Approved | 2026-12-27 |
| ADR-0046 | [Let IPAM choose subnet ranges, and let vended VNets be enlarged through a request](adr/ADR-0046-vnet-growth.en.md) | Approved | 2026-12-21 |
| ADR-0047 | [Before removing costly parts, the side that uses them lets go first](adr/ADR-0047-detach-before-removal.en.md) | Approved | 2026-12-20 |
| ADR-0048 | [Provide the documents and the portal in two languages, Japanese and English](adr/ADR-0048-bilingual-documents-and-portal.en.md) | Approved | 2026-12-20 |
| ADR-0049 | [Change the firewall SKU by creating the policy again](adr/ADR-0049-firewall-sku-change.en.md) | Approved | 2026-12-22 |
| ADR-0050 | [Do the initial setup with a throw-away app that a README button creates](adr/ADR-0050-setup-from-a-button.en.md) | Superseded | 2026-12-24 |
| ADR-0051 | [Start the initial setup from the public introduction page, and run it in GitHub Actions of the user's repository](adr/ADR-0051-setup-from-the-introduction-page.en.md) | Approved | 2026-12-29 |
| ADR-0052 | [Turn the template's changes into a branch with a throwaway GitHub App, and let the person merge them with a pull request](adr/ADR-0052-template-updates-with-a-throwaway-app.en.md) | Approved | 2026-12-24 |
| ADR-0053 | [Build a complete set of AI services from the landing zone definition. Share one in the company, and place dedicated ones where needed](adr/ADR-0053-ai-service.en.md) | Approved | 2026-12-27 |
| ADR-0054 | [Build a set of data services with Microsoft Fabric. Share one capacity in the company, and separate places by team](adr/ADR-0054-data-service.en.md) | Approved | 2026-12-27 |
| ADR-0055 | [Build a set for Databricks with a serverless workspace. Keep the data in closed storage inside the landing zone](adr/ADR-0055-databricks-service.en.md) | Approved | 2026-12-27 |
| DES-001 | [Architecture (overall design)](design/DES-001-architecture.en.md) | Approved | 2026-12-29 |
| DES-002 | [Detailed design (base of the always-on part)](design/DES-002-control-plane.en.md) | Approved | 2026-12-29 |
| DES-003 | [Detailed design (management groups and policies)](design/DES-003-governance.en.md) | Approved | 2026-12-29 |
| DES-004 | [Detailed design (log platform, notifications, budgets)](design/DES-004-management.en.md) | Approved | 2026-12-29 |
| DES-005 | [Detailed design (network)](design/DES-005-network.en.md) | Approved | 2026-12-29 |
| DES-006 | [Detailed design (vending)](design/DES-006-vending.en.md) | Approved | 2026-12-29 |
| DES-007 | [Detailed design (portal)](design/DES-007-portal.en.md) | Approved | 2026-12-29 |
| DES-008 | [Detailed design (teams and app registrations)](design/DES-008-teams.en.md) | Approved | 2026-12-29 |
| GUIDE-001 | [Using the portal](guide/GUIDE-001-portal.en.md) | Approved | 2026-12-29 |
| GUIDE-002 | [Platform rules (guardrails) and exemptions](guide/GUIDE-002-guardrails.en.md) | Approved | 2026-12-29 |
| LRN-001 | [Overview and philosophy](learn/LRN-001-overview.en.md) | Approved | 2026-12-29 |
| LRN-002 | [Management groups and policy](learn/LRN-002-management-groups-and-policy.en.md) | Approved | 2026-12-29 |
| LRN-003 | [Logs and security](learn/LRN-003-logs-and-security.en.md) | Approved | 2026-12-29 |
| LRN-004 | [Network](learn/LRN-004-network.en.md) | Approved | 2026-12-29 |
| LRN-005 | [Vending and teams](learn/LRN-005-vending-and-teams.en.md) | Approved | 2026-12-29 |
| LRN-006 | [Pipelines and identities](learn/LRN-006-pipelines-and-identities.en.md) | Approved | 2026-12-29 |
| LRN-007 | [Finding your way around the code](learn/LRN-007-code-walkthrough.en.md) | Approved | 2026-12-29 |
| LRN-008 | [Operations](learn/LRN-008-operations.en.md) | Approved | 2026-12-29 |
| LRN-009 | [Using the portal](learn/LRN-009-portal-operations.en.md) | Approved | 2026-12-29 |
| OPS-001 | [Initial setup procedure](operations/OPS-001-initial-setup.en.md) | Approved | 2026-12-29 |
| OPS-002 | [Deploying and destroying the platform](operations/OPS-002-landing-zone-lifecycle.en.md) | Approved | 2026-12-29 |
| OPS-003 | [Operations design](operations/OPS-003-operations.en.md) | Approved | 2026-12-29 |
| OPS-004 | [Vending procedures](operations/OPS-004-vending.en.md) | Approved | 2026-12-29 |
| OPS-005 | [End-to-end check (mock users and a sample app)](operations/OPS-005-end-to-end-check.en.md) | Approved | 2026-12-29 |
| REQ-001 | [Requirements](requirements/REQ-001-requirements.en.md) | Approved | 2026-12-29 |
<!-- generated:index:end -->

## Kinds of documents and where they are kept

| ID prefix | Kind | Location | Readers |
|:--|:--|:--|:--|
| `REQ` | Requirements | `docs/requirements/` | Platform administrators |
| `DES` | Design documents | `docs/design/` | Platform administrators |
| `ADR` | Architecture decision records | `docs/adr/` | Platform administrators |
| `OPS` | Operations procedures | `docs/operations/` | Platform administrators |
| `GUIDE` | User guides | `docs/guide/` | Users |
| `LRN` | Learning chapters | `docs/learn/` | Platform administrators |

## Rules for managing documents

- **Changes are made with pull requests.** A pull request that changes code or settings includes the changes to the corresponding documents.
- **Each document starts with front matter.** The fields are decided in `schemas/doc-frontmatter.schema.json`.

  ```yaml
  ---
  id: DES-001
  title: Architecture
  status: draft        # draft: Draft / approved: Approved / superseded: Superseded
  updated: 2026-12-17
  ---
  ```

- **File names are `<ID>-<name>.md`.** IDs are sequential numbers per kind, and missing numbers are not reused.
- **Superseded documents are not deleted.** Set `status: superseded` and write the ID of the successor in `superseded_by`.
- **Design decisions are recorded in ADRs.** To replace a decision, write a new ADR and mark the old one as superseded.
  To add details or verified results without changing the decision, add to the same ADR (and change its update date).
- **Write in Japanese, and keep an English version next to it.** The English version is `<name>.en.md`. When you change
  the Japanese version, fix the English one too and run `uv run alzkit docs translated <English file>` (it records the
  hash of the Japanese body at the time of translation;
  [ADR-0048](adr/ADR-0048-bilingual-documents-and-portal.en.md)).
- **Name the source of a code excerpt.** Write `(Lines 3 to 11 of [name](path))` right after the code block, and the
  check compares it with those lines. For files that requests rewrite (`config/settings.yaml`, landing zone and team
  definitions), write `(From [name](path))` without line numbers, because a request's pull request cannot fix
  documents along with it.
- **Content determined by the settings is not written by hand.** The list of documents above and the table of toggles in the architecture document
  are generated from the settings and schemas. Do not edit the parts enclosed in `<!-- generated:... -->` directly.
- **Requirements have IDs.** Tests show the corresponding requirement IDs with `@pytest.mark.req("...")`.

## Validating and updating

```bash
uv run alzkit docs check
```

```bash
uv run alzkit docs generate
```

```bash
uv run alzkit docs translations
```

`check` validates the front matter, the correspondence of IDs, file names and locations, broken relative links,
whether the generated parts are up to date, whether code excerpts match their source, and whether the English
versions have the same front matter (ID, status and so on) and the same excerpt sources as the Japanese ones.
CI runs the same validation.
`generate` rewrites the generated parts.
`translations` lists documents without an English version and documents whose Japanese version changed after the
translation (the weekly check runs it too).
