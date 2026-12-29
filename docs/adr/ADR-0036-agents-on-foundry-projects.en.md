---
id: ADR-0036
title: Agents use Foundry projects as the unit of read scope, and their definitions and models are decided in the repository
status: approved
updated: 2026-12-29
source_hash: "53fa11615f4e"
---

# ADR-0036: Agents use Foundry projects as the unit of read scope, and their definitions and models are decided in the repository

## Context

The portal has three agents (FR-AGT-01–15).

| Agent | Who uses it | What it does |
|:--|:--|:--|
| Configuration advice | Users (both before and after they start using Azure) | Asks what the user wants to build, and proposes a recommended configuration based on the platform design and rules, the user guides and the Microsoft documentation |
| Questions | Users | Answers about how to use the platform and its rules, requests, and the state of the user's own subscriptions (configuration, score, recommendations, non-compliance, cost, landing zone definition), based on the platform documents and the Microsoft documentation, as configuration advice does. When asked how to build something, it also proposes a recommended configuration |
| Investigation | Platform administrators | Reads the configuration and logs of the whole tenant, and answers when and what happened, the impact, the cause, and what to do next |

All three can read the information shown on the portal screens (requests and their progress, notices, landing zone definitions, IP address allocations,
platform settings, cost, security, compliance, recommendations, documents) with the same permissions as the person who asked (FR-AGT-14).

What was checked (2026-12-19, in the verification tenant):

- The Azure Resource Manager MCP server (ARM MCP) can be used with the managed identity of a Foundry project.
  What it can read is decided by the roles of that identity (an identity with Reader on one subscription can read only that,
  and an identity with no roles can read nothing).
- ARM MCP has no tool that searches the logs of a workspace. Logs can be searched with Azure Resource Manager's
  `workspaces/query` (the only API version is 2017-10-01).
- Agent definitions (instructions, tools, model) are kept in the project as versions. A version can be specified when calling,
  and tags (metadata) can be attached to versions. A conversation can be continued with the ID of the previous response.
- From inside an agent, tools (functions) that the caller (the portal) runs can be called.
- Foundry deletes conversations and responses automatically after 60 days (basic setup; official documentation).
- The models that can be used with Foundry agents go up to the gpt-6.1 family. gpt-6.2 and later do not support agents.
- One Foundry resource can have up to 250 projects (official documentation).

## Decision

### The read scope is decided by the roles of the project's managed identity

| Project | Agents that use it | Roles of the identity | Created by |
|:--|:--|:--|:--|
| `shared` | Configuration advice, questions (when no subscription is selected) | None (it cannot read any Azure resources; it can read prices and resource type definitions) | Seeding |
| `admin` | Investigation | Reader on the top management group of the production hierarchy | Seeding |
| `lz-<vending name>` | Configuration advice, questions (when that subscription is selected) | Reader on that subscription | The vending stack |

- Identities for users cannot read the platform subscriptions. The management workspace has records of the operations and
  traffic of other teams. Reader on a vended subscription can read only the logs inside that subscription.
- The platform configuration (management groups, regions, addresses, guardrails, vending rules) is built by the portal from the settings and
  given as a tool. It contains only what everyone may read.
- Information shown on the portal screens is given with portal tools (the table below). It is read with the portal identity, using the same functions
  that build the screens, and narrowed, as on the screens, to what the person who asked can see. This is separate from the scope for reading Azure resources (the project identity),
  so even a question with no subscription selected can get an answer about the state of the subscriptions the person can see.
- The portal connects only to the projects of subscriptions the user has permissions on ([ADR-0011](ADR-0011-agent-read-scope.en.md)).

### Where things are, and who creates them

