---
id: ADR-0042
title: The immutable export destination for audit logs belongs to a stack that is kept when the platform is destroyed. Retention policies are locked only when export is on
status: approved
updated: 2026-12-24
source_hash: "6a497dfa2dcf"
---

# ADR-0042: The immutable export destination for audit logs belongs to a stack that is kept when the platform is destroyed. Retention policies are locked only when export is on

## Context

The logs that audits check later (the tables in `long_term_retention` of `config/logging.yaml`: the activity log, and the Entra ID audit and sign-in logs)
are kept in the workspace for 365 days (FR-MGT-02). In `production`, they are also kept in a form that no one can delete (toggle `log_immutable_export`).

- Logs in a workspace can be deleted by the workspace administrator (data purge, deleting the workspace). When the platform is destroyed, they are deleted together with the workspace.
- Workspace export (data export) writes incoming logs to storage, per table. The destination is a storage account in
  the same region as the workspace (Premium is not allowed). One workspace can have up to 10 rules. The price is per GB exported.
- Export writes to a container `am-<table name>` per table, as append blobs. When the storage has a firewall,
  the exception "trusted Azure services" is needed.
- We checked in the live environment (2026-12-19) that export can write to the container `am-azureactivity`, which has a retention policy
  (allowing appends to append blobs), in a storage account where shared keys are forbidden, public access is off, and the only exception is "trusted Azure services".
- A container-level retention policy (time-based retention) denies overwriting and deleting blobs until the period has passed.
  - An unlocked policy can have its period shortened, or be removed. It does not protect against deleting the container or the storage account.
  - A locked policy cannot be removed. Its period can only be extended (up to 5 times per policy). Regulations (such as SEC 17a-4(f)) require a locked policy.
  - A container with a retention policy cannot be deleted unless it is empty. A storage account that has a container with a locked policy cannot be deleted.
- The storage guardrail (`Enforce-GR-Storage0`) limits exceptions to "None" only (`Deny-Storage-NetworkAclsBypass`).
  This is the same problem as for the flow log destination ([ADR-0041](ADR-0041-flow-logs.en.md)).

## Decision

- The destination is the storage account `st<root_id>la<primary region><6 characters>`, placed in the resource group `rg-<root_id>-archive-<primary region>` of the management subscription
  (the suffix is derived the same way as for the flow log destination).
  A new stack `log-archive` creates it.
  - Normally, this stack is not destroyed when the platform is destroyed. These are audit logs, so when the platform is rebuilt, the same destination continues to be used.
    It is destroyed only when "Also delete what normally stays" is chosen (`destroy: on_request` in `config/stacks.yaml`). The retention policies are removed first.
    If they are locked, nobody can remove them until the retention period has passed, so the destination is left in place and the rest of the destroy continues.
  - Its place in the order is after `management-groups` and before `management`. The export rules cannot be created without the destination.
- The destination is created regardless of the profile. An empty storage account costs nothing (NFR-CST-07).
  - Public access is off, shared keys are forbidden, and the only firewall exception is "trusted Azure services". All other guardrails are met.
    The one addition accepted is the scanner rule that Defender for Cloud adds by itself ([ADR-0016](ADR-0016-defender-for-cloud.en.md)).
  - Redundancy is GRS (replicated to the paired region). The audit trail is not lost in a regional outage. The exported volume is small, so the difference from LRS is small.
  - The containers `am-<table name in lowercase>` are created in advance, one per table, with a retention policy (period `immutable_export.retention_days`,
    allowing appends to append blobs). The retention policy is in place before export writes anything.
  - Blobs past their period are deleted with a single lifecycle management rule.
- The export rules are created by the `management` stack together with the workspace, only when the toggle `log_immutable_export` is on.
  The tables exported are those in `long_term_retention`.
- Retention policies are locked only when `log_immutable_export` is on and `immutable_export.locked` is `true`.
  Turning export off does not remove the lock (it cannot be removed). To try export, set `locked` to `false`, turn export on,
  check it, and then set `true`.
- Terraform sets the retention period the first time and does not change it afterward. To change the period, change `config/logging.yaml`, and
  extend it with the operations procedure ([OPS-003](../operations/OPS-003-operations.en.md)). The number of extensions is limited and the period cannot be shortened, so
  a person decides and runs it. A live spec checks that the configuration file and the actual period are the same.
- The `policy` stack places an exemption covering only `Deny-Storage-NetworkAclsBypass` on the resource group of the destination (the same shape as ADR-0041).
- The `log-archive` stack is applied with the CI identity `management`. Contributor permissions are enough to create the storage and lock it.

## Rollout order

The exemption is needed before the storage. The `policy` stack runs after the `log-archive` stack, and the exemption cannot be placed without the resource group.

| Situation | Ordering problem |
|:--|:--|
| First deploy of a new environment | None. When the storage is created, the guardrail assignments do not exist yet |
| Destroying and rebuilding the platform | None. The destination remains and is not changed |
| Introducing this mechanism into an environment that is already running | Yes. Finish the deploy that adds the resource group and the exemption before the deploy that adds the storage (split the change into two) |

## Results

- In `production`, audit logs remain in two places: the workspace and storage that no one can delete.
- In `free`, only the destination (empty) exists. Switching to `production` starts export and locking.
- After locking, the destination storage cannot be deleted until the retention period has passed and it is empty.
  When cleaning up a verification environment, delete the containers and the storage after the period has passed (OPS-002).
- Extending the period remains a task for people. It is rarely extended (when the period that regulations require changes).

## Alternatives considered

| Alternative | Why it was not chosen |
|:--|:--|
| Place the destination in the operations log resource group (`management` stack) | Destroying the platform would try to delete it and fail on the containers with locked policies. Even if it could be deleted, the logs meant to be kept would be lost |
| Put the export rules in the `log-archive` stack too | The rules are part of the workspace and are deleted when the platform is destroyed. A stack that is not destroyed would own something that is deleted |
| Lock regardless of the profile | In `free` there is nothing to write, yet only an irreversible state would remain. Export could not be tried before locking |
| Have Terraform extend the period automatically when it changes | The number of extensions is limited and cannot be undone. A typo in the configuration file would use up an extension as it is |
| Storage account-level retention (version-level WORM) | It needs versioning and can be enabled only when the storage account is created. Each table has its own container, so container level is enough |
| Use Event Hubs as the destination | It always costs money. Keeping the data would need yet another destination |
| Use only the long-term retention of the workspace | The workspace administrator can delete it. It is deleted when the platform is destroyed |
