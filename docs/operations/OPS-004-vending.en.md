---
id: OPS-004
title: Vending procedures
status: approved
updated: 2026-12-31
source_hash: "2bc708d52bbf"
---

# Vending procedures

How to vend subscriptions to users, change them, decommission them, and cancel them, and how to register teams and apps.
The design is in [DES-006](../design/DES-006-vending.en.md) and [DES-008](../design/DES-008-teams.en.md).

Normally, users request in the portal and platform administrators approve in the portal. The PRs described here are created and merged by the portal
("Approve a request" below). Until the initial setup of the portal is done, and for operations that have no request (such as cancellation), a platform administrator submits the PR.

## Approve a request

1. The portal home shows "n requests are waiting for you". Open "Requests".
2. Open the request and check "Changes" (current state and the requested content), the reason for the request, and the check results.
3. Press "Approve". The PR is merged, and the workflow "Vending" applies only that vending.
   The request screen changes from "Applying" to "Done".
4. If it cannot be accepted, press "Reject" and write the reason. The requester can see the reason. The PR is closed.

| What happens | What to do |
|:--|:--|
| It stays at "Check failed" | Read "Why … failed" under the failed check in the list of checks (if nothing is shown, open that check in GitHub and look at the log). If the content of the request is the cause, reject it with the reason. If it is a temporary failure (such as a 503 from Azure), rerun the check in GitHub |
| It became "Apply failed" | The request screen shows what failed, why, and what to do next (it also arrives as a GitHub Issue). If the failure was temporary, the pipeline retries by itself after a few minutes (up to twice). If that does not start, press "Retry what failed". If the failure was temporary, it goes on from where it stopped and becomes "Done". If it fails at the same place again, read the reason, and if the content of the request is the cause, submit a corrected request for the same target and approve it. Even without a retry, when the daily scheduled run (03:37) succeeds, it is applied and becomes "Done" |
| Approval shows "Could not merge the pull request" | After the request, the same file was changed by another PR. Reject it and ask the requester to submit again |
| A vending request that uses an existing subscription | Before approval, run the two commands shown under "Prepare the subscription before you approve" on the request page in Azure Cloud Shell (the values are filled in; they are the same as steps 1 and 2 of "Vend (use an existing subscription)" below). If they are not done, the portal refuses the approval and tells what is not done (the management group, or the owner assignment). Do them, then press "Approve" again |
| The first request for "Data services" in the company | Before approval, do what "Set up Microsoft Fabric once before you approve" on the request page says. A Global Administrator or a Fabric Administrator with a work account opens Fabric once, and runs the command shown there in Azure Cloud Shell. A personal Microsoft account cannot do it. If you approve before this is done, applying stops when it creates the workspaces. Do the setup, then press "Retry what failed" |
| The first request for "Databricks service" in the company | Approve when a Global Administrator of Entra ID can work on it right away with a work account (a personal Microsoft account cannot open the Databricks account console). About 10 minutes after the approval, the request page shows "Do the first setup of Databricks now" and the steps with the values filled in. It takes about 5 minutes, and applying goes on by itself afterwards. If step 1 says "Unable to view page" (no permission), just go on to step 2. After an hour, applying stops for now. Do the setup, then press "Retry what failed" |
| A request for the AI services shared by the company | It can be created only in a configuration with a firewall. The fixed cost is about 160,000 yen a month (113,000 for the AI gateway, 9,000 for the registry, 37,000 for the core), so check with the requester whether some parts can be left out. It takes about 1 hour (up to about 2 hours) until it can be used |

Do not merge or close request PRs directly in GitHub. If you merge one, the portal's records do not show who approved it.
If you close one, the portal treats it as rejected.

## Prerequisites

| What you need | How to check |
|:--|:--|
| The platform is deployed | "Verify" in [OPS-002](OPS-002-landing-zone-lifecycle.en.md) |
| In the last run of the workflow "Landing zone" on `main`, `bootstrap` succeeded (the vending identity exists) | Actions in GitHub |

## Vend (use an existing subscription)

When you approve a request in the portal, you do not need to rewrite the commands of steps 1 and 2. The request page
shows them with the values filled in (only to platform administrators, until the approval). Use the steps below when
you open a PR without the portal, and when you want to check what the commands do.

1. Check that the subscription is under the top-level management group (`<root_id>`).
   New subscriptions are placed there by default. If it is somewhere else, move it.

   ```bash
   az account management-group subscription add --name <root_id> --subscription <subscription ID>
   ```

