"""ひな形の直しを取り込む画面（portal/site/update.html）を、本物のブラウザーで動かす。

GitHub は、偽物（tests/setup_world.py と tests/git_world.py）。
画面は、ビルドしたものをそのまま使う。
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from alzkit.paths import RepoPaths
from tests.e2e.conftest import REPO
from tests.git_world import Git
from tests.setup_world import REPOSITORY, World

OURS = f"{REPOSITORY.owner}/{REPOSITORY.repository}"
TEMPLATE = re.search(
    r'TEMPLATE = "([^"]+)"', (REPO / "portal/src/template.ts").read_text(encoding="utf-8")
)[1]
VERSION = ".github/template-version"
PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0, 1, 2, 0xFF])

BASE = {
    "README.md": "# 基盤\n".encode(),
    ".github/workflows/ci.yaml": b"name: CI\n",
    "src/app.py": b"print('1')\n",
    "docs/old.md": "古い文書\n".encode(),
    "portal/public/logo.png": PNG,
    "config/settings.yaml": b"budget: 1000\n",
    "config/landing-zones/sample.yaml": b"name: sample\n",
}
"""ひな形の、利用者がリポジトリを作ったときの中身。"""


class Repositories:
    """ひな形と、そこから作った利用者のリポジトリ。"""

    def __init__(self, page: Page, site: str, *, generated: bool = True) -> None:
        self.page, self.site = page, site
        self.world = World(RepoPaths(REPO), pace=0.1)
        self.world.site = site
        self.world.browser(page)
        self.git = self.world.git = Git()
        self.base = self.git.commit(TEMPLATE, "feat: はじめの版", BASE)
        first = BASE if generated else {**BASE, "README.md": b"# mine\n"}
        self.git.commit(OURS, "Initial commit", first)
        # 利用者は、初期設定で、自分の設定を書き、見本の払い出しを消している。
        self.settings = b"budget: 3000\n"
        self.git.commit(
            OURS,
            "feat: 初期設定",
            {"config/settings.yaml": self.settings, "config/landing-zones/sample.yaml": None},
        )

    def release(self) -> str:
        """ひな形に、直しが 2 つ入る。新しいほうのコミットを返す。"""
        self.git.commit(
            TEMPLATE,
            "fix: 検査を直す",
            {".github/workflows/ci.yaml": b"name: CI\non: push\n", "src/app.py": b"print('2')\n"},
        )
        return self.git.commit(
            TEMPLATE,
            "feat: 画面を足す",
            {
                "src/new.py": b"new = True\n",
                "docs/old.md": None,
                "portal/public/logo.png": PNG[::-1],
            },
        )

    def open(self) -> None:
        self.page.goto("about:blank")
        self.page.goto(f"{self.site}/update.html#{OURS}")

    def take(self) -> None:
        """GitHub のボタンを 2 回押して、取り込みが終わるのを待つ。"""
        self.page.get_by_role("button", name="GitHub で始める").click()
        self.page.get_by_role("link", name="Create GitHub App").click()
        self.page.get_by_role("link", name="Install").click()
        expect(self.page.get_by_role("link", name="GitHub の画面で消す")).to_be_visible(
            timeout=30_000
        )

    def branch(self, version: str) -> dict[str, bytes]:
        return self.git.files(OURS, f"update/{version[:7]}")


@pytest.mark.req("FR-SET-07")
def test_template_changes_become_a_branch(page: Page, site: str) -> None:
    """ひな形の直しだけが、ブランチに入る。設定は変えない。終わると、App は外れ、鍵は残らない。"""
    repositories = Repositories(page, site)
    latest = repositories.release()
    head = repositories.git.branches[OURS, "main"]
    repositories.open()
    # App を作る前に、何が入るかが分かる。
    expect(page.get_by_text("取り込める直しが、2 件あります")).to_be_visible()
    expect(page.get_by_text("feat: 画面を足す")).to_be_visible()
    expect(page.get_by_text("ひな形の版に合わせるファイル: 4、消すファイル: 1")).to_be_visible()
    repositories.take()

    expect(page.get_by_text("直しを入れたブランチを置きました")).to_be_visible()
    # 利用者が消した見本の払い出しは、ひな形が変えていないので、戻らない。
    template = repositories.git.files(TEMPLATE, "main")
    del template["config/landing-zones/sample.yaml"]
    assert repositories.branch(latest) == {
        **template,
        "config/settings.yaml": repositories.settings,
        VERSION: f"{latest}\n".encode(),
    }
    made = repositories.git.commits[repositories.git.branches[OURS, f"update/{latest[:7]}"]]
    assert made["parents"] == [head]
    assert "- fix: 検査を直す" in made["message"]
    assert repositories.git.branches[OURS, "main"] == head
    expect(page.get_by_role("link", name="GitHub でプル リクエストを作る")).to_have_attribute(
        "href", f"https://github.com/{OURS}/compare/main...update/{latest[:7]}?quick_pull=1"
    )
    expect(page.get_by_text("あなたも変えていたファイル")).to_have_count(0)
    expect(page.get_by_text("ひな形の側でも変わった設定")).to_have_count(0)
    assert not repositories.world.installed
    assert repositories.world.app.startswith("alz-update-")
    assert "PRIVATE KEY" not in page.evaluate("sessionStorage.getItem('alzupdate')")


@pytest.mark.req("FR-SET-07")
def test_changes_on_both_sides_are_reported(page: Page, site: str) -> None:
    """両方が変えたファイル。設定は利用者のものを残し、そのほかはひな形の版にして、どれかを出す。"""
    repositories = Repositories(page, site)
    git = repositories.git
    git.commit(OURS, "docs: 自分の説明", {"README.md": b"# ours\n", "docs/old.md": b"mine\n"})
    repositories.release()
    latest = git.commit(
        TEMPLATE,
        "feat: 設定を足す",
        {
            "README.md": b"# new\n",
            "config/settings.yaml": b"budget: 1000\nalerts: true\n",
            "config/landing-zones/sample.yaml": b"name: sample\nkind: corp\n",
            "config/new.yaml": b"added: true\n",
        },
    )
    repositories.open()
    repositories.take()

    files = repositories.branch(latest)
    assert files["README.md"] == b"# new\n"
    assert "docs/old.md" not in files
    assert files["config/settings.yaml"] == repositories.settings
    # 利用者が消した見本は、戻さないし、知らせない。ひな形が足した設定のファイルは、入れる。
    assert "config/landing-zones/sample.yaml" not in files
    assert files["config/new.yaml"] == b"added: true\n"
    overwritten = page.locator(".callout", has_text="あなたも変えていたファイル")
    expect(overwritten.get_by_role("listitem")).to_have_text(["README.md", "docs/old.md"])
    kept = page.locator(".callout", has_text="ひな形の側でも変わった設定")
    expect(kept.get_by_role("listitem")).to_have_text(["config/settings.yaml"])
    # ひな形の側の変更を、見に行ける。
    expect(kept.get_by_role("link", name="config/settings.yaml")).to_have_attribute(
        "href", f"https://github.com/{TEMPLATE}/commits/{latest}/config/settings.yaml"
    )


@pytest.mark.req("FR-SET-07")
def test_next_update_starts_from_the_recorded_version(page: Page, site: str) -> None:
    """取り込んだ版は、リポジトリに控える。次は、そこからの直しだけを取り込む。最新なら、何もしない。"""
    repositories = Repositories(page, site)
    git = repositories.git
    first = repositories.release()
    repositories.open()
    repositories.take()
    # プル リクエストをマージした。
    git.branches[OURS, "main"] = git.branches[OURS, f"update/{first[:7]}"]
    repositories.open()
    expect(page.get_by_text("最新です")).to_be_visible()
    expect(page.get_by_role("button", name="GitHub で始める")).to_have_count(0)

    # 利用者が直したファイルを、ひな形は、その後は変えていない。上書きしない。
    git.commit(OURS, "fix: 自分の直し", {"src/app.py": b"print('mine')\n"})
    second = git.commit(TEMPLATE, "docs: 説明を足す", {"docs/guide.md": "説明\n".encode()})
    repositories.open()
    expect(page.get_by_text("取り込める直しが、1 件あります")).to_be_visible()
    repositories.take()
    files = repositories.branch(second)
    assert files["src/app.py"] == b"print('mine')\n"
    assert files["docs/guide.md"] == "説明\n".encode()
    assert files[VERSION] == f"{second}\n".encode()
    expect(page.get_by_text("あなたも変えていたファイル")).to_have_count(0)


@pytest.mark.req("FR-SET-07")
def test_private_repository_is_checked_with_the_app(
    page: Page, site: str, browser_errors: list[str]
) -> None:
    """非公開のリポジトリは、App を入れてから調べる。取り込むものがなければ、ブランチを置かない。"""
    repositories = Repositories(page, site)
    git = repositories.git
    git.private.add(OURS)
    # サインインなしでは読めないので、GitHub は 404 を返す。
    with page.expect_event("console", lambda message: "404" in message.text):
        repositories.open()
    browser_errors.clear()
    expect(page.get_by_role("button", name="GitHub で始める")).to_be_visible()
    expect(page.get_by_text("最新です")).to_have_count(0)
    repositories.take()
    expect(page.get_by_text("取り込む直しは、ありません。")).to_be_visible()
    assert [branch for name, branch in git.branches if name == OURS] == ["main"]
    assert not git.writes
    assert not repositories.world.installed


@pytest.mark.req("FR-SET-07")
def test_unknown_origin_leaves_settings_alone(page: Page, site: str) -> None:
    """ひな形のどの版から作ったかが分からないとき。設定のほかを、最新に合わせる。"""
    repositories = Repositories(page, site, generated=False)
    latest = repositories.release()
    repositories.git.commit(TEMPLATE, "feat: 設定を足す", {"config/new.yaml": b"added: true\n"})
    latest = repositories.git.branches[TEMPLATE, "main"]
    repositories.open()
    expect(page.get_by_text("ひな形の版に合わせるファイル: 5、消すファイル: 0")).to_be_visible()
    repositories.take()

    files = repositories.branch(latest)
    template = repositories.git.files(TEMPLATE, "main")
    assert {path: content for path, content in files.items() if not path.startswith("config/")} == {
        **{path: content for path, content in template.items() if not path.startswith("config/")},
        "docs/old.md": BASE["docs/old.md"],
        VERSION: f"{latest}\n".encode(),
    }
    assert files["config/settings.yaml"] == repositories.settings
    assert "config/new.yaml" not in files
    expect(page.get_by_text("前に取り込んだ版が、分かりませんでした")).to_be_visible()
    kept = page.locator(".callout", has_text="ひな形の側でも変わった設定")
    expect(kept.get_by_role("listitem")).to_have_text(
        ["config/landing-zones/sample.yaml", "config/new.yaml", "config/settings.yaml"]
    )


@pytest.mark.req("FR-SET-07")
def test_recorded_version_the_template_does_not_have_is_unknown(
    page: Page, site: str, browser_errors: list[str]
) -> None:
    """控えが、ひな形にない版（書き間違いなど）でも、止まらない。分からないものとして扱う。"""
    repositories = Repositories(page, site)
    repositories.git.commit(OURS, "chore: 控え", {VERSION: b"0123456789abcdef" * 2 + b"01234567\n"})
    latest = repositories.release()
    repositories.open()
    repositories.take()
    # その版を、ひな形に聞いて、404 が返っている。
    assert browser_errors and all("404" in error for error in browser_errors)
    browser_errors.clear()
    files = repositories.branch(latest)
    assert files["src/new.py"] == b"new = True\n"
    assert files["config/settings.yaml"] == repositories.settings
    assert files[VERSION] == f"{latest}\n".encode()
    expect(page.get_by_text("前に取り込んだ版が、分かりませんでした")).to_be_visible()


@pytest.mark.req("FR-SET-07")
def test_template_is_read_without_the_key_when_the_key_is_refused(
    page: Page, site: str, browser_errors: list[str]
) -> None:
    """App の鍵で、ひな形（公開）を読めなくても、鍵なしで読んで、取り込む。"""
    repositories = Repositories(page, site)
    latest = repositories.release()
    repositories.git.keyless = {TEMPLATE}
    repositories.open()
    repositories.take()
    # 鍵での読み取りが、断られている。
    assert browser_errors and all("404" in error for error in browser_errors)
    browser_errors.clear()
    assert repositories.branch(latest)["portal/public/logo.png"] == PNG[::-1]


@pytest.mark.req("FR-SET-07")
def test_content_is_checked_before_the_branch_is_made(page: Page, site: str) -> None:
    """置いた中身が、ひな形と 1 バイトでも違えば、そのまま置き直す。"""
    repositories = Repositories(page, site)
    latest = repositories.release()
    repositories.git.mangle = True
    repositories.open()
    repositories.take()
    assert repositories.branch(latest)["src/app.py"] == b"print('2')\n"
    assert repositories.git.writes.count("POST /git/blobs") == 4


@pytest.mark.req("FR-SET-07")
def test_branch_is_not_made_from_content_that_differs(page: Page, site: str) -> None:
    """置き直しても、ひな形と違うままなら、ブランチを作らない。どのファイルかを出す。"""
    repositories = Repositories(page, site)
    latest = repositories.release()
    repositories.git.mangle = repositories.git.corrupt = True
    repositories.open()
    page.get_by_role("button", name="GitHub で始める").click()
    page.get_by_role("link", name="Create GitHub App").click()
    page.get_by_role("link", name="Install").click()
    expect(page.get_by_role("alert")).to_contain_text(
        "ひな形と同じになりませんでした（.github/workflows/ci.yaml）", timeout=30_000
    )
    assert (OURS, f"update/{latest[:7]}") not in repositories.git.branches


@pytest.mark.req("FR-SET-07")
def test_update_can_be_tried_again(page: Page, site: str) -> None:
    """GitHub に断られたら、理由を出す。もう一度試すと、続きからできる。"""
    repositories = Repositories(page, site)
    latest = repositories.release()
    page.goto(f"{site}/update.html")
    expect(page.get_by_text("取り込む先のリポジトリが、分かりません")).to_be_visible()

    repositories.open()
    page.get_by_role("button", name="GitHub で始める").click()
    page.get_by_role("link", name="Create GitHub App").click()
    # 入れる前に戻ってきた（App が、まだ入っていない）。
    repositories.world.back = f"{site}/update.html"
    page.get_by_role("link", name="Install").click()
    repositories.world.installed = False
    page.goto(f"{site}/update.html?installation_id=1")
    expect(page.get_by_role("alert")).to_contain_text(f"{OURS} に入っていません")
    assert (OURS, f"update/{latest[:7]}") not in repositories.git.branches

    repositories.world.installed = True
    page.get_by_role("button", name="もう一度試す").click()
    expect(page.get_by_text("直しを入れたブランチを置きました")).to_be_visible(timeout=30_000)
    assert repositories.branch(latest)["src/new.py"] == b"new = True\n"
