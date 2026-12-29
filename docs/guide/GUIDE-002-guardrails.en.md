---
id: GUIDE-002
title: Platform rules (guardrails) and exemptions
status: approved
updated: 2026-12-29
source_hash: "679cf708cefb"
---

# Platform rules (guardrails) and exemptions

In a vended subscription, you are Owner and can create resources freely.
However, Azure denies operations that go beyond the limits the platform has set (guardrails).
This guide explains what is denied, what to do when you are denied, and how to request an exemption when you really need something to go through.

## What guardrails are

They are Azure Policy assignments that platform administrators put on management groups.

- Even the Owner of a subscription cannot remove or change them.
- Resources that do not follow the rules are denied when they are created and when they are changed. Some settings are fixed automatically when a resource is created.
- The rules are the same in the configuration for verification (`free`) and in the configuration for production (`production`).

### Main rules

These apply to internal (`corp`) and internet-facing (`online`) landing zones. Of these, only "Old mechanisms" applies to
a place to try things (`sandbox`). What is denied there instead is connecting to other networks (peering with a VNet in another subscription, VPN,
ExpressRoute, and so on).

| Area | What is denied |
|:--|:--|
| Network | Subnets without an NSG. Subnets without a route table. Subnets with default outbound access. Rules that open SSH or RDP to the internet. IP forwarding on network interfaces. VNets that take addresses from anywhere other than the platform's address pool |
| Name resolution | Private DNS zones. However, the zones that AKS private clusters and PostgreSQL and MySQL flexible servers create for each cluster or server can be created (the zones you create are linked to the hub automatically) |
| Internal (`corp`) only | Public access to PaaS. Public IPs on network interfaces. VPN and ExpressRoute gateways |
| Encryption in transit | Storage accounts that do not allow HTTPS only. Old TLS versions |
| Encryption at rest | Virtual machine disks, container registries, Cosmos DB, and others that do not use customer-managed keys |
| By service | Settings that are not recommended for storage, Key Vault, SQL, App Service, Kubernetes, AI services, and others (access with shared keys, no network restrictions, and so on) |
| AI models | Placing publishers and models in Foundry other than the ones the platform has approved. At first, these are OpenAI and Microsoft models. To use others, send a question to platform administrators from the portal, with the reason you need them |
| Old mechanisms | Classic resources, unmanaged disks |

You can see all the rules that currently apply in the Azure portal under "Policy" → "Assignments", by selecting your subscription.

## When you are denied

The error is `RequestDisallowedByPolicy`. The message says which rule you hit.

```json
{
  "policyAssignment": {
    "name": "Enforce recommended guardrails for Customer Managed Keys",
    "id": "/providers/Microsoft.Management/managementGroups/alz-landingzones/providers/Microsoft.Authorization/policyAssignments/Enforce-Encrypt-CMK0"
  },
  "policyDefinitionReferenceId": "Deny-OsAndDataDisk-Cmk"
}
```

| Where to look | Meaning |
|:--|:--|
| `policyAssignment.id` | The assignment you hit. The part after `managementGroups/` is the management group, and the end is the name of the assignment |
| `policyDefinitionReferenceId` | Which policy in the assignment you hit. It may be missing (when the assignment has only one policy) |

First, think about whether you can follow the rule. Most of the time, adding a setting is enough to get through.

- Use a customer-managed key. Use a private endpoint. Disable public access.
- Attach an NSG to the subnet, and disable default outbound access (subnets created by the platform are already set up this way).
- Attach a route table to the subnet. You can use the route table `rt-<landing zone>-<region short name>` that the platform created
  (subnets created by the platform already have it attached. In configurations without a firewall, the route table is empty). Do not add a route with the destination `0.0.0.0/0` to the route table.
  If you do, traffic to the internet no longer goes through the firewall (the route the platform writes can no longer be added).

### Examples of settings that are not denied

The sample app (`samples/sales-portal/main.bicep`) deploys without being denied by any rule. The settings that are often hit are listed below.
If you run `az deployment group validate` before a deployment, you can check only whether it would be denied, without creating anything.

| Resource | Settings to add |
|:--|:--|
| Storage account | `allowedCopyScope: 'AAD'`, `allowCrossTenantReplication: false`, `encryption.requireInfrastructureEncryption: true`, and all of `blob`, `file`, `queue`, and `table` in `encryption.services` enabled with `keyType: 'Account'` |
| Blob service | Enable `containerDeleteRetentionPolicy` (keeps deleted containers) |
| Virtual machine | `securityProfile.encryptionAtHost: true` (encryption at host. The required feature is registered in vended subscriptions) |
| Virtual machine disk | Use a customer-managed key. If you do not, request an exemption (the example below) |

## Requesting an exemption

When you have a reason you cannot follow a rule, you can request to have that rule removed. An expiry date is optional.

