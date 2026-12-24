---
id: ADR-0013
title: Keep documents in the repository and show them in the portal
status: approved
updated: 2026-12-22
source_hash: "c983bebae1be"
---

# ADR-0013: Keep documents in the repository and show them in the portal

## Context

If the requirements, design documents, operations procedures and user guides are kept somewhere other than the
code (a wiki, a shared folder), the documents do not change when the code changes, and nobody knows which one is
right.
On the other hand, making users come and read GitHub is unfriendly, and the questions agent also needs to refer
to the documents.

## Decision

- Documents are kept as Markdown in `docs/` of this repository. Changes are made by pull request, in the same pull
  request as the code change.
- At the top of each document, write the ID, title, status, audience and update date. CI checks the front matter,
  that IDs match file names, and broken links.
- Documents do not link to the landing zone and team definitions (`config/landing-zones/`, `config/teams/`).
  Write only the path. Requests add these files, and they may be deleted after a removal, so a link would fail
  the checks of the pull request that deletes a definition. CI checks this.
- Content that follows from the configuration (the document list, the table of toggles) is generated from the
  configuration and the schemas. CI also checks that the generated content is up to date.
- Design decisions are recorded in this format (ADR). To replace a decision, write a new record and mark the old one
  as Superseded.
  To add details or verified results without changing the decision, add to the same record.
- The portal shows the documents on `main`. Documents whose audience is "user" are listed at the entrance for users.
- The questions agent answers by referring to the same documents.

## Reasons

- There is one source of truth for the documents. What the portal shows is always the same as `main`.
- Reviews and history are kept with the same mechanism as the code.

## Consequences

- Fixing a document also needs a pull request. Users cannot fix documents directly, so their comments are taken as
  questions.
- The repository is public, so the documents are public too. Content that cannot be made public is not written.