2. Assign Owner of that subscription to the vending identity. An owner of the subscription does this, only once.

   ```bash
   principal=$(az identity show --name id-<root_id>-cicd-vending \
     --resource-group rg-<root_id>-control-<region short name> \
     --subscription <always-on part subscription ID> --query principalId -o tsv)
   az role assignment create --assignee-object-id "$principal" --assignee-principal-type ServicePrincipal \
     --role Owner --scope "/subscriptions/<subscription ID>"
   ```

3. Submit a PR that adds the definition file `config/landing-zones/<name>.yaml`. Put only the definition file in the PR
   (together with other changes, the platform pipeline also runs). How to write it is in
   chapter 2 of [DES-006](../design/DES-006-vending.en.md). To check locally, run the following.

   ```bash
   uv run alzkit validate --strict
   ```

4. The workflow "Vending" creates a plan for only that vending. Check it in the summary of the job "<name> / Plan".
5. Merge. "Vending" applies only that vending and runs the live specs.
   The platform pipeline does not run. It does not touch other vendings either.
   A `corp` VNet is connected to the hub 1 to 2 minutes after apply. The tests wait until it is connected.

## Vend (create a new subscription)

The apply after the merge goes in two phases. It first creates only the subscription, waits until the role of the
creating identity (the vending identity) has taken effect, and then applies the rest. The wait is at least two and a half
minutes, and can be about 100 minutes (live, the role took effect within 35 minutes on 2026-12-25 and within 3 minutes on 2026-12-26). The step "Wait for the new subscription" of the job "<name> / Apply" shows the progress
(the reason is in chapter 4 of [DES-006](../design/DES-006-vending.en.md)).
On 2026-12-26 it was verified live (Microsoft Customer Agreement) that the flow goes from the merge to the live tests in
one run (14 minutes).

When Azure refuses to create the subscription (the billing review `PurchaseNeedsReview`, or too many in a short time), the job stops after
about 5 minutes and is not run again automatically, because asking again makes the wait longer. Do one of the following.

- **In a hurry**: switch to a subscription prepared in advance. In the portal, submit a request that changes this landing zone
  and put the ID in "Existing subscription". The preparation before the approval is the same as in "Vend (use an existing subscription)" above.
  On 2026-12-31 it was verified live that the apply after the switch succeeds.
- **To create a new one**: contact Azure support from <https://aka.ms/AccountReview>. Once it is allowed, press
  "Retry what failed" on the page of the request.

Do the following once, at the start.

If you chose "Billing scope for new subscriptions" in the initial setup screens, this is already done. If not, do the following 2 things.

1. Write `new_subscriptions: true` in `config/platform.yaml` (as a PR; it cannot be changed from the portal).
2. An owner of the billing scope runs seeding once, passing the ID of the billing scope. The vending identity (`id-<root_id>-cicd-vending`) gets
   a role that can only create subscriptions in the billing scope. The ID is kept in a tag of the state resource group, so it is not needed from the second time.
   Do not make billing IDs public. Do not write them in the repository or in Issues.

   ```bash
   uv run alzkit seed apply --billing-scope <billing scope ID>
   ```

   | Agreement | Form of the billing scope ID |
   |:--|:--|
   | Microsoft Customer Agreement (invoice section) | `/providers/Microsoft.Billing/billingAccounts/<ID>/billingProfiles/<ID>/invoiceSections/<ID>` |
   | Enterprise Agreement (enrollment account) | `/providers/Microsoft.Billing/billingAccounts/<ID>/enrollmentAccounts/<ID>` |

After that, if `subscription_id` is left out of the definition file, a subscription named `<root_id>-<vending name>` is created.
The steps are the same as 3 to 5 above.

A newly created subscription gets its budget, and the notifications of that budget, two to three days after it is
created. Azure does not allow a budget on a new subscription for up to 48 hours. The daily scheduled run creates it
after those 48 hours, so there is nothing to do.

The portal also shows its costs as 0 for one to two days after it is created. That is the time until the new
subscription appears in the Azure cost data. The cost page of that subscription says "No costs yet".

## Change

Submit a PR that changes the definition file, and merge it. The items that can be changed, and what happens when they change, are in
the table in chapter 2 of [DES-006](../design/DES-006-vending.en.md).

- The VNet size (`size`) can be enlarged (by making the number smaller) but not reduced. When it is enlarged, Azure either extends it in place or
  adds a separate range. The firewall IP groups and the GatewaySubnet routes follow in the same deployment ([ADR-0046](../adr/ADR-0046-vnet-growth.en.md)).
