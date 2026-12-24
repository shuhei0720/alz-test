---
id: ADR-0052
title: Turn the template's changes into a branch with a throwaway GitHub App, and let the person merge them with a pull request
status: approved
updated: 2026-12-24
source_hash: "412ff971ac6d"
---

# ADR-0052: Turn the template's changes into a branch with a throwaway GitHub App, and let the person merge them with a pull request

## Context

A user's repository is an unconnected copy made from the template ([ADR-0051](ADR-0051-setup-from-the-introduction-page.en.md)).
Changes made to the template do not reach it. To take them in, the user had to copy the difference from the template with Git commands.
People who operate only through the portal cannot do that.

The changes to take in include changes to workflows (`.github/workflows/`). GitHub requires a dedicated permission
(`workflows: write`) to rewrite workflows.

## Decision

The public introduction site gets a page for updates (`update.html`). It is opened from the Admin page of the portal.

1. On GitHub, the person creates a GitHub App that is used only for this update and installs it on their repository (two buttons).
   Its permissions are only `contents: write`, `workflows: write` and `metadata: read`.
2. The page places a branch with the template's changes (`update/<template version>`) in the user's repository.
3. The page removes the app from the repository. The key is kept only in that tab and thrown away at the end.
4. The person opens a pull request on GitHub, looks at the checks and the plan, and merges it.

The protection of `main`, the permissions of the portal's GitHub App and the setup flow do not change.

### The portal's GitHub App must not rewrite workflows

Giving `workflows: write` to the portal's app would let one button in the portal do the update. But whoever can rewrite workflows
can run their own workflow on a pull request and make the required check (Static checks) look passed
(anyone with write access can set the result of a check). A compromised portal could then put any code into `main`, and the
protection of the apply identities, which trust only `main` ([ADR-0034](ADR-0034-apply-identities-trust-only-main.en.md)), would break.
Restoring it needs a stronger protection of `main`, such as required approval by code owners, which also makes everyday changes harder.

So this uses the same way as the protection of `main` (a throwaway app). The person grants the strong permission on GitHub, knowingly, and it is gone in minutes.

### The person opens the pull request

The checks do not let a pull request made by a non-human, such as the portal's app, change anything other than landing zones, teams
and platform settings ([ADR-0009](ADR-0009-portal-requests-become-pull-requests.en.md)). A pull request made by the update app would stop there.
The app only places the branch. The person opens and merges the pull request.

### What to take in is decided file by file

For each file, three versions are compared: the version taken in before (the base), the latest version of the template, and the user's current one. Text is never merged.

| Template | User | What happens |
|:--|:--|:--|
| Unchanged | — | Left alone |
| Changed (added, deleted) | Unchanged | Set to the template's version |
| Changed | Changed to the same content | Left alone |
| Changed | Changed to different content (under `config/`) | The user's file is kept and shown on the page |
| Changed | Changed to different content (elsewhere) | Set to the template's version and shown on the page |

`config/` holds the settings the user writes. The setup rewrites them and removes the sample landing zone and team. A change in the
template does not overwrite them or bring the samples back (a settings file the user deleted is not restored, and not reported, even when the template changed it). Other files are meant to be used as the template has them, so the
template's version wins. The previous content stays on `main`, so a change to keep can be put back on the branch of the pull request.

The version taken in is recorded in `.github/template-version` in the user's repository (the template does not have this file). A
recorded version the template does not have is treated as unknown. The
first time, when there is no record, the base is the template commit whose content equals the first commit of the user's repository
(a repository made from a template starts with the content the template had at that time). If that is still unknown, every file outside
`config/` is set to the latest version, and files the template deleted and the files under `config/` are left as they are.

### The content is checked before the branch is made

Before the branch is made, the numbers (Git hashes) of the placed files are compared with the template's. Files that differ are
placed again as they are. If they still differ, no branch is made.

### What would be taken in is shown before the app is created

A public repository can be compared without signing in. The titles of the changes and the number of files are shown before the app is
created. If the repository is up to date, no app is created. A private repository is compared after the app is installed.

### The template is read without the key when the key is refused

The template is public. The update reads it with the key of the app, which has a large request limit. When the key is refused, it
reads without a key (60 requests an hour, so an update with many files can stop partway; trying again continues from there).

## What was verified

- The first commit of a repository made from the template had the same content as the template's commit at that time (verification repository, 2026-12-24).
- Comparing the verification repository and the template by these rules gave "nothing to take in" after the changes had been taken in by hand (same day).
- GitHub's documentation: anyone with write access to a repository can set the result of a check. The API that creates a tree deletes a file when `sha` is `null`.
- Screen tests (with a fake GitHub) cover every row of the table above, a private repository, an unknown base, placed content that differs,
  and a template that cannot be read with the key.
- From creating the app to placing the branch cannot be run against the real GitHub from the author's environment (someone has to choose the buttons).
  The protection of `main`, which uses the same flow, works on the real GitHub. GitHub's documentation does not say whether the key
  of an app can read a public repository it is not installed on (the key of Actions can). The fallback above covers the case where it cannot.

## Alternatives considered

| Alternative | Why it was not chosen |
|:--|:--|
| Give `workflows: write` to the portal's GitHub App and let a button in the portal create the pull request | As above, a compromised portal could put anything into `main`. Restoring the protection makes the protection of `main` and the setup complex |
| A workflow in the user's repository takes the changes in | The `GITHUB_TOKEN` of Actions cannot rewrite workflows. Another key would have to be stored in the repository |
| A procedure with Git commands | People who operate only through the portal cannot do it. It cannot be done on a smartphone either |
| Merge the text three ways | Conflicts would have to be resolved by a person on the page. Files outside `config/` are meant to be used as the template has them, so it is not needed |

## Consequences

- Each update takes two buttons on GitHub. The used app can do nothing but stays on GitHub (the page shows where to delete it).
- If the user changed files outside `config/` and the template changed them too, they become the template's version. The page and the diff of the pull request show which.
- When the template changes the shape of a settings file, the user's settings are kept, and the checks of the pull request report the missing items.
- The code of the pages on the introduction site is the one on `main` of the author's repository. The page receives the key of the app, as in the setup.