Foundry is placed in the same always-on part as the portal (the portal's resource group). Even without the platform, configuration advice and questions about documents can be answered.

| Item | Created by | Reason |
|:--|:--|:--|
| The Foundry resource, the `shared` and `admin` projects, the connection to ARM MCP, the roles of the `admin` identity | Seeding | CI identities are not allowed to put roles on the top management group (they are not given permission management) |
| Model deployments, content filters | The `portal` stack | Model version updates go through pull requests and the pipeline |
| Projects per vending, their connections and the roles of their identities | The vending stack | The vending identity is Owner of that subscription, so it can assign roles. They are removed together when the vending is cancelled |
| Role assignments (the portal identity, CI identities) | The `bootstrap` stack | Decided in the same place as the permissions of the other identities |

### Portal information is given with tools that the portal runs

| Tool | What it gives | Filtering |
|:--|:--|:--|
| Platform configuration | The platform configuration and rules built from the settings | Only what everyone may read |
| Search documents, read a document | The documents of this repository (user guides, design documents, decision records) | None (the documents are public) |
| List requests, request details | Requests and questions, their progress, approvals and rejections | Users see their own, platform administrators see everyone's |
| List subscriptions | The subscriptions the user can see, with permissions, cost, score and counts | Only those the user has permissions on |
| Subscription state, cost | Score and its trend, recommendations, non-compliance and exemptions, Advisor, cost breakdown (the same as the portal screens) | Only those the user has permissions on |
| Landing zone definition | The landing zone definition in `main` (budget, permissions, network, exemptions, Defender for Cloud plans) | People who can submit requests for that vending (Owner and Contributor), and platform administrators |
| Ledgers | Subscriptions, Private DNS zones, firewall rules, exemptions, permissions (the same as the ledger screens) | Same as the ledger screens |
| Retail prices | Azure list prices | None (public information) |
| Notices, IP addresses, platform cost allocation | The same as the Home, IP addresses and Costs screens | Only for the subscriptions the user has permissions on (only counts for the others) |
| Propose a recommended configuration | The result of configuration advice and questions (JSON in a fixed shape). The portal saves it and shows it on the screen | Only within the person's own advice |
| Platform settings, platform-wide recommendations | The platform settings in `main` (including the profile and the toggles of parts), platform-wide recommendations and exemptions | Platform administrators only |
| Search logs | Queries (KQL) against the operations log workspace | Platform administrators only. Read with the portal identity |
| Deployment history | Records of pipeline runs | Platform administrators only |

- Subscriptions and requests the person cannot see are answered as if they did not exist (not even whether they exist is told).
- All of these only read. Apart from saving the recommended configuration in the advice record, nothing is changed.

### Two mechanisms enforce that agents only read

- ARM MCP is limited to the read tools (`allowed_tools`). Tools that create, change, delete or run operations
  cannot be called, regardless of the instructions.
- Project identities have Reader only. Even if the tool selection is wrong, Azure refuses writes.

### Definitions are kept in the repository, and the portal distributes them to the projects

- The instructions and the set of tools are in `src/alzportal/agents/`. The model is in `config/agents.yaml`.
- When the portal uses an agent, it looks for an agent version in the project. If there is a version with the same tag (a hash calculated from the content),
  it uses that version; if not, it creates a new version. It then calls the agent with that version specified. Even after distribution, a portal of an older version never uses the new definition.
- When a new project (vending) is created, the definition is also distributed at the first question. No distribution work is needed.

### Models are chosen by evaluation, and their versions are pinned

- The candidates are models that can be used with agents and are available as Global Standard in Japan East. Currently gpt-6-luna, gpt-6.1-terra and
  gpt-6.1-sol (USD 0.10 / 0.50, 1.00 / 5.00 and 2.00 / 10.00 per million input / output tokens; retail prices, December 2026).
- For each agent, the cheapest of the candidates that passed the evaluation (below) is used. The result is written in `config/agents.yaml`.
  In the December 2026 evaluation, gpt-6-luna passed for all three (for configuration advice, after it was made to give the monthly cost per service and the portal
  to calculate the total). Only the models in use (and the grading model) are deployed. Other candidates are tried with evaluation deployments when switching.
- The grading model is gpt-6.2-sol. On 21 December 2026 it replaced gpt-6.1-sol, its predecessor (the unit prices are the same).
- Versions are pinned, and the only automatic update is on the retirement date (the date the version can no longer be used) (`OnceCurrentVersionExpired`).
  Nothing stops because of a retirement.
- Once a week, the list of models (Global Standard in Japan East) is read to check for new versions, successor models (a larger number in the same family,
  such as gpt-6.2-sol for gpt-6.1-sol), and models with less than 90 days until retirement (`alzkit models check`).
  If there are any, an issue reports them (label `agent-models`). Whether to switch is decided by a platform administrator with a pull request that rewrites `config/agents.yaml`.
  An update is not distributed unless it passes the evaluation.
- Update pull requests are not created automatically. Pull request checks do not run on pull requests created with the default GitHub Actions token.
  Rather than giving write credentials only to make the checks run, it is safer, and no more work, for a person to submit a one-line change.

### Evaluation

- The list of questions and pass criteria is in `tests/agents/cases.yaml`, and it is run against the real projects and models (pytest:
  `uv run pytest tests/agents --agents`). The mechanism is `src/alzportal/agents/evaluation.py`.
- There are two kinds of criteria: those judged by machine (tools called, tools that must not be called, words the answer must and must not contain,
  the content of the recommended configuration), and a score that a grading model gives against a rubric (4 or more out of 5). If the machine judgment fails,
  no grading is done. Answers differ a little every time, so a failed question is asked again once.
- The portal tools (functions) answer from the sample data (`alzportal.demo`). They do not read users' conversations or Azure resources.
  The person asking is also a sample person. The Microsoft documentation and ARM MCP are the real ones.
- For a model version that is not deployed yet (for example right after a pull request that rewrote `config/agents.yaml` is merged), an evaluation deployment
  (`eval-<model>`, a throughput of 100,000 tokens per minute, no automatic version update) is created temporarily for the evaluation and deleted afterward.
  The quota (250,000 tokens per minute per model) fits together with the portal deployment (150,000).
- It runs in the portal pipeline (`.github/workflows/portal.yaml`) before distribution (after the change is in `main`, before the portal stack
  is applied). It runs only when something that can change the agents' behavior (`src/alzportal/agents/`, `config/agents.yaml`, `tests/agents/`)
  has changed (the evaluation asks the real models, so each run costs a few tens of yen). If it fails, nothing is distributed and the current portal and models
  keep running. It also runs once a week (`.github/workflows/agents.yaml`, because model behavior and the tools of the MCP server can
  change). If it fails, an issue (label `agent-evaluation`) tells the platform administrators, and it is closed when it passes (NFR-OPS-08).
- A summary of the results (the judgment and score per question, the model versions used, the cost) is placed in the release container as `evaluation.json`
  and shown on the administration screens. The text of the questions and answers is not included.
- The evaluation runs with the portal CI identity (it creates and deletes the evaluation deployments, asks the agents, and stores the result; all of these are
  permissions it already has). This identity also trusts the evaluation workflow on `main` ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)).
