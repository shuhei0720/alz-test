# Maintaining

[日本語](MAINTAINING.ja.md)

How this repository is kept current, and what to do when something changes outside it.
The full operations design (what runs automatically, what is left to people, how to answer each
notification) is [OPS-003](docs/operations/OPS-003-operations.en.md); this page is the short version for
maintainers.

## What tells you that something is out of date

| What | How you hear about it | What to do |
|:--|:--|:--|
| GitHub Actions, Python packages, npm packages, Terraform providers | Dependabot pull requests (weekly) | Merge when the checks pass |
| Azure API versions in `.tf`, the ALZ and AMBA libraries, Terraform, uv, TFLint | `updates` issue (weekly, `alzkit versions check`) | `uv run alzkit versions update`, then open a pull request |
| Agent models (new versions, successors, retirements, prices) | `agent-models` issue (weekly, `alzkit models check`) | Edit `config/agents.yaml`; the portal pipeline evaluates before it ships |
| English documents that are missing or fell behind the Japanese source | `translations` issue (weekly, `alzkit docs translations`) | Update the `.en.md` file, then `uv run alzkit docs translated <file>` ([ADR-0048](docs/adr/ADR-0048-bilingual-documents-and-portal.en.md)) |
| Drift between the configuration and Azure | `landing-zone-drift` issue (daily) | Read the plan in the run; make the change through a pull request instead |
| Failed apply, remediation or live spec (still failing after the automatic retries) | `landing-zone-failure` / `vending-failure` / `portal-failure` issue | Read the run log; re-run a transient failure, fix configuration through a pull request |

GitHub stops scheduled workflows after 60 days without activity in the repository. If that happens,
enable them again on the Actions page.

## Making a change

1. Branch from `main` and open a pull request. The **Static checks** job must pass; the plan of every
   stack the change touches runs on the pull request.
2. Merge. The pipeline applies to the canary hierarchy first, runs its live specs, then applies to
   production ([ADR-0027](docs/adr/ADR-0027-canary-first.en.md)).
3. Record decisions that change the design as a new ADR in `docs/adr/` (copy the newest one for the format).
4. Add a line to [CHANGELOG.md](CHANGELOG.md) under **Unreleased** for anything a user or an operator
   would notice.

## Adding a region that can be chosen

The initial setup and the validation accept only the pairs in `VERIFIED_REGIONS` in `src/alzkit/config.py`
(primary region → second region). The reasons Azure refuses a deployment (services that are not offered,
zone restrictions) differ by region and do not show up in a plan. To add a pair:

1. With that pair, run the initial setup, the platform deployment (the `production` profile; the
   expensive network parts may be turned off), the platform removal and the removal of the always-on
   part, once each, for real.
2. When they pass, add one line to `VERIFIED_REGIONS`. Short names come from the table in
   `config/private-dns-zones.yaml`. From the next change on, the plans of the combinations
   (`tests/combinations`) cover the added pair automatically.

## Updating the Azure Landing Zones library

The ALZ and AMBA library references are pinned. After `alzkit versions update` moves them:

- the plan of `policy` and `policy-canary` shows the new and removed definitions and assignments;
- assignment names used in `config/policy.yaml` must still exist — the plan fails if not;
- read the library release notes for renamed or retired assignments, and update `lib/` overrides.

## Releases

There are no release branches. A release is a tag on `main` (`vYYYY.MM.DD`) with the **Unreleased**
part of the changelog moved under it. A tag is a label for people, not a deployment step: `main` is
what is deployed.
