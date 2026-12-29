---
id: GUIDE-001
title: Using the portal
status: approved
updated: 2026-12-29
source_hash: "ab67dcf7a473"
---

# Using the portal

The self-service portal is the front desk for people who use the Azure platform.
You can check the state of your own subscriptions, and look up the platform's rules and how to use it.

This guide describes only the features that are available now.

## Sign in

Sign in with your company account (Microsoft Entra ID). There is no ID or password just for the portal.

- When you open the portal, you are taken to the sign-in screen. Choose the account you normally use for Azure and Microsoft 365.
- After a while without use, the first page takes a little time to show. This is because the portal is stopped while it is not used, to keep costs down.
- To sign out, use the link in "Profile" on the right of the screen.

## What you can see on the home screen

### Notices

If your subscriptions have high-risk items, they appear in "Notices" on the home screen.
The platform checks regularly (normally every Monday morning).

- What appears is Defender for Cloud recommendations with severity "High", and noncompliance with policies that platform administrators have marked as important.
  For vended subscriptions, policy exemptions whose expiry date is within 30 days, or has passed, also appear.
  For platform administrators, what the pipelines do not clean up after a part is switched (clean-up) also appears.
- Items that were not in the previous notices are marked "New" and listed first. After them come exemptions that are close to their expiry date.
- Pressing an item opens "Security" or "Compliance" for that subscription. The steps to fix it are there.
  For an exemption, the exemption ledger opens. If you still need it, submit a request to extend the expiry date; if not, submit a request to remove it.
  For a clean-up, the document with the steps opens.
- Depending on the platform settings, the same content also arrives by email. The sender is an address that starts with `DoNotReply@`, and you cannot reply to it.
  It may go to your junk mail folder.
- If there are no high-risk items, "Your subscriptions have no high-risk items." is shown.

### Your subscriptions

The subscriptions on which you have an Azure role are listed. Each card shows the following.

| Shown | Meaning |
|:--|:--|
| Name | The name decided at vending. Below it, the management group it is placed in |
| Vended / Platform | Whether it was vended to users, or is used by the platform itself |
| Name and ID in Azure | The official name and ID, used in the Azure portal and in questions |
| Owner / Contributor / Reader | Your permission on that subscription |
| Cost this month, score, noncompliance, recommendations | The current figures for that subscription. For details, see "View costs and compliance" |

Pressing "Open in the Azure portal" opens that subscription in the Azure portal.

### Permission rules

No permissions are defined just for the portal. It reads Azure roles as they are.

| Azure role | How the portal treats it |
|:--|:--|
| Owner, Contributor | You can see the subscription. You can submit requests for that subscription |
| Other roles (such as Reader) | You can see the subscription. You cannot submit requests |
| No role | It is not shown |

- Roles on the whole subscription are counted. Assignments to groups you belong to are counted too.
- Roles only on resource groups or resources are not counted.
- When a role is added or removed in Azure, the portal reflects it in about 5 minutes.

### When a subscription is not shown

Check the following in order.

1. In the Azure portal, does "Access control (IAM)" of that subscription include you, or a group you belong to?
2. Is the role on the subscription, not on a resource group?
3. Have 5 minutes passed since the role was added?

If it is still not shown, contact a platform administrator with the subscription ID.

## View costs and compliance

On the home screen, in "Your subscriptions", press the name or "See costs and compliance" to open the screen for that subscription.
"Costs" in the top menu shows the platform costs and the share charged to you.

While the platform is not deployed, neither is shown.

### Summary

Four tiles are lined up at the top of the screen. Pressing one switches to its content.

| Tile | Meaning |
|:--|:--|
| Cost this month | The costs so far this month. If a budget is set, the percentage of the budget |
| Secure score | The protection score (%) that Defender for Cloud gives. Higher is better |
| Policy noncompliance | The number of resources that do not meet the platform's rules (policies) |
| Recommendations | The number of suggestions that Azure Advisor makes |

### Costs

- You can switch between "This month" and "Last month".
- Below "Costs so far", the increase or decrease compared with the same day of the previous month is shown.
- "Month-end forecast" is the costs so far stretched to the number of days in the month. If there is a budget, a comparison with the budget is shown too.
- The bar chart shows daily costs. Hover over a bar with the mouse, or press it with a finger, to see that day's amount.
  You can also select the chart and move with the left and right arrow keys. "Show as a table" shows the same content as a table.
- "Breakdown" can be switched between service, resource group, resource, and tag.
  Tags are grouped by the tags currently on the resources.
- "Allocated platform costs" is the amount of the platform costs allocated to this subscription ("Platform costs and shares" below).

Costs take time to read from Azure. After a while when no one has looked, "Calculating" is shown.
In about 1 minute, the display switches to the figures automatically. The results that were read are reused for 6 hours, so they may differ a little from the figures in the Azure portal.

### Security

The Defender for Cloud secure score and the things worth fixing (recommendations) are listed in order of severity, highest first.
Below the score, the history of the score is shown (the scores on the days the platform checked regularly; "Show as a table" shows them as a table of numbers).

- Opening an item shows the description, the steps to fix it, and the affected resources. Pressing the name of a resource opens it in the Azure portal.
- Fixing items marked "Meeting all of this control adds +○ points" first raises the score faster.
  Points are given per control (a group of points). They increase only after everything in the group has been fixed.
- Names, descriptions, and steps are shown in the language of the screen. Those for which Azure has no Japanese text are shown in English.
- Items that you accept knowingly can be requested from "Request an exemption for this recommendation" inside the opened item.
  A form with the original policy filled in opens. Items that are in both v1 and v2 of the Microsoft Cloud Security Benchmark are exempted together.
- Items that say "This does not come from a policy" (such as vulnerability findings) cannot be exempted by request. Fix them, or ask a platform administrator for advice.
- Things that another mechanism of the platform already meets, and things that have no meaning on this platform, are not shown in the first place (they are exempted for the whole platform).

### Compliance

Resources that do not meet the platform's rules (policies) are listed by rule.
Those from the Microsoft Cloud Security Benchmark are not shown here; they are shown in the recommendations under "Security".

