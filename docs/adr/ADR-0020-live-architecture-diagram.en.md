---
id: ADR-0020
title: The architecture diagram is drawn every time from the live environment and the run status
status: approved
updated: 2026-12-18
source_hash: "d173120514ca"
---

# ADR-0020: The architecture diagram is drawn every time from the live environment and the run status

## Context

The platform is created and destroyed again and again. An architecture diagram drawn by a person soon stops matching the live environment.
How far a deployment or destroy has progressed, and where the environment differs from the settings,
cannot be known without going back and forth between the GitHub run logs and the Azure portal.
Users cannot see where in the platform their subscription is connected.

## Decision

- An architecture diagram is placed in the portal. Each time it is opened, the diagram is built from the following three sources.
  - The actual configuration: Azure Resource Graph (management groups, subscriptions, VNets, peerings, main resources)
  - The intended configuration: the settings in the repository (`config/`)
  - The run status: GitHub Actions runs (deploy, destroy, drift detection)
- One state is shown per element: Destroying, Deploying, Failed, Drifted, Healthy, Not deployed.
  When several apply, the one that comes first in this order is shown.
- The mapping between elements and stacks is decided by rules per kind. Names and IDs in Azure follow from the settings and the naming rules,
  so resource tags are not read.
- The run status is read at the granularity of stacks. The same goes for "Drifted". The job that checks for differences (plan)
  records, as a single step (`Differences found`), that it found differences in a deployed environment.
  The portal reads that from the list of jobs. The IDs of the resources that differed are not recorded.
- While the page is open, the portal asks GitHub for the run status. The result is remembered for only a few seconds.
  Notifications from GitHub (webhooks) are not received. For the configuration, Resource Graph results cached for a short time are used.
- The diagram is drawn as nested boxes. The boxes wrap to fit the width of the screen. It is not a diagram of nodes connected by lines.
  It has zoom in and out, search, and filtering by state.
- A state is shown in three ways: color, symbol and text. The same content is also shown as a table.
- Selecting an element shows the same data as the dashboards (cost, secure score, noncompliance, recommendations),
  the related requests, and the last change.
- The scope shown is the shared part of the platform, and the subscriptions where the user has a role.
  This is decided in the same way as the dashboards ([ADR-0017](ADR-0017-dashboards-and-notifications.en.md)).

## Reasons

- Because it is drawn from the live environment, the diagram does not become outdated. Even when the platform is destroyed and rebuilt, no manual fixes are needed.
- The states of deploy, destroy and differences can be seen on top of the configuration. Where and what is happening can be followed on one screen.
- Only the Resource Graph and GitHub APIs are read. No extra cost and no always-running parts are needed.
  There is no endpoint for receiving notifications, so the configuration that stops while not in use ([ADR-0031](ADR-0031-portal-on-container-apps.en.md)) can stay as it is.
- Nested boxes can be read on a smartphone without scrolling sideways, and can be followed as they are with a screen reader and the keyboard.
  No component for calculating layout needs to be added to the distribution (NFR-MNT-04).
- The portal only needs to read. No permission to change Azure is added ([ADR-0009](ADR-0009-portal-requests-become-pull-requests.en.md)).

## Consequences

- "Real time" has a delay. Changes take a few seconds to a few minutes to show in Resource Graph.
  The run status is up to 15 seconds late.
- States are decided from per-stack information, so while apply is running, the elements of that stack all
  become "Deploying". The progress of each resource is supplemented by whether it has been created (Resource Graph).
- "Drifted" is also per stack. The diagram does not tell which resource differs. Check it in the run log.
  Showing it per resource would need a mechanism that keeps the plan result as an artifact, which the portal unpacks and reads.
  What we want to know from the diagram is "where to go and look", so that mechanism is not built.
- "Drifted" is the result as of the last check for differences. Drift detection runs daily, so it can be up to one day late.
- Peering lines are not drawn. A spoke is placed inside the box of the hub it connects to, and a label shows whether it is connected or waiting for connection.
  Connections that cannot be nested, such as hub to hub, are shown in the information when an element is selected.
- While GitHub cannot be reached, Deploying, Destroying and Drifted are not known. Only whether a resource exists in Azure is shown.
- Only kinds of resources whose meaning the platform knows are drawn. Not all of the users' resources are drawn.