- Subnets can be added anywhere in the list. Azure picks the range from free space.
- To change the Defender for Cloud plans, write all the plans you want on in `defender_plans`
  (what you write replaces the platform-wide default). Removing the line goes back to the platform-wide default.
  Plans that are removed go back to the free tier, and the cost of those plans stops.

## Add, extend, and end policy exemptions

To allow something that the platform policies deny, write it in `exemptions` of the definition file.
How to write it is in chapter 2 of [DES-006](../design/DES-006-vending.en.md), the approach is in 3.8 of [DES-003](../design/DES-003-governance.en.md), and
the explanation for users is in [GUIDE-002](../guide/GUIDE-002-guardrails.en.md).

1. Check the target assignment and the policy in it. The deny message (`RequestDisallowedByPolicy`) shows
   the assignment ID (`policyAssignment.id`) and the policy reference ID (`policyDefinitionReferenceId`).
2. Submit a PR that adds an item to the definition. `assignment` is `<management group>/<assignment name>`
   (`<root_id>-landingzones` in the ID becomes `landingzones`, and the top level is `root`).
   Make the scope as narrow as possible (a resource group, or a single resource). Create the resource group and resource first.
3. In the plan of the PR, check the exemption that will be created. If you write an assignment that does not exist, or a policy that is not in the assignment, the plan fails.
   A request in the portal refuses these before it is submitted, as well as a resource group or resource that does not exist, a policy that is not in MCSB, and an expiry that has passed.
4. If the reason and the expiry date (if one is set) are reasonable, merge. The workflow "Vending" applies it only to that vending. It takes effect right after it is created.

- To extend, submit a PR that rewrites `expires`. To remove the expiry date, delete `expires`.
- To end it, submit a PR that deletes the item.
- For items with an expiry date, when the date is within 30 days, the daily run notifies with an Issue (label `exemptions`). After the date passes, it stops taking effect, and
  in the next run, the exemption itself is deleted too. When the item is extended or deleted, the next day's run closes the Issue.
- To check locally, run `uv run alzkit policy exemptions`.

## Buy reservations

Users submit the portal request "Reservation purchase" ([DES-007](../design/DES-007-portal.en.md) 10.7). To submit by hand,
add an item to `purchases` in the definition file. How to write it and the kinds handled are in chapter 9 of [DES-006](../design/DES-006-vending.en.md), and
the approach is in [ADR-0037](../adr/ADR-0037-reservation-purchases.en.md). Reservations cannot be canceled, so always check the following before approving.

1. In the "Estimate" on the request screen and in the plan check of the PR (`tests/plan/test_purchases.py`), look at the total estimate of the new purchases. If it exceeds the limit
   (`purchases` in `config/settings.yaml`), the check fails. Combinations of SKU, term, and payment option that
   cannot be bought in the catalog also fail here.
2. Read the reason. Can it be said that the resources will keep being used for the whole term? Does the quantity (number of machines, vCores, CUs, PTUs, and so on) not exceed what is running now?
3. If it is reasonable, merge. The workflow "Vending" buys it with the purchase stack, after the vending stack.
   Right before buying, it checks the limit again with an Azure quote.

- For a request that creates a new subscription, the subscription does not exist at the time of the PR plan, so the purchase does not appear in the plan.
  After the merge, it checks the limit with a quote before buying. Before approving, read the reason and the quantity especially carefully.
- Items that have been bought can neither be changed nor deleted (the plan check refuses). Returns and exchanges are done by a platform administrator in
  "Reservations" in the Azure portal. Even after a return or exchange, keep the item in the definition as it is (deleting it makes the check refuse).
- An item that stopped without buying because it would exceed the limit keeps failing in the daily run. Review the limit, or delete the item from the definition
  (items that have not been bought yet can be deleted).
- The role that reads reservations can only be given at tenant scope, so the pipeline does not check the purchased reservations themselves.
  Look for the name `<root_id>-<vending>-<item>` in "Reservations" in the Azure portal to check.

## Add, change, and end teams and app registrations

A team is written in `config/teams/<name>.yaml`, and its app registrations in `applications` of the same file. How to write them and what
happens when they change are in chapters 2 and 7 of [DES-008](../design/DES-008-teams.en.md), and the approach is in [ADR-0038](../adr/ADR-0038-teams-in-entra.en.md).
Creating and changing teams, and adding and changing app registrations, are normally requested by users in the portal (on approval, it proceeds from step 3 below).
A platform administrator may also submit a PR. To end a team or an app registration, a platform administrator submits a PR.

1. Submit a PR that adds or changes the team file. Team administrators are written as the UPNs or object IDs of people in the tenant.
2. To give a team permissions on a vending, write `team: <name>` in `access` of the landing zone definition (it can be the same PR).
   To give them to a team app (such as deployment from GitHub Actions), write `application: <team>/<app>`.