| Label | Meaning |
|:--|:--|
| Deny | Azure refuses changes that do not meet the rule. Resources that do not meet it now existed before the rule was made |
| Audit | It does not refuse. The fact that the resource does not meet the rule is shown here |
| Auto-fix | The platform adds the missing settings |

- Fix what you can. After a while, it disappears from the list (Azure's re-evaluation takes up to 1 day).
- If there is a reason you cannot fix it, request an exemption. Pressing "Request an exemption" opens the request screen.
  In "Assignment" of the form, write the "Assignment name to write in an exemption request" shown on the screen, as it is.
- If a rule has no link to a request, either it is not the platform's (Azure added it itself), or you do not have permission to submit requests.
- "Exemptions in effect" below shows the exemptions currently granted and their expiry dates. For those with an expiry date, the rule takes effect again when the date comes. Those without an expiry date ("None") stay in effect until a request to remove them is made.

The content of the rules can be looked up in the [list of guardrails](GUIDE-002-guardrails.en.md).

### Recommendations

Azure Advisor suggestions are listed in order of impact, largest first. Suggestions that reduce costs also appear here.

### Platform costs and shares

Platform costs, such as the hub network, the log destination, and this portal, are incurred for everyone who uses the platform.
These costs are allocated in proportion to the costs of the vended subscriptions. There is a single formula.

```text
Share = platform costs × (costs of that subscription ÷ costs of all vended subscriptions)
```

"Costs" in the top menu shows the total and breakdown of the platform costs, and the percentage and share of your subscriptions.

- This month's amount is a forecast calculated from the actual costs so far. When the month changes, it is fixed as the previous month's amount.
- The more you use, the larger your share. While there are few users, your share can be larger than your own costs.
- The share is only shown in the portal. It does not appear on the Azure invoice.
- A new subscription takes one to two days before its costs appear. Until then it is counted as 0.
  When the costs of some subscriptions could not be read, the screen shows how many at the top.

## Submit requests

Requests to the platform, such as wanting a subscription, adding a subnet, or changing a budget, are submitted from the portal.
When a platform administrator approves a request, it is applied to Azure automatically.

### Kinds of requests

| Kind | When | Who can submit |
|:--|:--|:--|
| Subscription vending | You want a subscription for a new system | Anyone |
| VNet vending and expansion | You want a VNet. You want to add subnets | Owners and Contributors of that subscription |
| AI services | You want an environment for models and agents that is ready to use ("Use AI" below) | Same as above |
| Data services | You want an environment to store data, transform it, and turn it into reports that is ready to use ("Use data" below) | Same as above |
| Databricks service | You want an environment for processing large data and machine learning with notebooks and SQL that is ready to use ("Use Databricks" below) | Same as above |
| Access grant | You want to add or remove people, or change roles | Same as above |
| Budget change | You want to change the monthly budget | Same as above |
| Display name and owner change | You want to change the display name in the portal. You want to change the owner (the recipient of notifications such as budget alerts) | Same as above |
| Policy exemption | There is a platform rule you want removed. An expiry date can also be set ([Platform rules and exemptions](GUIDE-002-guardrails.en.md)) | Same as above |
| Defender for Cloud plan change | You want to add or remove paid plans | Same as above |
| Subscription decommissioning | You are done with it. You want to stop new resources from being created (resources are not deleted) | Same as above |
| Reservation purchase | You want to use virtual machines, databases, Fabric, AI model throughput, and so on at a lower price for a fixed term. On approval, it is bought as is (it cannot be canceled) | Same as above |
| Private DNS zone creation | You want to call your system by a name used only inside the company (for example, `shop.internal`) ("Use Private DNS zones" below) | Same as above |
| Firewall rules | You want to connect from an internal (corp) system to the internet or to services outside the company ("Use firewall rules" below) | Same as above |
| Team creation | You want to create a team for the people you work with ("Use teams" below) | Anyone |
| Team change | You want to change the display name, description, or team administrators of a team | The administrators of that team |
| App registration | You want to add or change a team's app registrations (Entra ID) | The administrators of that team |
| Use AI | You want your team to use the AI service shared by the company ("Use AI" below) | The administrators of that team |
| Use data | You want your team to use the data services shared by the company ("Use data" below) | The administrators of that team |
| Use Databricks | You want your team to use the Databricks shared by the company ("Use Databricks" below) | The administrators of that team |
| Account creation | You want to create a tenant account for a person joining the team ("Use teams" below) | The administrators of that team |
| Address reservation and release | You want to keep a range used outside Azure (such as at an office) from being assigned to VNets. You want to remove a reservation | Anyone |
| Platform settings | You want to change regions and address spaces, budgets, notification recipients, scheduled notifications, AI models, agent usage limits, the name suffixes of custom Private DNS zones, the reservation purchase limit, or common tags | Platform administrators |
| Platform configuration | You want to add or remove the parts to use (firewall, gateways, Defender plans, and so on) | Platform administrators |
| Platform-wide exemptions | You want to exempt a Microsoft Cloud Security Benchmark recommendation that no subscription will act on | Platform administrators |
| Common firewall rules | You want to change the traffic allowed from every system, and the DNS forwarding rules | Platform administrators |
| Question | A request that is not listed here. Something you do not understand | Anyone |

For a request that is not listed here, tell us through "Question".

### How to submit

1. Open "Requests" in the menu and press "Make a new request". You can also start from "Make a request" on a subscription card on the home screen.
2. Choose the kind.
3. Choose the target subscription (only those you can submit requests for are listed). For changing a team, app registration, creating an account,
   Use AI, Use data, and Use Databricks, choose the target team. For subscription vending, creating a team, and the requests that change the platform settings
   (reserving and releasing addresses, platform settings, platform configuration, platform-wide exemptions, and common firewall rules), you do not choose one.
4. The form is filled in with the current content. Rewrite only what you want to change. Below each field, its meaning and rules are written.
5. In "Reason for the request", write why you need it (10 characters or more). It is what the platform administrator uses to decide whether to approve.
6. Press "Send the request". If something needs fixing, you are told for each field. Fix it and press it again.

- In VNet vending, the "VNet size" field shows the sizes that can be vended now. If it is larger than the free space, you are told before submitting
  (you can check the free space in "IP addresses" in the menu).
- "For AI workloads" on a vended VNet cannot be changed later, so it cannot be pressed. When you need a VNet for AI workloads,
  add one in a region without a VNet, or request a new landing zone (subscription vending).
- Vended subnets cannot change their names or sizes (after they are made, they are left to you). When you need a larger subnet,
  add a subnet. A subnet to add must fit in the current free space of the VNet. Subnets that you made in Azure also use the free space.
- A subnet can be removed only when it is empty. If NICs, private endpoints and so on remain, you are told what uses it before submitting.
- A vended VNet cannot be removed with a request. Tidy up the resources in it, then ask a platform administrator to return it.
- While requests for other subscriptions are in progress, they may contend for the same subscription or for the free address space.
  When you are told there is not enough, submit again after those requests finish.
- For a decommissioned subscription, only the request that takes the decommissioning back ("Subscription decommissioning") can be submitted.
- The requester's name and reason are kept only inside the portal. GitHub (where the configuration is managed) shows only the request number and
  the configuration diff.
- One subscription (team) can have only one request at a time. Submit the next one after the previous request is finished.
  The 5 kinds that change the platform settings (reserving and releasing addresses, platform settings, platform configuration, platform-wide exemptions,
  and common firewall rules) together count as one for the whole platform.
- For an address reservation, write the name, the range (in the form `10.10.252.0/22`), and the purpose. The range must be within the addresses the platform owns,
  in space that is free now. To remove one, press "Remove" on that reservation and submit the request.
- For a reservation purchase, the reservations bought so far are shown at the top (they can neither be changed nor deleted). With "Add to Reservations to buy", write what to buy.
  - When you choose the kind and region, the SKUs you can choose are offered as candidates in the SKU field.
  - "Get an estimate" shows an estimate from retail prices (the total for the whole term). There is a limit on the amount that can be bought in one request.
    If you exceed it, split it into several requests, or ask a platform administrator to raise the limit.
  - A reservation applies only to this subscription and is billed to this subscription. Even if you stop using it during the term, you keep paying.
    In "Reason", write why you can say it will keep being used for the whole term.
  - On approval, it is bought as is. Right before buying, the limit is checked again with an Azure quote.
- When granting permissions, choose a team or a team app as the principal, or write an Entra ID "Object ID". With a team,
  people joining and leaving are handled on the team screen, and no request is needed ("Use teams" below). When operating Azure as a team app
  from GitHub Actions or similar, choose that app under "App" (you do not need to look up the object ID). The object ID is shown in the Azure portal when you open
  "Microsoft Entra ID" → "Users" (or "Groups") → the principal.
  - If the object ID is not in Entra ID, or its type (user, group, service principal) is different, you are told before it is submitted.
  - If the same role was given to the same principal outside requests (in the Azure portal and so on), you are told before it is submitted. Remove that assignment, then submit again.
- If you do not write "Existing subscription" for a landing zone, a new one is created (only on a platform that can create them; on others the field is required).
  Applying after the approval usually takes about 15 minutes, or about 2 hours if the permissions on the new subscription take effect slowly in Azure.
  The budget and its notifications are added once 48 hours have passed since the creation.
- A landing zone that uses an existing subscription is approved by a platform administrator after it is prepared
  (moving it to the management group, and the vending permission). The owner of that subscription prepares it (usually a platform administrator).
  Platform administrators see the commands for it, with the values filled in, on the request page.
  Even after the checks pass, the approval can take some time.

### Check progress

When you submit a request, you are taken to the screen for that request. Later, you can open it from the list in "Requests" in the menu, and from "Requests in progress" on the home screen.
While the screen is open, it refreshes automatically.

| Status | Meaning | What you do |
|:--|:--|:--|
| Checking | The content of the request is being checked automatically. It takes about 15 minutes | Wait |
| Waiting for approval | It passed the checks. It is waiting for approval by a platform administrator | Wait. If it is urgent, tell a platform administrator the request number |
| Applying | It was approved. It is being applied to Azure. It usually takes from a few minutes to a little over 10 minutes. A set of AI services can take about 1 hour, a new subscription about 15 minutes (about 2 hours if it is slow), and platform settings about 30 minutes | Wait |
| Done | It was applied to Azure | - |
| Check failed | It did not pass the checks. Why it failed is shown in the list of checks | Read the reason, withdraw it, fix the content, and submit again. It can be a temporary failure, so if you do not understand why, send a question |
| Apply failed | It failed partway through applying | Wait. A platform administrator checks the cause. You do not need to submit again |
| Rejected | A platform administrator rejected it with a reason | Read the reason, fix the content, and submit again |
| Withdrawn | You withdrew it | - |
| Not sent | The portal could not send the request | Wait a little and submit again |
| Ready to receive | The account creation was approved | Receive the account on the request screen ("Use teams" below) |

- When a request stays in Checking or Applying, the request screen shows why and what to do next.
  - "The checks have not started yet" (the checks have not started after 15 minutes): withdraw it and submit it again
  - "Applying has not started yet" (applying has not started 15 minutes after the approval): tell a platform administrator
  - "Waiting for approval on GitHub": it continues when a platform administrator approves on GitHub
- Before approval, you can withdraw it with "Withdraw" on the request screen.
- "Changes" shows the current content and the requested content side by side. You can check the content after submitting.

### Send a question

In "New request" → "Question", write a subject and the content and send it. The platform administrator's answer is shown on the same screen.
The status is "Waiting for an answer" or "Answered". Questions can be sent even while the platform is not deployed.

### When "Requests are not accepted right now" is shown

| Reason shown | When it can be used again |
|:--|:--|
| The platform is not deployed | After a platform administrator deploys the platform |
| A deploy or destroy of the platform is running | After it finishes (about 1 hour) |
| The initial setup is not done | After a platform administrator finishes the initial setup of the portal |

During that time, you can still see past requests and send questions.
The 5 kinds that change the platform settings (see the rules below "How to submit") can be submitted even while the platform is not deployed
(they are applied in the next deploy).

## View the architecture diagram

"Diagram" in the top menu shows, as a diagram, what the Azure platform looks like now.
It is not a diagram drawn by a person; each time you open it, it reads what is in Azure and draws it. If you leave it open, it refreshes automatically.

The diagram is nested boxes. An outer box contains what is inside it. You can switch between 3 views.

| View | What you can see |
|:--|:--|
| Hierarchy | Management groups and the subscriptions in them. Which rules your subscription is under |
| Network | The hubs in each region and the VNets connected to them. Which hub your VNet is connected to, and what its address range is |
| Stacks | In what order and in what units the platform is built (for platform administrators) |

The diagram shows the shared parts of the platform and the subscriptions you can see. Other people's subscriptions are not shown.

Each box shows a state.

| State | Meaning |
|:--|:--|
| Healthy | It is in Azure, as configured |
| Deploying | A change by a platform administrator, or an approved request, is being applied |
| Destroying | The platform is being destroyed |
| Drifted | The configuration and Azure do not match, and it has not been fixed yet. A platform administrator handles it |
| Failed | The last apply failed. A platform administrator handles it |
| Not deployed | It is in the configuration, but not in Azure yet |

- Pressing a box shows its information at the bottom of the screen (address ranges, connected VNets, owner, budget, and so on).
  A subscription box also shows the costs this month, the score, and the number of noncompliant items. From there, you can go to the costs and compliance screen.
  For your own subscription, you can also go on to a request.
- Pressing one of the tiles with the count per state at the top leaves only the boxes in that state; the others are dimmed.
- Entering a name or address (for example `10.10.`) in the search box leaves only the matching boxes.
- "Zoom in" and "Zoom out" change the size. "Expand" opens it to fill the screen.
- "Show as a list" shows the same content as a table.
- When "Cannot read the pipeline runs" is shown, only whether things are in Azure is shown. Deploying and Drifted cannot be known.

## View IP addresses

"IP addresses" in the top menu shows how the platform's addresses are used and what is free.
VNet addresses are assigned automatically from the platform's "pools" (groups of addresses), so that they do not overlap.
The figures are read from Azure each time you open it. There is no ledger kept by people.

| Part | What you can see |
|:--|:--|
| Free space for vending | Per region, the amount of free space for new VNets, and the largest free block. A VNet larger than this cannot be vended |
| Pools | How the addresses are divided (region → for the platform and for vending). The range of each pool, how much is used, and how much is free |
| Allocated VNets | Which VNet uses which range. The platform VNets (hubs) and the VNets of the subscriptions you can see are shown |
| Reserved ranges | Ranges used outside Azure (such as at offices). They are not used for VNets |

- Sizes are written as a "prefix length" such as "/24". The smaller the number, the larger the range
  (/24 is 256 addresses, /22 is 1,024).
- The bar of a pool shows where the used parts are within the range. The colored parts are the ranges in use.
- Pressing "Free ranges" shows a list of the free ranges.
- For VNets of other people's subscriptions, only the count is shown.
- When you want a VNet or want to enlarge one, request "VNet vending and expansion". The "VNet size" field of the form
  shows the sizes that can be vended now. You cannot choose which addresses you get. After approval, they are decided automatically from the free ranges.
- When you want to reserve a range used outside Azure, or remove a reservation, request "Address reservation and release" from the link
  below "Reserved ranges".

## View the ledgers

"Ledger" in the top menu shows the subscriptions you can use, as a table.
There are 5 ledgers: subscriptions, DNS zones, firewall, exemptions, and permissions. Switch between them with the tabs at the top.
Each row combines the landing zone definition (GitHub), the state in Azure, VNets, and approved requests.
You cannot rewrite the ledgers directly. To change something, submit a request.
When you open a row, a "Change" link is shown for each item. Pressing it takes you to the request form for changing that item, filled in with the current content
("Add" for Private DNS zones, "Buy" for reservations). The links are shown to the Owners and Contributors of that subscription.

| Column | What you can see |
|:--|:--|
| Subscription | The display name and the vending name. Pressing it shows all items |
| Placement | Internal, Internet-facing, or Sandbox (a place to try things) |
| State | In use, Cancelling, Decommissioned, Disabled |
| Owner | The owner written in the landing zone definition |
| Budget and cost this month | The monthly budget and the costs so far this month. Costs are updated every few hours |

What is shown when you open a row:

- The users (teams, team apps, people) and their roles. Pressing the name of a team or app takes you to the team screen.
- VNets and their address ranges. Defender plans, policy exemptions (expiry dates), reservations.
- The list of approved requests. Pressing a request you submitted takes you to the screen for that request.
- Links to "Subscription page", "Other requests", and "Open in the Azure portal".

In the field at the top, you can search by name, ID, owner, and team. You can filter by category, destination, and status.
Pressing "Save as CSV" saves the rows currently shown, with all items (it can be opened in Excel).

When "Misplaced" is shown, the subscription is not in the management group it should be in.
Right after vending, wait for the pipeline to run. If it continues, contact a platform administrator.

### Check exemptions

"Exemptions" at the top of the ledgers shows the list of policy exemptions.
It shows the exemptions of the vendings you use (those created by requests, and those the platform added for a set of services)
and the platform-wide exemptions that apply to every vending.

| Status | Meaning |
|:--|:--|
| Active | It is in effect |
| Expiring soon | It is within 30 days of its expiry date. If you still need it, submit a request to extend the expiry date |
| Expired | It has passed its expiry date, so it is not in effect. The next time the vending pipeline runs, it is deleted from Azure |
| To be created | It is in the definition, but not in Azure yet. It is created when the vending pipeline runs |
| Stopped (decommissioned) | The subscription was decommissioned, so it is not created |

Opening a row shows the reason, the target policies, and the scope (narrowed to a resource group or resource).
Pressing "Change, remove or extend" takes you to a policy exemption request ([Platform rules and exemptions](GUIDE-002-guardrails.en.md)).
Platform-wide ones are decided by platform administrators.

### Check permissions

"Access" at the top of the ledgers shows who has which role on the subscriptions where you have a role.
Assignments only on resource groups or resources, and permissions on the records of a vending's custom Private DNS zones, are shown too.

| Assigned by | Meaning |
|:--|:--|
| Landing zone definition | Assigned by the vending pipeline from "Users" in the landing zone definition |
| Platform (IaC) | Assigned by the platform pipeline, or belonging to platform identities (such as the vending pipeline) |
| Azure services | Assigned by policies or Defender for Cloud to their own identities |
| Outside IaC | Anything else, assigned by someone by hand |

For items "Outside IaC", if they are still needed, submit a request to write them in the users of the definition ("Access grant"); if not, remove them in Azure.
Items with the status "Principal not found" have a principal (person, group, identity) that was deleted from Entra ID, and only the assignment remains. Remove them.
Pressing "Change the users" takes you to an "Access grant" request.

### Use Private DNS zones

"DNS zones" at the top of the ledgers shows the list of Private DNS zones.
It shows the shared zones of the platform and the zones of the vendings you use. There are 3 categories of zones.

| Category | What kind of zone |
|:--|:--|
| Shared by the platform | Zones where the names of Private Endpoints (such as `privatelink.blob.core.windows.net`) are registered. The platform policies register them automatically |
| Created by request | Zones for names used only inside the company. The platform owns them and links them to all hubs and to the vending's VNets |
| Created by services | Zones that services such as AKS and PostgreSQL create themselves inside the subscription. The platform policies create the links to the hubs automatically |

No other Private DNS zones can be created in spoke subscriptions (the platform policies deny them).
When you want names used only inside the company, request the creation of a zone.

1. Press "Request a Private DNS zone" in the ledger, or open the row of a vending and press "Add a zone to this landing zone".
2. Press "Add to Zones to create" and write the name. The name must be under one of the suffixes in the field description (for example, `internal`).
   You cannot request a name that is the same as a zone of another vending, or that overlaps with one (one name is under the other). You can check in the ledger.
3. On approval, the vending pipeline creates the zone and links it to the hubs and to the vending's VNets.

After it is created, the Owners and Contributors of the subscription can register records freely in the Azure portal or with the Azure CLI
(where the zone is located is shown when you open the row in the ledger). Readers can read the records.

```bash
az network private-dns record-set a add-record --subscription <connectivity subscription> \
  --resource-group <resource group shown in the ledger> --zone-name shop.internal \
  --record-set-name api --ipv4-address 10.0.1.4
```

To delete a zone, the records are deleted too, so contact a platform administrator.

### Use firewall rules

Traffic from internal (corp) spokes to the outside goes through the Azure Firewall in the hub. Only traffic written in the rules is allowed;
everything else is not. "Firewall" at the top of the ledgers shows the list of rules.

| Category | What kind of rule |
|:--|:--|
| Common rules | Traffic allowed from every system (Windows Update, time synchronization, monitoring and checks of VMs, Defender, and so on). Anyone can see them; only platform administrators can change them |
| Landing zone rules | Traffic added by request for your vending (openings). The source is that vending's VNets |

When the status is "Not in effect", the platform has no Azure Firewall right now (the free configuration). The rules remain, and
take effect when a platform administrator puts an Azure Firewall in place. Until then, internal spokes have no exit to the internet.

When the traffic you want to allow is not in the common rules, request an opening. Request OS updates of Linux too, because the source
differs by distribution (for Ubuntu, `azure.archive.ubuntu.com` and `security.ubuntu.com` as application).

1. Press "Request rules for <display name>" in the ledger, or open a rule row and press "Change the rules of this landing zone".
   At the top of the form, traffic already allowed by the common rules is shown. You do not need to request the same traffic.
2. The current rules are filled in. Press "Add to Firewall rules (openings)" and write the name, the purpose, the kind, and the destination.
   Rules you no longer need are deleted with "Remove".

| Kind | How to write the destination | What it allows |
|:--|:--|:--|
| application | A name (`api.example.com`; `*.example.com` for all names below it) or an FQDN tag (such as `WindowsUpdate`) | HTTPS (443) and HTTP (80). The ports can be changed |
| network | Addresses (CIDR), service tags (such as `Storage.JapanEast`), names | Protocols (TCP, UDP, ICMP) and ports |

3. For traffic from outside into the VNet (such as from the company network), set the direction to "inbound" and write the source addresses (network only).
4. On approval, the vending pipeline puts the rules into the firewalls of all regions. The status in the ledger becomes "In effect".

### Use AI

You can use models (such as GPT) and agents only inside the company network. No keys or passwords are handed out.
There are two ways to use it.

| Way | When | Request to submit |
|:--|:--|:--|
| Use the one shared by the company | The usual choice. You can use it without a subscription | "Use AI" (a team request) |
| Create a dedicated one | You handle highly confidential data. You want to be separate from other teams | "AI services" (a subscription request) |

#### Use the one shared by the company

1. If you have no team, first request "Team creation".
2. Request "Use AI". You write the following three items.
   - The monthly cost limit (US dollars). When it is reached, the calls of the team are blocked until the next month (it takes about 15 minutes to take effect).
   - The apps that call models (if any): the name of an app registration of the team, or the object ID of a managed identity.
   - The apps that store container images (if any): the name of the app registration of the team that GitHub Actions uses.
3. On approval, a place only for the team (a Foundry project) is created.

#### Create a dedicated one

1. Request "AI services". If you do not have a subscription yet, you can request it together in "Subscription vending".
2. One VNet of /21 or larger with "For AI workloads" checked is needed. You can add it in the same request.
3. Write the models to deploy and the teams that use it. The AI gateway and the container registry can be left out if you do not need them (the fixed cost goes down).
4. After approval, it takes about 1 hour (up to about 2 hours) until you can use it.

If you check "Shared in the company", it becomes the one shared by the company. Only one can be created, and only in a configuration with a firewall.

#### When it is ready

- For people: from the company network (through VPN or ExpressRoute, or a machine connected with Bastion), open the Foundry portal
  (https://ai.azure.com) and choose the project with the name of your team. You can try models and build agents.
  You see only what belongs to your team.
- For apps: set the endpoint to `https://<AI gateway>/openai/v1` and use the OpenAI SDK as is.
  Instead of a key, pass a token obtained with a managed identity (or an app registration). The scope is `https://ai.azure.com/.default`.
  Apps not written in the request are refused with 403.
- To call from an app on a VM: name the client ID of the managed identity you wrote in the request when you get the token
  (the environment variable `AZURE_CLIENT_ID`, or `ManagedIdentityCredential(client_id="…")`). The platform's policy adds a
  system-assigned identity to VMs, for attestation. Without the client ID, that one is used, and the call is refused
  with 403.
- To run agents as containers: build the image in GitHub Actions and import it into the registry of the AI services ("Store a container image" below).
- When something goes wrong: open "Traces" of the agent in the Foundry portal to see what it did and why it failed. You see only what belongs to your team.

#### Store a container image

The registry (Azure Container Registry) can be reached only from inside the company network. From GitHub Actions, instead of pushing to it
directly, build the image into the registry of GitHub (GHCR), then ask the registry of the AI services to import it. The registry fetches the
image itself, so it stays closed.

1. With "App registration", add an app of the team, and write the GitHub repository that uses it.
2. Write the name of that app in "Apps that store containers" of "Use AI".
3. Put the following workflow in the repository.

```yaml
name: Image
on:
  push:
    branches: [main]
permissions:
  contents: read
  id-token: write # Sign in to Azure (no key needed)
  packages: write # Build into the registry of GitHub
jobs:
  image:
    runs-on: ubuntu-latest
    env:
      SOURCE: ghcr.io/${{ github.repository }}:${{ github.sha }}
    steps:
      - uses: actions/checkout@v7
      - run: |
          echo "${{ github.token }}" | docker login ghcr.io -u "${{ github.actor }}" --password-stdin
          docker build -t "$SOURCE" .
          docker push "$SOURCE"
      - run: |
          token="$(curl -fsS -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
            "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=api://AzureADTokenExchange" | jq -r .value)"
          az login --service-principal --username <application (client) ID> \
            --tenant <tenant ID> --federated-token "$token" --output none
          az acr import --name <name of the registry> --source "$SOURCE" \
            --image "<team>/<name>:${{ github.sha }}" \
            --username "${{ github.actor }}" --password "${{ github.token }}"
```

If the name of the repository has capital letters, write `SOURCE` in lower case (a rule of GHCR). Start the image name with `<team>/`.
Creating an agent from the stored image is done from inside the company network (the Foundry portal or the SDK).

#### Things to note

- The cost limit counts the calls of apps and of agents together.
- With the shared one, agents of other teams can technically read the search indexes. Azure permissions cannot limit container imports to the
  place of each team either. If you handle highly confidential data, use a dedicated one.
- If you change the settings of the parts the platform created, the next run puts them back. It does not touch the agents, indexes, and files you created.
- If you remove "Use AI", the place of the team and the agents in it are deleted. The set of AI services itself cannot be removed with a request
  (conversations and files would be deleted; ask a platform administrator).

### Use data

In Microsoft Fabric, you can ingest, transform, and store data, and use a data warehouse and reports, all on one screen.
There are two ways to use it.

| Way | When | Request to submit |
|:--|:--|:--|
| Use the one shared by the company | The usual choice. You can use it without a subscription | "Use data" (a team request) |
| Create a dedicated one | You do not want to share the compute with other teams | "Data services" (a subscription request) |

#### Use the one shared by the company

1. If you have no team, first request "Team creation".
2. Check "Use data" and submit the request.
3. On approval, a place only for the team (a workspace) is created. All members of the team are its administrators.

#### Create a dedicated one

1. Request "Data services". If you do not have a subscription yet, you can request it together in "Subscription vending". No VNet is needed.
2. Write the size of the capacity and the teams that use it. Start with the smallest, F2; when it is not enough, change it with the same request.
3. If you check "Running hours" and write the hours on weekdays, it is paused at other times. With 9:00 to 18:00 on weekdays, the cost is about 30% of always running it.

If you check "Shared in the company", it becomes the one shared by the company. Only one can be created.

#### When it is ready

1. Open https://app.fabric.microsoft.com with your work account. It also opens from the internet. Only the members of the team can enter.
2. From "Workspaces" on the left, choose the one with the name of your team (the name is also shown under "Data" on the team page).
3. Create a "Lakehouse" from "New item", and put files and tables in it. From there, you can go straight to transformation (notebooks and dataflows),
   queries (SQL), and reports (Power BI).

#### Things to note

- Outside the running hours, data cannot be transformed and reports cannot be viewed. The data is not deleted.
- With the shared one, the compute is shared with other teams. When another team runs something heavy, it can become slow.
- If the capacity is smaller than F64, people who only view reports also need a Power BI Pro license.
- To ingest from a database inside the company network, put a Fabric data gateway in your VNet or on a server in the company.
- The place of the team and the services cannot be removed with a request (the stored data would be deleted; ask a platform administrator).

### Use Databricks

In Databricks notebooks, you can process large data, analyze it with SQL, and build machine learning models. When you want to go all the way to
reports on one screen, or when you do not write much code, "Use data" above (Microsoft Fabric) fits better. You can also use both.

| Way | When | Request to submit |
|:--|:--|:--|
| Use the one shared by the company | The usual choice. You can use it without a subscription | "Use Databricks" (a team request) |
| Create a dedicated one | You want to separate the cost or the external hosts from other teams | "Databricks service" (a subscription request) |

#### Use the one shared by the company

1. If you have no team, first request "Team creation".
2. Check "Use Databricks" and submit the request.
3. On approval, a place for data (a catalog) and SQL compute only for the team are created. Only the members of the team can use them.

#### Create a dedicated one

1. Request "Databricks service". If you do not have a subscription yet, you can request it together in "Subscription vending". No VNet is needed.
2. Write the size of the SQL compute and the teams that use it. Start with the smallest, 2X-Small; when it is not enough, change it with the same request.
3. If notebooks connect to the outside, write the hosts in "External hosts". They can connect only to those. To install Python packages, write
   `pypi.org` and `files.pythonhosted.org`.

If you check "Shared in the company", it becomes the one shared by the company. Only one can be created.

#### When it is ready

1. Enter from "Open the workspace" under "Databricks" on the team page. It also opens from the internet. Sign in with your work account.
2. The place of the team is in "Catalog" on the left. Create a schema in it, and put tables and files there.
3. Create a notebook or an SQL query from "New". For compute, choose "Serverless" in a notebook, and the one with the name of your team for SQL.

| What you want to do | Request |
|:--|:--|
| Create notebooks, tables, jobs, dashboards and models. Share them inside the team | Not needed. You can do it freely in the Databricks screens |
| Show a table to another team | Not needed. Choose the group of that team in the permissions of the catalog |
| Add an external host. Change the size of the SQL compute | Request "Databricks service" (for the shared one, an Owner or a Contributor of its subscription submits it) |
| Connect from tools on your computer (Power BI Desktop, VS Code, and so on) | In the same request, write the addresses of the company's internet exit in "Sources of tools on your computer" |

#### Things to note

- **Databricks has no way to stop at a spending limit.** The SQL compute stops after 5 minutes without use. Notebooks and jobs are billed for as long
  as they run, so do not leave them running.
- The languages you can use in notebooks are Python and SQL. R and Scala cannot be used.
- For about an hour after it is created (usually about 10 minutes), reading and writing data can be refused. Wait a little and run it again.
- It cannot connect to databases inside the company network. Ingest them with the data gateway of "Use data".
- The place of the team and the services cannot be removed with a request (the stored data would be deleted; ask a platform administrator).

### Use a VNet for AI workloads

When you want to run the Microsoft Foundry Agent Service (agents) inside your own VNet, have a VNet vended for AI workloads.
It can be chosen only for internal (corp) subscriptions.

1. Request "VNet vending and expansion", and check "For AI workloads" on a VNet in a new region. Make the size /21 or larger.
2. On approval, the platform creates the following subnets first. Your subnets come after them.

| Subnet | Size | Purpose |
|:--|:--|:--|
| `snet-agents` | /24 | Agents (specify this subnet when you create a Foundry resource; one per Foundry resource) |
| `snet-mcp` | /26 | The Container Apps environment for MCP servers |
| `snet-pe` | /26 | Private endpoints for Foundry, AI Search, Cosmos DB, storage, and so on |
| `snet-gateway` | /27 | The way out from the AI gateway (API Management) to the private Foundry |

- You create the Foundry resource, AI Search, Cosmos DB, and storage. Create them in the same region and the same subscription as the VNet.
  To have the platform create them, see "Create a dedicated one" in "Use AI" above.
- The platform provides name resolution (DNS). The names of private endpoints are registered in the platform's Private DNS zones
  (the policies register them automatically). Do not change the DNS servers of the VNet (the platform sets them back. The same holds for other VNets).
- In configurations with a firewall, the platform adds to the rules the destinations that agents use to sign in and those used to build
  agents from source code (`ai-entra-id`, `ai-identity` and `ai-code` in the ledger).
  For other destinations, request an opening, as for other VNets.
- An existing VNet cannot be changed into one for AI workloads later. Request it as a new VNet in another region.

## Use teams

A team is an Entra ID security group. If vending permissions are given to a team, they apply to all its members.
"Teams" in the top menu shows the teams where you are an administrator or a member (platform administrators see all teams).

| Part | What you can see |
|:--|:--|
| Your role | Team administrator, member, or platform administrator |
| Members | The current members. Team administrators and platform administrators can add and remove them here |
| Subscriptions you can use | The vendings that give this team a role, and that role |
| App registrations | The client IDs of the team's apps, and what can act as each app (GitHub Actions environments, managed identities) |
| AI, data, Databricks | When you use a set shared by the company, where to connect and the place of the team ("Use AI", "Use data", and "Use Databricks" above) |
| History of member changes | When, who, and whom they added or removed in the portal |

To add and remove members (team administrators and platform administrators):

1. In the search field of "Members", enter at least the first 2 characters of the person's name, sign-in name, or email address.
2. Press "Add" on the candidate that appears. They appear in the member list right away.
3. To remove someone, press "Remove" for that person, and press "Remove" in the confirmation window.

- No request is needed. There is no approval by a platform administrator either.
- It takes a few minutes until subscription permissions take effect for the person added. It takes about 5 minutes until it shows on the portal home screen.
- A person who was just added cannot be removed for about 1 minute (to wait for Entra ID to reflect the change). If "Wait about a minute" is shown, wait and press it again.
- People who are not in the tenant cannot be added. Request the creation of an account (below).

To create a team, change a team, or add app registrations (by request):

- To create a team, request it from "Request a team" in the list of "Teams". The team administrator field
  starts with you. The team name cannot be changed later.
- To change the display name, description, or team administrators of a team, or to add or change app registrations, request it from
  "Request a change to the team" or "Request an app registration" on the team screen (team administrators and platform administrators only).
- Team administrators are written as the sign-in names of people in the tenant. If you write someone who is not there, you are told before submitting.
- App registrations do not create secrets. Write what acts as the app (a GitHub Actions repository and environment, or
  a managed identity) in "Federated credentials". When it is approved and applied, the client ID is shown on the team screen.
- App registrations cannot be deleted by request (because once deleted, the application ID does not come back). To end one, send a question.
- When an app needs Azure permissions (roles on a subscription), request "Access grant" for the vending, choosing "App" as the principal.
- When an app needs API permissions (such as Microsoft Graph), send a question. A platform administrator grants them in the Microsoft Entra admin center.
- When "Waiting for the group to be created" is shown, the team is being created. Wait a while.

To create accounts (by request):

- When a person joining a team has no tenant account, request it from the link "an account" on the team screen (team administrators and platform administrators only).
  Write the display name and the sign-in name. The sign-in name becomes `<name you entered>@<platform domain>`, and cannot be changed later.
- On approval, "Create the account and receive the password" appears on the request screen. Pressing it creates the account, and
  the initial password is shown only once. Write it down and give it to the person in a safe way. Once you close the screen, it cannot be shown again.
- The person changes the password when they sign in for the first time.
- The created person joins the team. If it says they could not be added, wait a little and add them on the team screen.
- If the password could not be received, if the person forgot it, or to end an account, send a question. A platform administrator does it.
- Guests (people who join with an account of another company or similar, as it is) are not invited in the portal. When needed, send a question.

## Read documents

"Documents" in the top menu lets you read the platform documents. They have the same content as those managed in the repository.

| Kind | Content | Main readers |
|:--|:--|:--|
| User guides | How to use it, and the rules to follow | Users |
| Operations | Initial setup, deploy and destroy, day-to-day operations | Platform administrators |
| Design | How the platform and the portal work | Platform administrators, people who want to know how it works |
| Requirements | What this platform meets | Platform administrators |
| Decision records | Why things were decided as they were | Platform administrators, people who want to know how it works |
| Course | Learn how the platform and its code work, chapter by chapter | Platform administrators |

- Entering words in the search field on the right of the menu searches titles and bodies.
- When creating a resource is denied by the platform rules,
  see [Platform rules (guardrails) and exemptions](GUIDE-002-guardrails.en.md).
- "Categories" on the right of the screen takes you to the list for each kind.
- When you open a document, a list of its headings is shown on the right of the screen. Pressing one takes you to that place.
- From the end of a document, you can move to the previous and next documents of the same kind.
- Diagrams can be shown large with the button at the top right.

## When "The platform is not deployed" is shown

This platform is created and deleted for learning and verification. While it is deleted, this notice is shown on the home screen.

- Documents can be read as usual.
- Your subscriptions are shown as usual. The subscriptions are not deleted. The vended VNets, what is in their resource groups
  (`rg-…-network-…`), and the sets of AI services, data services, and Databricks (with the data in them) are deleted. Other resources remain.
- Requests are not accepted (questions and the 5 kinds that change the platform settings can be submitted). Costs and compliance and IP addresses are
  not shown either. They become usable when a platform administrator deploys the platform.

While the platform is being deployed or destroyed, the home screen shows "Deploying the platform" or "Destroying the platform".
"Platform" on the right shows the same. Until it finishes, requests are not accepted.

## What platform administrators see

When you sign in as a platform administrator, the home screen lists all subscriptions, including the platform ones.
Whether you are a platform administrator is decided by the role "admin" of the portal's app registration.
The first platform administrator is the person who did the initial setup. To add or remove one, assign the role of the
portal's app in "Enterprise applications" in Entra ID ([DES-007](../design/DES-007-portal.en.md), chapter 4).

"Admin" appears in the menu. From here, you can start deploying and destroying the platform, and check the progress of each stack and the recent history.
The steps are in [OPS-002](../operations/OPS-002-landing-zone-lifecycle.en.md).

From "Platform settings" in "Administration", you can change regions and address spaces, budgets, notification recipients, scheduled notifications, AI models,
agent usage limits, the name suffixes of custom Private DNS zones, the reservation purchase limit, and common tags. A change becomes a request
(checks, approval, and apply are the same as for other requests. You can submit it yourself and approve it yourself).

- To add a region, write an Azure region name (such as `japanwest`) in "Name to add to Regions", press "Add", and
  write the role, short name, and address space.
- The primary region and its short name cannot be changed. The short name and address space of a deployed region cannot be changed either
  (to change them, destroy the platform first).
- While the platform is deployed, regions cannot be removed (to remove one, destroy the platform first). Regions can be added.
- The tenant, subscriptions, and repository cannot be changed from here
  ("Running again and changing settings" in [OPS-001](../operations/OPS-001-initial-setup.en.md)).
- If the repository is public, what you write here (such as the email addresses of notification recipients) can be read by anyone.

From "Change platform configuration" in "Administration", you can choose the profile (free / production), and whether each part is included and its SKU.
Items that cost money show what costs money.

"See recommendations" in "Administration" lets you check the unmet recommendations of all subscriptions together.

- For a recommendation that appears in many subscriptions and is accepted for the whole platform, press "Exempt for the whole platform" and submit the request.
  That recommendation stops appearing in every subscription of the platform. For just one subscription,
  request it from "Security" on the screen of that subscription.
- "Platform-wide exemptions" below shows the ones in place. Only those marked "Administrator request" can be changed by request.
  Those marked "Overlaps with ALZ" are automatic, and those marked "Platform design" are decided in `config/policy.yaml` in the repository.

"Scheduled notifications" in "Administration" shows the notice settings (frequency, what to notify, recipients, whether to send email) and the run records.

- Pressing "Run now" checks again without waiting for the usual time, and rewrites the notices. If email is also turned on,
  email arrives at the recipients who have items. It takes about 1 minute to start and a few minutes to finish.
- "Test email" sends one email to the address you enter, so you can check that email arrives.
  Up to 10 emails per hour can be sent, together with the scheduled notifications.
- Changing the settings is a "Platform settings" request. Whether to also send email is set with "Also send email" in "Scheduled notifications", and
  policies marked as important are written in the form `<management group>/<assignment name>` (for example, `landingzones/Deny-Subnet-Without-Nsg`).

"Ledger" lists all subscriptions. Those that have a landing zone definition but are not in Azure yet are shown as "To be created".

"Requests" lists everyone's requests. Requests that passed the checks and questions not yet answered
are shown first as "Waiting for you". The home screen shows the count too.
The steps for approving and rejecting are in [OPS-004](../operations/OPS-004-vending.en.md).

## Supported environments

- It can be used with recent versions of Microsoft Edge, Google Chrome, Firefox, and Safari.
- It can also be used on smartphones.
  - The menu opens from the button at the top right. The title band stays at the top of the screen, so you can open it even from the middle of a long document.
  - The list of headings of a document opens when you press "Headings in this document" at the top of the document.
  - Tables become one card per row.
  - Diagrams open to fill the screen when you press "Show larger" below them. Move them with your finger to see the part you want.
  - The boxes of the architecture diagram are stacked vertically. You can read them without scrolling sideways.
  - The profile and categories are shown below the body.
- Light and dark color schemes are switched to match the device settings.
- It can be operated with the keyboard alone. Move with the Tab key, and select with the Enter key.
