## What and why / 何を、なぜ

<!-- Link the issue or ADR. / Issue か ADR へのリンク。 -->

## Checks / 確かめたこと

- [ ] `uv run ruff format --check . && uv run ruff check .`
- [ ] `uv run alzkit validate --strict`
- [ ] `uv run alzkit docs generate && uv run alzkit docs check`
- [ ] Tests for the change / 変更に合うテスト (`tests/unit`, `tests/e2e`, `tests/plan`, `tests/spec`)
- [ ] Documents updated in this pull request / 文書をこの PR で更新した
- [ ] No secrets, personal data or real billing IDs / シークレット、個人の情報、実際の請求の ID を含まない

## Azure impact / Azure への影響

<!-- New or deleted resources, cost, policies that may deny. Write "none" if none. / 増える・消えるリソース、費用、拒否しうるポリシー。なければ「なし」。 -->