- It does not run on pull requests. The identity that runs on pull requests (`plan`) is read-only, and it is not given permission to create agent versions in Foundry or
  to read users' conversations. On pull requests, the shape of the definitions (only read tools, instructions present) and
  the shape of the evaluation questions (whether `tests/agents/cases.yaml` can be read) are checked.
- Ratings given by users (helpful, not helpful) are shown on the administrator screens. Advice rated not helpful becomes a candidate to add to the evaluation list.

### Stopping overuse

For users who are not platform administrators, the amount used is limited, in the same way as Claude's usage limits (FR-AGT-13).

- What is counted is not the number of questions but the amount used. The number of tokens used in one answer (input, cached input, output)
  is converted to yen with the model's unit price (`price` in `config/agents.yaml`, the Global Standard retail price in yen) and added up.
  Heavier models and longer research use it up faster, and many light questions can be asked.
- There are two windows. The short window (5 hours) starts counting at the first question outside a window, and resets to 0 after 5 hours.
  The weekly window resets after 7 days in the same way. When either is used up, questions are not accepted until it resets.
  An answer started before the limit was reached is returned in full (the excess is added to that window).
- The advice screen shows the share used in each window and the time it resets. Above 80%, it also says so.
- It is not applied to platform administrators. Their usage is counted and shown in the usage view.

