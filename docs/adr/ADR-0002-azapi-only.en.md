---
id: ADR-0002
title: Use only the azapi provider for Terraform
status: approved
updated: 2026-12-19
source_hash: "16ec2c3d5130"
---

# ADR-0002: Use only the azapi provider for Terraform

## Context

There are several ways to create Azure resources with Terraform: `azurerm`, `azapi`, and Azure Verified Modules (AVM).
When they are mixed, even resources of the same type differ in how they are written, how retries behave, and which API versions are supported.

## Decision

- Resources are created and read only with `azapi`.
- The exception is the `alz` provider. It is used only as a data source that reads the ALZ policy library. It does not create resources.
- Another exception is the `msgraph` provider (made by Microsoft). It is used only to create and read Entra ID objects (team groups, app registrations)
  ([ADR-0038](ADR-0038-teams-in-entra.en.md)). It is not used for Azure resources.
- One more exception is the `fabric` provider (made by Microsoft). It is used only to create Microsoft Fabric workspaces and their roles
  ([ADR-0054](ADR-0054-data-service.en.md)). The Fabric capacity is an Azure resource, so it is created with `azapi`.
- The last exception is the `databricks` provider (made by Databricks). It is used only to create the settings inside Databricks (places for data, permissions,
  compute, and network rules) ([ADR-0055](ADR-0055-databricks-service.en.md)). The workspace is created with `azapi`.
- External modules such as AVM are not used.

## Reasons

- We write the Azure Resource Manager API as it is, so new features (such as AVNM IPAM) can be used without waiting for the provider to support them.
- Retry conditions can be set per resource. This makes it easier to finish in a single apply.
- The ALZ library needs logic that resolves the inheritance and overrides of definitions. If we built it ourselves, we could not keep up with ALZ updates, so we leave it to `alz`.

## Consequences

- We manage API versions and the shape of request bodies ourselves. The versions are reviewed regularly.
- What `azapi` cannot create (Entra ID objects) is created with `msgraph`. Like `azapi`, `msgraph` writes the API as it is,
  so the shape of request bodies and retry conditions are handled in the same way. What seeding creates (the app registration for signing in to the portal)
  is created by calling Microsoft Graph outside Terraform.
