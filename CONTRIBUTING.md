# Contributing

[日本語](CONTRIBUTING.ja.md)

Thank you for your interest. This repository builds an Azure landing zone with Terraform and runs a
self-service portal on top of it. Issues and pull requests are welcome.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Report security problems
privately, as described in [SECURITY.md](SECURITY.md).

## Before you start

- For a bug, open an issue with the **Bug report** form. For a larger change, open a **Feature request**
  first, so the design can be agreed before you write code.
- Read the design documents in [docs/](docs/README.en.md). Decisions and their reasons are recorded as ADRs
  in [docs/adr/](docs/adr/). A change that goes against an ADR needs a new ADR.
- Japanese is the source language of the documents, code comments and commit messages. You may write
  in English; a maintainer will translate it. English versions of the documents are kept in step with
  the Japanese ones (see [Documents](#documents)).

## Set up

| Tool | Version | Used for |
|:--|:--|:--|
| [uv](https://docs.astral.sh/uv/) | latest | Python 3.13 and all Python tooling (`uv sync`) |
| [Terraform](https://developer.hashicorp.com/terraform/install) | 1.17 | the stacks in `stacks/` |
| [TFLint](https://github.com/terraform-linters/tflint) | latest | Terraform lint (`uv run alzkit terraform check`) |
| [Node.js](https://nodejs.org/) | 26 (`portal/.node-version`) | the portal front end in `portal/` |

```bash
uv sync
```

```bash
cd portal && npm ci
```

You do not need an Azure subscription for most changes. The portal runs with sample data, without
Azure or GitHub. Build the screens once, start it, and open <http://127.0.0.1:8000>:

```bash
(cd portal && npm run build)
```

```bash
uv run alzportal --demo
```

The bar at the top switches who is looking (a user, a platform administrator) and the platform state.

## Checks

The same checks run in CI (`.github/workflows/ci.yaml` and `portal.yaml`). Run the ones that match
your change before you open a pull request.

```bash
uv run ruff format --check . && uv run ruff check .
```

```bash
uv run alzkit validate --strict
```

```bash
uv run alzkit docs generate && uv run alzkit docs check
```

```bash
uv run pytest tests/unit
```

```bash
uv run alzkit terraform check
```

After changing stacks, modules, schemas or the code that reads the settings, plan every combination that
the platform settings allow (no connection to Azure; takes a few minutes; choose one with `-k`):

```bash
uv run pytest tests/combinations
```

```bash
cd portal && npm run check && npm run build
```

```bash
uv run --group e2e playwright install chromium
```

```bash
uv run --group e2e pytest tests/e2e
```

`tests/plan` (checks on Terraform plans) and `tests/spec` (live specs against Azure) need Azure access
and run in the pipeline. See [ADR-0007](docs/adr/ADR-0007-testing.en.md).

## Pull requests

- Keep one topic per pull request, and update the documents and tests in the same pull request.
- `main` is protected: a pull request and a passing **Static checks** job are required.
- Pull requests from forks never get Azure credentials. The plan and live specs run after a maintainer
  brings the change into a branch of this repository.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/) prefixes
  (`feat:`, `fix:`, `docs:`, `chore:`, `test:`, `refactor:`), with the summary in Japanese or English.
- GitHub Actions are pinned to a full commit SHA with the version in a comment
  (`uses: owner/action@<sha> # vX.Y.Z`).
- Never commit secrets, personal data or real billing IDs. Sample data uses `contoso.example`,
  `example.com` and documentation IP ranges.

## Documents

- Documents live in `docs/` with front matter (`id`, `title`, `status`, `updated`). File names start
  with the ID (`ADR-0042-...md`).
- Tables marked `<!-- generated:... -->` are generated. Edit the source (config, schema or front matter)
  and run `uv run alzkit docs generate`.
- The Japanese file is the source. Its English translation sits next to it (`X.md` → `X.en.md`) and
  records, in `source_hash`, which version of the source it translates
  ([ADR-0048](docs/adr/ADR-0048-bilingual-documents-and-portal.en.md)). `uv run alzkit docs check` fails
  when a document has no English version and warns when a translation fell behind.
- When you change a Japanese document, update the English one too and run
  `uv run alzkit docs translated docs/<path>/X.en.md`, or leave it for a maintainer: the weekly update
  check opens a `translations` issue listing stale translations (`uv run alzkit docs translations`).
- When you show an excerpt of code, write `(Lines 3 to 11 of [name](path))` right after the code block.
  `uv run alzkit docs check` makes sure it matches those lines and, when they moved, tells you the
  current line numbers (English versions are compared with the Japanese one by source and lines only).
  For files that requests rewrite (`config/settings.yaml`, `config/landing-zones/`, `config/teams/`), write
  `(From [name](path))` without line numbers: a request's pull request cannot fix documents along with it.
- Use the terms in the glossary of ADR-0048, in documents and in the portal.

## Keeping up to date

How dependencies, Azure API versions, the Azure Landing Zones library and models are checked and
updated is described in [MAINTAINING.md](MAINTAINING.md).

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