3. When the checks pass, merge. The workflow "Vending" creates the groups and app registrations with the `entra` stack, and
   then assigns roles with the vending stack.
4. Members are added by the team administrator on the "Teams" screen of the portal (no request is needed). Platform administrators can also add and remove members.

- To end a team or an app registration, first remove it from `access` of the landing zone definitions. When a group is deleted, its members do not come back.
- Ending a team or an app registration (deleting it from the file or from `applications`, or renaming the team) is stopped by the plan check.
  In the same PR, write `msgraph_resource.team["<team>"]` or
  `msgraph_resource.application["<team>/<app>"]` with an expiry date in `config/destroy-allowlist.yaml` (chapter 7 of [DES-008](../design/DES-008-teams.en.md)).
- If an app registration is ended and brought back with the same name within 30 days, the application ID is new. Ask the side that uses it to fix its settings.
- When an app registration needs API permissions and consent, such as for Microsoft Graph, a platform administrator grants them in the Microsoft Entra admin center.

## Create accounts, reset passwords, and end accounts

Accounts for people who join a team are requested by the team administrator in the portal (10.6 of [DES-008](../design/DES-008-teams.en.md)).
They do not become PRs.

1. On the request screen of the portal, look at the display name and the sign-in name, and approve or reject. Check with the requester whose account it is.
2. On approval, the requester receives the account. The portal creates the account and shows the initial password only to the requester.
   The password is not shown to platform administrators.
3. If the request becomes "Apply failed", an account with the same sign-in name was created elsewhere before it was received. Have the requester decide
   whether to use that account or to submit again with another name.

- The sign-in name (including the domain) is decided when the request is submitted. Even if `user_domain` in `config/platform.yaml` is changed,
  requests already submitted are created with the previous domain.
- If the password could not be received, or the person forgot it, reset that person's password in "Users" in the Microsoft Entra admin center, and
  have them change it at the first sign-in. The portal cannot change accounts it has created.
- To end an account, first remove the person from the team, then delete the account in the Microsoft Entra admin center.
- Guests are not invited in the portal. When needed, invite them with "Invite external user" in "Users" in the Microsoft Entra admin center
  (in the verification tenant, the invitation itself is refused; chapter 8 of [REQ-001](../requirements/REQ-001-requirements.en.md)).

## Decommission

Submit a PR that adds `decommissioned: true` to the definition file, and merge it.
The subscription moves to the management group for decommissioned subscriptions. Resources are not deleted. New resources can no longer be created.

To undo it, delete that line.

## Cancel

Delete what was created for the vending (role assignments, budgets, VNets, memberships, links, and the sets of AI services, data services and
Databricks with the data in them). The subscription itself is not deleted; it goes back directly under the top-level management group.

1. Check that no user resources remain in the VNet (if any remain, deleting the VNet fails). If there is a set of AI services,
   data services or Databricks, also check that it holds no data you want to keep (it is deleted with the whole set).
2. Submit a PR that adds `removed: true` to the definition file. Do not delete the file.
3. Merge. The workflow "Vending" deletes what belongs to that vending and checks that nothing remains.
4. The Owner assignment of the vending identity remains. If the subscription will be used for something else, delete it.
5. The definition file can be deleted at any time after the deletion has finished.

If the file is deleted without writing `removed: true`, the plan check fails for a vending that has a VNet, a set of services or a newly created subscription
(to prevent deleting it by mistake).
Restore the file and do it again with the steps above.

## Verify

The "Ledger" of the portal lists all vendings. Find drift with the status and the "Misplaced" mark.

| Shown in the ledger | Meaning and what to do |
|:--|:--|
| To be created | There is a definition, but no subscription in Azure (or it cannot be found). If it is being created new, look at the result of the workflow "Vending". If `subscription_id` is written, check that the ID is correct |
| Misplaced | The subscription is not in the management group that the definition decides. Running the vending pipeline moves it back. If someone moved it in Azure, check that too |
| Disabled | The subscription is disabled in Azure (expired, payment problems, and so on). Check the Azure billing |
| Cancelling | The definition has `removed: true`. When it is finished, the definition file may be deleted |
| Decommissioned | The definition has `decommissioned: true`. Keep the definition file. To delete it, do "Cancel" first |

Saving as CSV keeps the filtered rows locally, with all fields.

```bash
uv run pytest --live tests/spec/test_landing_zones.py                      # all vendings
uv run pytest --live tests/spec/test_landing_zones.py --instance <name>    # just one
```

## Troubleshooting

