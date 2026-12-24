# Sample app

English | [日本語](README.md)

This stands in for the code that users (a team) own themselves. It is not part of the platform.
It is deployed to a vended subscription with the users' permissions, to verify that everything from a request to
actual use works end to end inside the platform's rules (policies) and network
([ADR-0019](../docs/adr/ADR-0019-mock-users-and-sample-apps.en.md)).

## sales-portal (corp, internal)

It is placed in the vending of the sales portal (mock)
([config/landing-zones/sales-portal.yaml](../config/landing-zones/sales-portal.yaml)).

| Item | Content |
|:--|:--|
| Web | One virtual machine (`Standard_F1als_v7`). No public IP. Placed in `snet-app`; it runs a small web server at start-up |
| Data | A storage account. No public access and no shared key. Used only through a private endpoint in `snet-data` |
| Permissions | The virtual machine's managed identity can read and write the storage data (Storage Blob Data Contributor) |

No name resolution records are created. A platform policy registers the private endpoint in the hub's Private DNS
zone.

What is verified (`check.sh` runs inside the virtual machine, and `judge.py` judges the result):

| Check | Expected |
|:--|:--|
| The web server responds | It responds |
| Resolution of the storage name | A private address (the private endpoint) |
| Writing and reading with the managed identity | Works (through the private endpoint; no shared key is used) |
| An internet destination that is not allowed | Cannot be reached (in production the firewall stops it; free has no way out) |

The cost is about 13 yen an hour for the virtual machine and its disk. Destroy it after verifying.

## How to run

Start [Samples](../.github/workflows/samples.yaml) in GitHub Actions by hand (`deploy`, `check`, `destroy`).
It signs in with OIDC as the team's app (`web` in
[config/teams/sales-portal.yaml](../config/teams/sales-portal.yaml)). Its permissions are only those given to that
app by `access` in the landing zone definition (Owner, because the sample creates a role assignment that lets the
virtual machine's identity read the storage).

Two things are needed beforehand (already done in this repository):

1. Merge and apply the changes to the team definition and the landing zone definition (the app's federated
   credential, and the app's permissions)
2. Write the application ID of the team's app in [sales-portal/app.yaml](sales-portal/app.yaml)
   (shown on the team page of the portal, or in the Entra admin center; it is not a secret).
   When the platform is destroyed and deployed again, the team's application is created again and its ID changes.
   Write the new ID then

GitHub creates the environment `sample-sales-portal` the first time the workflow runs. The team's app trusts only
jobs that run in this environment. To run it only from `main`, restrict the deployable branches of the environment
to protected branches in the environment's settings on GitHub.