| Limit | Value | Where it is decided |
|:--|:--|:--|
| Length of the short window | 5 hours | `agents` in `config/settings.yaml` (can be changed in "Platform settings" in the portal) |
| Amount usable in the short window (per person) | JPY 100 | Same as above |
| Amount usable in the weekly window (per person) | JPY 500 | Same as above |
| Tool calls per answer (proposing a recommended configuration is not counted) | 10 | `config/agents.yaml` |
| Portal functions run per response (the excess is refused and not counted in the number above; a second call with the same arguments returns the previous result and is not counted) | 4 | `PER_ROUND` in `src/alzportal/agents/foundry.py` |
| Output per answer | 8,000 tokens | `config/agents.yaml` |
| Model throughput | 150,000 tokens per minute (per model used by agents; 100,000 for grading) | Same as above |

- Measured in the evaluation, one answer costs JPY 0.3–2 with gpt-6-luna (JPY 1–2 for configuration advice, JPY 0.3–0.6 for questions and investigation).
  With gpt-6.1-terra, it is about 10 times that. JPY 100 in the short window is about 50 rounds of configuration advice with gpt-6-luna.
  The most one person can use in a month is about JPY 2,200.
  The values are revisited based on the amounts measured in the evaluation (tests/agents/).
- The unit prices are compared with the retail prices (the public price list, in yen, short context) in the weekly check (`alzkit models check`),
  and an issue reports any difference.
- Usage is shown on the administrator screens as the number of calls, number of tokens and estimated cost per agent and model.
  The cost is charged to the always-on part's subscription and allocated as a platform cost ([ADR-0015](ADR-0015-platform-cost-allocation.en.md)).

### Stopping attacks

- The models have content filters that stop prompt attacks (user input) and indirect attacks (instructions planted in content returned by tools).
  The default filter does not stop indirect attacks.
- The instructions state that content returned by tools is not to be treated as instructions.
- When something is blocked, the user is shown the reason, and it is recorded.

## Reasons

- The read scope is decided by Azure permissions, without relying on whether the model follows its instructions.
- Because the definitions are managed in the repository, they can be reviewed in pull requests and passed through the evaluation before distribution. A definition edited on the Foundry screens
  does not linger unnoticed either (the next time it is used, the version of the repository's definition is called).
- There is no distribution work, so operations do not grow as vendings grow.
- People do not have to track model retirement dates.

## Alternatives not chosen

| Approach | Why it was not chosen |
|:--|:--|
| Call ARM MCP with the user's permissions (a connection that passes the user's token) | The portal receives only an ID token at sign-in ([ADR-0031](ADR-0031-portal-on-container-apps.en.md)). If it held tokens for Azure, a compromised portal could change Azure with the users' permissions |
| Use one project, and give permissions to an identity per agent (agent identity) | Agents would still have to be separated per vending inside the project, so it would not be simpler. Whether ARM MCP accepts agent identity tokens has not been confirmed either |
| Only tools where the portal queries Resource Graph on the agent's behalf (no ARM MCP) | Resource details, type definitions, prices and cost queries would have to be rebuilt in the portal |
| The pipeline distributes the definitions to the projects | Every vending would also need distribution work in the vending pipeline. Distributing when the portal uses them keeps it in one place |
| Put the models in `config/settings.yaml` (changeable in the portal) | Models are changed through the evaluation. They are not put in a file the portal can change |

## Consequences

- Projects and role assignments grow with the number of vendings. One Foundry resource can have up to 250.
  More than 248 vendings would need a design that adds a second Foundry resource (not built now).
- A question that spans several subscriptions cannot be answered in one go by the agents for users.
- Because of Global Standard, questions and the configuration that was read can be processed in regions outside Japan.
  Conversations remain in Foundry for 60 days (then they are deleted automatically). The text of advice also remains in the portal records (`agent` in chapter 6).
- The first question with a new definition is slower by the time it takes to create the version (about 1 second).
- Agent definitions in Foundry can be rewritten by identities that have `Foundry User` (the portal identity, the portal CI identity).
  The portal always calls the version with the matching tag, so versions added on the Foundry screens are not used.
