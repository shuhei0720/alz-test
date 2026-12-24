---
id: ADR-0011
title: Enforce what agents can read with Azure permissions and filtering in the portal
status: approved
updated: 2026-12-19
source_hash: "69589dedff92"
---

# ADR-0011: Enforce what agents can read with Azure permissions and filtering in the portal

## Context

The agents (configuration advice, questions, administrator investigation) read Azure through the Azure Resource Manager MCP server.
They authenticate to this MCP server with the managed identity of a Foundry project. The portal does not hold the user's token for Azure,
so it cannot have Azure read with the permissions of the user who asked ([ADR-0036](ADR-0036-agents-on-foundry-projects.en.md)).

If one agent is given read access to the whole tenant, any user can read the subscriptions of other teams.
Writing "do not answer about other subscriptions" in the instructions does not enforce anything.

## Decision

What can be read is as follows.

| Target | User | Platform administrator |
|:--|:--|:--|
| Documents of this repository | Can read | Can read |
| Platform configuration | Can read | Can read |
| Contents of the platform logs, the security subscription | Cannot read | Can read |
| Vended subscriptions | Only the ones the user has permissions on | All |
| History of requests and questions | Only the user's own | All |

There are two ways of enforcing it.

- **Reading Azure** is enforced by separating Foundry projects.
  A project is created per vending, and its managed identity is given only Reader on that subscription.
  A separate project is kept for platform administrators, and it is given Reader on the whole production hierarchy. Advice with no subscription selected
  is handled by a shared project with no roles.
  The portal checks the user's Azure role assignments and connects only to the projects of subscriptions the user has permissions on.
- **Information shown on the portal screens**, such as the platform configuration, documents, the history of requests and questions, and the state of subscriptions,
  is given to the agents as tools that the portal runs (FR-AGT-14. The list of tools is in [ADR-0036](ADR-0036-agents-on-foundry-projects.en.md)).
  The portal filters it with the user's permissions, as on the screens, before returning it. The platform configuration is built from the settings and contains only what everyone may read.

The identities of the projects for users are not given roles on the platform subscriptions.

## Reasons

- Even if the model does not follow the instructions, it cannot read anything the identity has no permissions on (verified in the live environment: only the subscriptions with Reader
  could be read, and an identity with no roles could read nothing).
- Reader can search the logs of the workspaces in its scope. The platform logs contain records of the operations and traffic of other teams,
  so the identities for users must not reach the platform subscriptions. The logs inside a vended subscription
  belong to that team, so they may be read.
- If the platform configuration is given through portal tools instead of roles, what is given can be chosen (the contents of the workspaces and of the security
  subscription are not mixed in).

## Consequences

- Foundry projects and role assignments grow with the number of vendings. A Foundry resource can have up to 250 projects.
- A question that spans several subscriptions cannot be answered in one go by the agent for users.
- The MCP server can read only the management plane. It cannot read the contents of storage or the data in databases.
- The models run on Global Standard, so questions and the configuration information that was read can be processed in regions outside Japan.