| What happens | Cause and what to do |
|:--|:--|
| Placement (`placement`) keeps failing with `AuthorizationFailed` | The vending identity is not an owner of that subscription. Do step 2 above, and rerun the job |
| The apply of a landing zone that creates a new subscription stops with "払い出し用の ID の、このサブスクリプションでの権限（所有者）が、効いていません" | Right after creation, Azure can be slow to apply the role. Wait a while and rerun the failed job (the subscription that was created is used as it is). If it happens on one created earlier, check that the Owner role of the vending identity has not been removed |
| A newly created landing zone has no budget | Azure does not allow a budget for 48 hours after creation. The daily scheduled run (the "Landing zone" workflow) adds it after that. If it is still missing after three days, look at the result of that run |
| Subscription creation fails with `SubscriptionCountReachedLimit` | The account's limit on the number of subscriptions. Ask Azure support to raise it, or use an existing one |
| A plan check fails with "deletion without permission" | The cancellation does not include the permission to delete. Step 2 of "Cancel" above |
| The plan fails with `Resource not found` (`data.azapi_resource.exempted_assignment`) | The `assignment` of an exemption names an assignment that does not exist. Compare the management group and the name with the assignment ID |
| The plan fails with `Resource precondition failed` (policies has names that are not in the assignment) | `policies` has a reference ID that is not in that assignment. The message lists the names that can be written |
| Creating an exemption keeps failing with `ResourceGroupNotFound` | The resource group in `resource_group` does not exist yet. Create it first |
| A live spec fails with "the exemptions do not match the definitions" | An exemption from a platform policy was created without going through a definition. Delete it, or write it in a definition |
| Membership in a network group goes into the failed state (`Failed`) | It was added while another operation was changing the VNet. Rerun the job (it is recreated) |
| A user trying to create a VNet is refused with `RequestDisallowedByPolicy` (`Deny-VNet-Without-Ipam`) | This is the correct behavior. VNet addresses come from the platform pool. Add it to `networks` in the definition and request it |
| Deleting a VNet fails with `InUseSubnetCannotBeDeleted` or similar | User resources remain. Clean them up, then rerun the job |
| A purchase plan check fails with "cannot get the reservation price" | The SKU is not in the catalog, or a term or payment option that cannot be chosen for that SKU is written. Fix it as the message says |
| A purchase plan check fails with "exceeds the limit" | The total of the new purchases exceeds the limit. Reduce the quantity, or change the limit in the platform configuration |
| A purchase plan check fails with "items that have been bought can neither be changed nor deleted" | An item that was bought was changed or deleted. Put it back. To buy more, add a new item |
| The team plan fails with "some people are not in the tenant" | Someone who is not in the tenant is written as a team administrator. Fix the spelling, or create the account first |
| Creating an app registration keeps failing with "Another object with the same value for property uniqueName already exists" | An app registration that the platform created was deleted by hand in the Microsoft Entra admin center (it remains in the deleted items, and the same name cannot be created). In "App registrations" → "Deleted applications", permanently delete `<root_id>-app-<team>-<app>`, and rerun the job |
| The apply of teams fails with 403 (`Authorization_RequestDenied`) on `DELETE …/directory/deletedItems/<ID>` | An app registration that an earlier platform deleted remains in the deleted items. When the platform is removed completely and built again, the directory identity is new and cannot delete what the earlier identity owned. Run seeding again and it deletes them (`uv run alzkit seed apply`). In a hurry, permanently delete it by hand as in the row above. Then rerun the job |
| A team group that the platform created was deleted by hand in the Entra admin center | The next apply recreates it with the same name (the object ID is new). The next apply of the vending assigns the roles of the vending to the new group. The members do not come back, so the team admins add them again in the portal |
| The apply of teams keeps failing with 403 (`Authorization_RequestDenied`) on `GET …/groups/<ID>` | A team group was deleted by hand, and the directory identity has no permission to read groups (`Group.ReadBasic.All`; an environment seeded before 2026-12-22). Run seeding again (`uv run alzkit seed apply`). The added permission takes about 30 minutes to take effect (30 to 35 minutes in the live environment). Wait, then rerun the job |
| Team members cannot be changed in the portal (403) | The portal identity is not an owner of that team's group (the portal identity was recreated). The owner is set only when the group is created. In the Microsoft Entra admin center, add the portal identity (`id-<root_id>-portal`) as an owner of the group `<root_id>-team-<team>` |
| The purchase apply keeps failing with `AuthorizationFailed` | The purchase identity does not have the reservation purchaser role. Check that the vending stack succeeded first, and rerun the job |
