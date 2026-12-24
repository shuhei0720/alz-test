---
id: ADR-0023
title: Each stack declares and registers its resource providers
status: approved
updated: 2026-12-20
source_hash: "1abeaccb5633"
---

# ADR-0023: Each stack declares and registers its resource providers

## Context

An Azure resource cannot be created unless its resource provider is registered in the subscription.
The registration state differs from subscription to subscription. We checked it on the live platform subscriptions
(2026-12-18).

| Resource provider | management | connectivity | identity | security |
|:--|:--|:--|:--|:--|
| `Microsoft.OperationsManagement` | Not registered | Not registered | Not registered | Not registered |
| `Microsoft.AlertsManagement` | Not registered | Not registered | Not registered | Not registered |
| `Microsoft.ManagedIdentity` | Registered | Registered | Not registered | Not registered |
| `Microsoft.PolicyInsights` | Registered | Registered | Not registered | Not registered |

Creating a resource while its provider is not registered fails with `MissingSubscriptionRegistration`.
The result depends on what was done in the Azure portal in the past, so on a new tenant a single apply does not
complete ([requirement NFR-OPS-01](../requirements/REQ-001-requirements.en.md)).

The `azapi` provider does not register resource providers automatically.

## Decision

- Each stack lists the resource providers it uses in `resource_providers` in `config/stacks.yaml`.
- The stack registers the listed providers in the subscription it deploys to (it calls the register operation with
  `azapi_resource_action`).
  If a provider is already registered, nothing happens.
- Resources retry the failures that occur until the registration takes effect (`MissingSubscriptionRegistration`
  and the errors that services return right after a registration; `module.config.retry.not_ready`).
- The plan checks reject registering a resource provider that is not in the list. Of the operations on a
  subscription (`azapi_resource_action`), only registration is allowed. Operations on other resources (such as
  applying a network configuration) are allowed if that resource type is declared.
- Registration at the management group (needed for network management to use a management group as its scope) is
  done by seeding.
  The CI identities do not have that permission at the management group.
- Registrations are not undone. They remain even after the platform is destroyed.

## Reasons

- The permission needed to register (`<resource provider>/register/action`) is held by Contributor.
  The stack's apply identity is enough. There is no need to prepare a separate identity with stronger permissions.
- Putting the list in the configuration makes what a stack registers subject to review and checks.
  Registering makes the service usable in that subscription. It is not something that should grow silently.
- `azapi_resource_action` can call any operation. It would be a way around the check on which resource types may be
  handled ([DES-002](../design/DES-002-control-plane.en.md)), so it is limited to registration.
- Unregistering fails if even one resource of that resource provider remains.
  Someone else may be using it in the same subscription. Nothing is gained by unregistering either.

## Consequences

- The register operation is called only once, on the first apply. The state only records that it was called; the
  live registration state is not checked.
  If someone unregisters a provider later, drift detection does not notice. It shows up the next time a resource
  of that provider is created, as a `MissingSubscriptionRegistration` failure.
- A registration can take from tens of seconds to a few minutes to take effect. Retries absorb this.
- In vended subscriptions, the vending stack registers in the same way (`resource_providers` of `landing-zones` in
  `config/stacks.yaml`; not written in the landing zone definition;
  [requirement FR-VND-03](../requirements/REQ-001-requirements.en.md)).
  Users register other resource providers themselves ([DES-006](../design/DES-006-vending.en.md), chapter 5).
