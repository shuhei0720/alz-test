---
id: OPS-005
title: End-to-end check (mock users and a sample app)
status: approved
updated: 2026-12-29
source_hash: "b17df954aa24"
---

# End-to-end check (mock users and a sample app)

The procedure and results for checking, from the user's position and in the live environment, the whole path from request to use, checking cost and compliance, exemptions, and decommissioning (NFR-TST-05).
The decisions are in [ADR-0019](../adr/ADR-0019-mock-users-and-sample-apps.en.md).

## 1. Roles and tools

| Role | What plays it | Permissions |
|:--|:--|:--|
| User (the development team of the sales portal) | The app `web` of the team `sales-portal` (`config/teams/sales-portal.yaml`) | Only the roles given with `access` in the landing zone definition |
| The user's pipeline | The workflow "Samples" (`.github/workflows/samples.yaml`). It runs in the GitHub environment `sample-sales-portal` and signs in with the federated credential of the app `web` | Same as above |
| The user's workload | `samples/sales-portal/main.bicep` (one virtual machine, and storage used only through a private endpoint) | The managed identity of the virtual machine can read and write the data of that storage |
| Platform administrator | Approval in the portal, and the vending pipeline | |

## 2. Scenario

| Step | Operation | What to check |
|:--|:--|:--|
| 1. Request | Put the team's app and the `access` of the vending (`application: sales-portal/web`) in a pull request. If the app was created again, write its application ID in `samples/sales-portal/app.yaml` ([about the sample app](../../samples/README.en.md)) | The vending pipeline creates the app and the permissions |
| 2. Deploy | Start "Samples" with `deploy` | It can be deployed with only the user's permissions, without being denied by the guardrails |
| 3. Use | The check in the same workflow (runs `check.sh` inside the virtual machine with Run Command) | The table below |
| 4. Cost and compliance | The portal dashboards and recommendations | The cost, recommendations and non-compliance of the sample resources are visible |
| 5. Exemption | `exemptions` in the definition (encrypt disks with a key managed by Azure) | The deployment goes through because of the exemption (without the exemption, it is denied in the preflight validation) |
| 6. Clean up | Start "Samples" with `destroy` | The whole resource group is deleted |
| 7. Decommission | Write `decommissioned: true` in the landing zone definition, then revert it | It moves to the decommissioned management group, and creating new resources is denied. Reverting it puts it back |

What is checked inside the virtual machine (judged by `samples/judge.py`):

| Check | Pass condition |
|:--|:--|
| The web server is running | `http://localhost:8080/` responds |
| The storage name resolves to a private address | The platform policy has registered the record in the Private DNS zone in the hub |
| The managed identity can write to the storage | A blob can be written through the private endpoint (201) |
| What was written can be read | The same content is returned |
| It cannot go out to the internet freely | `https://www.microsoft.com` cannot be reached |

## 3. Results

<!-- Add the date and result of each run, newest first. -->

### End-to-end check on 2026-12-20 (`production`)

"Samples" was run from `deploy` to `destroy` with the permissions of the team's app `web` (the `production` configuration, with the firewall, DNS proxy
and DDoS protection).

| Check | Result |
|:--|:--|
| Deployment (a virtual machine, and storage used only through a private endpoint) | Went through in about 2 minutes, without being denied by the guardrails (the only exemption is the one in `exemptions` in the definition) |
| The web server is running | OK |
| The storage name resolves to a private address | OK (through the DNS proxy of the firewall, to the address of the private endpoint in `snet-data`). The policy `Deploy-Private-DNS-Zones` registered it about 10 minutes after the private endpoint was created |
| The managed identity can write to the storage | OK (201) |
| What was written can be read | OK |
| It cannot go out to the internet freely | OK (the firewall stopped it) |
| Clean up | `destroy` deleted the whole resource group |

- DNS registration by policy takes a while after creation (DeployIfNotExists runs after the creation). `check.sh` waits up to 15 minutes for name resolution

### Preflight validation on 2026-12-20 (before the deployment)

Before deploying with the user's permissions, the sample was put through deployment preflight validation (`az deployment group validate`) with the permissions of a platform administrator.
Preflight validation also evaluates deny policies.

| What was found | Action |
|:--|:--|
| The storage was denied by 5 rules of the guardrail `Enforce-GR-Storage0` (copy scope, service encryption, cross-tenant replication, infrastructure encryption, container delete retention) | The sample was fixed, and examples of how to write it without being denied were added to the user guide ([GUIDE-002](../guide/GUIDE-002-guardrails.en.md)) |
| The virtual machine was denied by the encryption-at-host rule of the guardrail `Enforce-GR-Compute0`. Enabling it requires registering the feature `Microsoft.Compute/EncryptionAtHost` on the subscription, but vending did not register it | A gap in the platform. Vending was changed to register the feature |
| B-series virtual machines could not be created because the subscription's core quota was 0 | The sample was changed to `Standard_F1als_v7`, which has quota |
