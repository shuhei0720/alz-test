---
id: ADR-0028
title: Split the pipeline in two by who makes the change
status: approved
updated: 2026-12-29
source_hash: "eec0c97ef634"
---

# ADR-0028: Split the pipeline in two by who makes the change

## Context

The state is split per stack and per vending (NFR-OPS-06, FR-VND-07).
The pipeline did not follow those boundaries.

- The vending jobs were attached to the end of the platform workflow. A single user request (a change to one
  definition file) ran the plans and live specs of every platform stack. When a platform test failed, unrelated
  requests stopped too.
  The more requests there were, the more the platform workflow kept running.
- The always-on part (CI identities and permissions) and the platform were separate workflows. The same merge
  started both, and they ran at the same time.
  When a change that adds a permission and a change that uses it were in the same merge, the order was not
  guaranteed.

## Decision

Split the pipeline in two by who makes the change.

| | Platform pipeline | Vending pipeline |
|:--|:--|:--|
| Workflow | `landing-zone.yaml` | `vending.yaml` |
| Whose change | Platform administrator | User requests (the portal turns them into pull requests) |
| Frequency | Low | High |
| Started by | Changes to the code and settings of the platform (except landing zone and team definitions, the portal, and documents), daily, manually (deploy, destroy) | Changes to landing zone definitions (`config/landing-zones/`) and team definitions (`config/teams/`) |
| What it runs | Always-on part → canary hierarchy → production platform → all vendings | Teams → only the vendings whose definitions changed → their purchases |
| State used | Per stack | Per vending (one for teams) |
| Apply identity | One identity per stack | Only vending (vendings), directory (teams) and purchasing (purchases) |

### Starting

- The split is by the changed files. Only files under `config/landing-zones/` and `config/teams/` (team definitions,
  [ADR-0038](ADR-0038-teams-in-entra.en.md)) go to the vending pipeline; everything else goes to the platform pipeline.
  Changes to the portal code and the documents are handled by the portal pipeline (`portal.yaml`).
  A request does not start the platform pipeline.
- Static checks and unit tests (`ci.yaml`) run for every change. Definitions are validated there.
- In both pipelines, the stacks whose definitions requests change (teams, vending, purchases of reservations) run
  with the latest content of the branch (for a pull request, the pull request's content).
  Other stacks run with the commit that started the pipeline.

### Platform pipeline

- It is a single sequence: the always-on part (`bootstrap`), the canary hierarchy, the production platform, then all
  vendings.
  If an earlier stack fails, the later stacks do not run.
- The always-on part is applied on merges and scheduled runs even when the platform is not deployed. It is not
  destroyed.
- The platform stacks are applied on merges and scheduled runs only while the platform is deployed. Whether it is
  deployed is checked with the same stack as the vending pipeline (`policy`). Nothing is applied to a platform whose
  deploy or destroy stopped part-way. Checking the stack that is deployed first would treat a platform whose destroy
  stopped part-way as deployed (that stack is destroyed last), and the scheduled run would create it again. A person
  decides whether to build the rest or remove the rest, by starting a deploy or a destroy again.
- At the end, the changes are applied to all vendings. This is where changes to the vending mechanism
  (`stacks/landing-zones`) or to common settings, the daily correction of drift, and restoring the vendings after
  the whole platform is deployed take place.
- When the whole platform is destroyed, all vendings are destroyed first.

### Vending pipeline

- The targets are only the vendings whose definitions changed. For a pull request, this is decided by the difference
  from the target branch; for a merge, by the difference from the previous commit.
  Other vendings are not touched.
- Every kind of request is a change to a single definition file. To cancel a vending, write `removed: true` in the
  definition.
  No request changes shared settings (the list of allowed deletions).
- Cancelled vendings and vendings whose definitions were deleted are targeted if what they created still remains,
  and apply removes it.
  When a definition file is deleted without `removed: true`, or renamed, the plan checks stop the deletion of the
  VNet.
- The jobs for each vending run in parallel, and one failure does not stop the others. Requests do not wait for each
  other.
  Only applies to the same vending run one after another. The vending pipeline does not wait for the platform
  pipeline either.
- While the platform is not deployed, only plan runs. When the platform is deployed, they are all applied together
  at the end of the platform pipeline.
  Whether the platform is deployed is checked with the `policy` stack (of the stacks deployed before vending, the last
  one that a destroy of the platform always removes). Nothing is applied in the middle of deploying the platform, or
  after the policies have been removed during a destroy.
- It has no scheduled or manual start. The daily correction of drift is done by the platform pipeline.
- Failures are reported in an Issue (`vending-failure`).

## Reasons

- The boundary of the split is the same as the boundaries of state and identity. A request run reads and writes only
  the state of that vending (and the state of teams and purchases).
  The only identities it uses are those of the vending, team and purchase stacks, so there is no path for a request to
  change the platform's stacks.
- The time a request takes does not depend on the number of platform stacks or on the number of other vendings.
- Platform changes become a single sequence that goes through the canary hierarchy
  ([ADR-0027](ADR-0027-canary-first.en.md)).
  The always-on part is at the start, so later stacks in the same run can use identities and permissions that were
  just added.
- The number of workflows does not increase (the always-on part's workflow is removed, and the vending workflow is
  added).

- The platform pipeline is long. Even if a request is merged while it runs, the final application to the teams,
  vendings and purchases is done with the latest content, which includes that request.
  Running with the old definitions from when the pipeline started would roll back requests that had just been
  applied (removing an exemption that was added, recreating a vending that was cancelled, or deleting an application
  that was just registered).
  A purchase cannot be removed, so the plan check would refuse a reservation that was just bought and is missing
  from the definition, and the platform pipeline would fail.

## Consequences

- If another platform change is merged while the platform pipeline runs, the final application to the teams,
  vendings and purchases uses the newer content and runs before the newer platform change.
  A vending that depends on the newer platform change fails, but it is applied again and fixed at the end of the
  newer run that follows right after.
- Changes to the vending mechanism (`stacks/landing-zones`) have no canary copy. They are applied to all vendings at
  once at the end of the platform pipeline.
  The pull request shows the plans of all vendings.
- A request's pull request contains only the definition file. If it is combined with a platform change, both
  pipelines run, and the vending can be applied before the platform.
  Even if it fails, it is applied again and fixed at the end of the platform pipeline.
- Before starting to destroy the whole platform, wait for running request runs to finish. The destroy proceeds in
  the order vendings, then policies.
  Requests after the policies are removed are not applied, but requests applied while the vendings are being
  destroyed remain.
  What remains is found by the final check of the destroy.
- A `vending-failure` Issue is closed by the next successful vending run (even a run for a different vending).
  Vendings that are not fixed are applied again, or reported as failures, by the daily platform pipeline.
- Even a change to the always-on part alone runs the plans and live specs of the platform stacks.
