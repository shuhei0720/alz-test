---
id: ADR-0031
title: The portal puts a Python API and React screens in one container, on Container Apps
status: approved
updated: 2026-12-29
source_hash: "e9a6fc07b2de"
---

# ADR-0031: The portal puts a Python API and React screens in one container, on Container Apps

## Context

The portal has the following conditions.

- The cost while it is not in use is 0 (NFR-CST-05).
- It holds no secrets (NFR-SEC-01).
- It is placed outside the platform, and works even without the platform (FR-PRT-11).
- The screens need elaborate work: the architecture diagram, cost charts, forms built from schemas and so on (FR-PRT-14 to 28).
- Reading, validating and naming the settings already exist in Python (`alzkit`). We do not want the same rules in two languages.

## Decision

| Item | What was decided |
|:--|:--|
| API | Python (FastAPI). Uses `alzkit` as it is |
| Screens | TypeScript (React). The build output is served by the same process as the API |
| Location | Azure Container Apps. Consumption billing; it scales down to 0 when there is no access |
| Sign-in | Container Apps built-in authentication. One Entra ID app registration, no secret |
| Deciding who is a platform administrator | The app role `admin` of the app registration |
| Deciding users' permissions | Azure role assignments (queried by the managed identity of the portal) |
| Data | Azure Table Storage. Read and written with the managed identity; access keys are disabled |
| GitHub status | The portal asks GitHub only while a page is open. Notifications (webhooks) are not received |

## Reasons

- With the API in Python, the validation of requests is the same code as in CI. CI never rejects what the form accepted.
- The screens are built with React, which has ready-made components for diagrams and charts. With an approach where the server builds the HTML,
  zooming, panning and filtering of the architecture diagram would have to be built from scratch.
- With one container, there is only one thing to deploy and one thing to run.
- Container Apps can scale down to 0 and has a monthly free grant. It has built-in authentication, so no sign-in code needs to be written.
- If platform administrators were decided by an Azure role (such as Owner of the top-level management group), people who become platform administrators
  would hold a powerful Azure role permanently. The work of a platform administrator is completed in the portal and the pipeline,
  so that permission is not needed. An app role is a permission only inside the portal.
- Table Storage has no fixed cost, and a few MB cost less than 1 yen per month. The records of requests are few,
  and the searches are simple (one's own, per target, all), so this is enough.
- Receiving webhooks would add one more secret for verification, and would wake the container even while nobody is looking.

Options that were considered and not adopted:

| Option | Reason for not adopting it |
|:--|:--|
| Building the screens on the server too (Python only) | The architecture diagram and charts would have to be built without components |
| Putting Next.js on free hosting | More secrets and permissions are passed outside Azure. The validation code would also have to exist in TypeScript |
| Azure Functions | Hard to put the screen files and the API in one. There are also limits on handling long-running responses (agents) |
| Cosmos DB (free tier) | There is only one free tier per subscription, and it becomes paid if used elsewhere. It has too many features for this use |

## Consequences

- The first page load after a period without access waits for startup (10 to 20 seconds).
- Without a secret, the built-in authentication receives only an ID token. Microsoft recommends other methods
  where possible. The portal uses it only for sign-in, and does not call Azure on behalf of users, so this is enough.
- Assigning groups to app roles needs a paid Entra ID license. Without a license, people are assigned one by one.
- There are two languages (NFR-MNT-02 and [ADR-0008](ADR-0008-python.en.md) are revised). The screen code only handles display, and holds no rules.
- The container output is not stored. The app writes the records of operations to a table.