### What to write

Write it in `exemptions` in the landing zone definition (`config/landing-zones/<landing zone name>.yaml`).

```yaml
exemptions:
  - name: disks-without-customer-key
    assignment: landingzones/Enforce-Encrypt-CMK0
    policies:
      - Deny-OsAndDataDisk-Cmk
    resource_group: rg-app
    category: waiver
    reason: A virtual machine for testing that holds no data that needs protection. Disks are encrypted with keys managed by Azure.
    expires: 2027-06-30
  # To exempt a Defender for Cloud recommendation
  - name: storage-shared-key
    mcsb:
      - 8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54
    resource_group: rg-app
    category: waiver
    reason: An old tool that has not been migrated yet connects with a shared key. Accepted until the migration is finished.
    expires: 2027-03-31
```

| Item | Required | What to write |
|:--|:--|:--|
| `name` | Yes | The name of this exemption. Lowercase letters, digits, and hyphens |
| `assignment` | Yes (not written when you write `mcsb`) | `<management group>/<assignment name>`. Copy it from `policyAssignment.id` in the error. The management group is `landingzones` for `alz-landingzones`, `corp` for `alz-corp`, and `root` for `alz` |
| `mcsb` | | Write this instead of `assignment` and `policies` to exempt a Defender for Cloud recommendation. The name (GUID) of the policy definition behind the recommendation. It applies at once to both v1 and v2 of Microsoft Cloud Security Benchmark, whichever of them contain that policy (in Azure, it becomes two exemptions with `-v1` and `-v2` added after the name). It is filled in when you request from the security screen of the portal |
| `policies` | | To exempt only part of the assignment, write the `policyDefinitionReferenceId` from the error. If omitted, the whole assignment is exempted. Write it whenever you can |
| `resource_group` | | Limits the exempted scope to this resource group. If omitted, the whole subscription. Write it whenever you can. Create the resource group first |
| `resource` | | Limits it further to one resource. In the form `Microsoft.Storage/storageAccounts/<name>`. It can be used only for resources that already exist |
| `category` | Yes | `waiver`: you accept, knowingly, that the resource does not follow the rule. `mitigated`: the purpose of the rule is met in another way |
| `reason` | Yes | Why it is needed. For `mitigated`, also write how the purpose is met |
| `expires` | | The expiry date. It is in effect until the end of this day (Coordinated Universal Time; 9:00 a.m. the next day in Japan time). If omitted, it is in effect until you request its removal. If it is temporary, set one |

### How to submit

In the portal, choose "Policy exemption" under "Requests", and a form with the items above opens.
You can also open it from "Request an exemption" on the compliance screen and from "Request an exemption for this recommendation" on the security screen.
The request becomes a pull request (PR) that changes the definition.

1. Fill in the items above in the form, and submit the request. Before it is submitted, the portal checks the following, and tells you, field by field, what does not match.
   - Whether the target assignment is in the platform. Whether the target policies (`policies`) are in that assignment (an assignment of only one policy takes none).
   - Whether the resource group and resource are in the subscription (make them first).
   - Whether the MCSB policies (`mcsb`) are in MCSB.
   - Whether the expiry is a date that has passed.
2. Automated checks verify how it is written, and that the target assignment and policies exist. If a name is wrong, the check fails and shows a list of names you can write.
3. A platform administrator checks the reason, scope, and expiry date (if you set one), and approves it.
4. Once approved, it is applied to Azure in a few minutes. Right after it is applied, you may still
   be denied for a short time. If so, wait a few minutes and try again.

### When the expiry date comes

This applies only to exemptions with an expiry date. Those without one are in effect until you request their removal.

- From 30 days before the expiry date, platform administrators are notified. For the person responsible (`owner`), it appears in
  "Notices" on the portal's home screen. If the platform settings send scheduled notifications by email as well
  (`notifications.email`), it also arrives by email.
- To keep it, submit a request that changes `expires`. It needs approval again.
- After the expiry date, the exemption is removed and the rule applies again.
  Existing resources are not deleted, but changes to them are denied, and they are shown as resources that do not follow the rules.
- When you no longer need it, submit a request that removes the item (the same applies to exemptions without an expiry date).

## Frequently asked questions

### Why can't I create exemptions myself?

Even the Owner of a subscription does not have the right to remove the rules of a management group.
This is so that who exempts what, and until when, is kept as a record of requests.
Policies that you assign yourself to your own subscription can be handled by you.

### What happens to resources that already exist?

Resources that existed before a rule was made, and resources whose exemption has expired, are not deleted.
They are shown as resources that do not follow the rules, and the next change to them is denied.

### What scope should I request?

Keep it as narrow as you can. Requests limited to one resource group and one policy are approved faster.
For requests that exempt a whole subscription or a whole assignment, write why that is needed.
