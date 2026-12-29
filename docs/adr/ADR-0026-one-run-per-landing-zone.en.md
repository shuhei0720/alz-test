---
id: ADR-0026
title: Vending runs one stack, once for each landing zone
status: approved
updated: 2026-12-29
source_hash: "cda47a453145"
---

# ADR-0026: Vending runs one stack, once for each landing zone

## Context

Landing zones are added with every request from users. The requirements are that each one is defined in one file (FR-VND-01) and
that each one has one state (FR-VND-07).

There are three possible methods.

| Method | State | Effect of one failure | What to write when adding one |
|:--|:--|:--|:--|
| One stack creates all landing zones with `for_each` | One for everything | The whole apply stops. The plan also gets slower in proportion to the number of landing zones | The definition file |
| Create a stack directory for each landing zone | One per landing zone | Only that one landing zone | The definition file, the directory, the workflow job |
| Run one stack for each landing zone, passing its name | One per landing zone | Only that one landing zone | The definition file |

## Decision

Use the third.

- There is one stack, `stacks/landing-zones`. The variable `name` tells it which landing zone to work on.
  The definition is `config/landing-zones/<name>.yaml`, and the state is `<name>.tfstate` in `tfstate-landing-zones`.
- The pipeline first makes the list of target landing zones, and runs a job for each landing zone in parallel.
  If one fails, the others still run to the end. For user requests, only landing zones whose definition changed are targeted
  ([ADR-0028](ADR-0028-pipelines-by-who-changes.en.md)).
- The list is "those that have a definition" and "those whose definition is gone but whose created resources remain in the state".
  A cancelled landing zone (with `removed: true` written in its definition) is treated as having no definition, and the next apply
  removes what was created. Once removal is finished, it drops out of the list.
- The subscription itself is only created, never deleted.
- The identity for vending (vending) is created by seeding (because it needs Microsoft Graph and billing permissions;
  [DES-002](../design/DES-002-control-plane.en.md)).
  It becomes Owner of the vended subscriptions (as the creator for newly created ones; for existing ones, a person assigns it).

## Reasons

- If the definition file is all that is needed to add one, the PR that a portal request creates is the addition of one file.
  That file is also all the reviewer looks at.
- Separate states break in smaller ways. Even if deleting the VNet of one landing zone fails, changes to other landing zones go through.
- Cancelling can be just a change to the definition (`removed: true`). No steps are needed to delete a directory or a job.
- Moving a subscription needs the right to make role assignments without conditions
  ([ADR-0021](ADR-0021-hierarchy-is-built-by-bootstrap.en.md)). The identity that has that right only inside the vended subscriptions
  is kept separate from the other identities of the platform. The platform subscriptions are not given that right.

## Consequences

- There are as many vending jobs as landing zones. One GitHub Actions workflow can run at most 256 of them side by side.
  If the scale goes beyond that, change it to run only the landing zones that changed.
- All landing zones run with the same code. The code cannot be changed for each landing zone. Differences are expressed with items in the definition.
- In the destroy guard's allowlist (`config/destroy-allowlist.yaml`), entries for the vending stack also include the name of the landing zone,
  because every landing zone has the same resource addresses.
- vending becomes Owner of every vended subscription. It is in a position to change users' resources too.
  Changes to this stack are reviewed carefully, the same as the `bootstrap` stack.
