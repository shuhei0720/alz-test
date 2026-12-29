"""API の文言の言語（ADR-0048）。"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from alzportal import i18n
from alzportal.i18n import t

from .conftest import sign_in

pytestmark = pytest.mark.req("FR-PRT-37")

SOURCE = Path(__file__).resolve().parents[3] / "src" / "alzportal"
JAPANESE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")

JAPANESE_ONLY: dict[str, set[str]] = {
    # ファイル（src/alzportal からの相対パス）: 日本語のままでよい関数やクラスの名前
    # （"*" はファイル全体）。画面には出ず、リポジトリと基盤の言語（日本語）で残すもの。
    # 足すときは、理由を書く。
    # build: 手元の確認用の --as の利用者名、notify: 運用者向けの標準エラーと、
    # 定期ジョブが送る試しのメール、main: argparse のヘルプ
    "__main__.py": {"build", "notify", "main"},
    # モデルに添える「ポータルから」の情報。指示文と同じ日本語
    "agents/conversations.py": {"_context"},
    # 答える言語のモデルへの指示。指示文と同じ日本語
    "agents/definitions.py": {"answer_language"},
    # 評価はパイプライン（リクエストの外）で動く。採点の指示と入力はモデルへの文、
    # 結果と報告（Issue）は評価のデータ
    "agents/evaluation.py": {"*"},
    # モデルへの返事（呼び出しの上限など）と、画面に出ない例外（画面の文は api/errors.py が返す）、
    # ログ
    "agents/foundry.py": {"*"},
    # ツールの説明と、ツールが返す文。モデルへの文で、画面には出ない
    "agents/tools.py": {"*"},
    # 見本の人の名前、払い出しの定義（申請の中身）、Azure にあるサブスクリプションの名前、
    # 実行の題（コミットメッセージ）、検査の落ちた理由（パイプラインが基盤の言語で書く注釈）。
    # どれもデータ
    "demo_personas.py": {"_personas"},
    "demo_config.py": {"_landing_zones", "_settings"},
    "demo_azure.py": {"subscriptions"},
    "demo_github.py": {"reset_runs", "busy", "_annotations"},
    # 予約の説明（基盤の設定）と、connectivity スタックが Azure に書くプールの説明。
    # データ
    "demo_addresses.py": {"reservations", "Pools"},
    # 質問の語や、ポータルがモデルに添える文との照合と、見本の評価の結果（評価のデータ。
    # 本物も日本語）
    "demo_agents.py": {"_blocked", "_wants_a_design", "_heard", "evaluation"},
    # config/policy.yaml に書いた、基盤全体の適用除外の理由。データ
    "demo_insights.py": {"_platform_exemptions"},
    # チームの定義（config/teams）と、Entra ID の人の名前。データ
    "demo_teams.py": {"_teams", "_people"},
    # リポジトリに書く YAML の先頭のコメント
    "forms.py": {"header"},
    # GitHub App の説明（GitHub に保存される）と、ログにだけ出る KeyError の文
    "github.py": {"manifest", "_installation_token"},
    # 定期通知のメールと試しのメール（基盤の言語、ADR-0048）
    "notices.py": {"_compose", "_describe", "_test_message"},
    # 「・」は箇条書きの印。画面（SubscriptionFindings の Lines）が読んで外すもので、
    # 表示されない
    "posture.py": {"_Lines"},
    # PR の題と本文、コミットの文、PR の本文の見積もりの行
    "requests.py": {"_open_pull", "_commit_message", "_estimate_lines"},
    # 内部の ValueError。画面には出ない（詳細なしの 500）
    "vault.py": {"import_pem"},
}
"""日本語のままでよいところ。PR の本文とコミットメッセージ、定期通知のメール、ログ（ADR-0048）。"""

LOGGING = {"debug", "info", "warning", "error", "exception", "critical"}


def test_language_is_chosen_from_accept_language() -> None:
    assert i18n.parse("en-US,en;q=0.9") == "en"
    assert i18n.parse("ja") == "ja"
    assert i18n.parse("fr-FR, en;q=0.5") == "en"
    assert i18n.parse("de") == "ja"
    assert i18n.parse(None) == "ja"


def test_text_follows_the_language_of_the_request() -> None:
    assert t("日本語", "English") == "日本語"
    with i18n.using("en"):
        assert t("日本語", "English") == "English"
        assert i18n.pick({"ja": 1, "en": 2}) == 2
    assert i18n.current() == "ja"


def test_api_answers_in_the_language_of_the_screen(client: TestClient) -> None:
    sign_in(client, "sato")
    japanese = client.get("/api/requests/999999")
    english = client.get("/api/requests/999999", headers={"Accept-Language": "en"})

    assert japanese.status_code == english.status_code == 404
    assert JAPANESE.search(japanese.json()["detail"])
    assert not JAPANESE.search(english.json()["detail"])
    assert english.headers["Vary"] == "Accept-Language"


def _japanese_only(relative: str, stack: list[str]) -> bool:
    allowed = JAPANESE_ONLY.get(relative, set())
    return "*" in allowed or any(name in allowed for name in stack)


def _untranslated(path: Path) -> list[str]:
    """`t()` の外にある、日本語の文字列。docstring、`t()` と `pick()` の日本語、ログは除く。"""
    relative = path.relative_to(SOURCE).as_posix()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped: set[int] = set()
    found: list[str] = []

    for node in ast.walk(tree):
        # docstring
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                skipped.add(id(body[0].value))
        # 属性の docstring（代入の直後の文字列）
        if hasattr(node, "body") and isinstance(node.body, list):
            for before, after in zip(node.body, node.body[1:], strict=False):
                if (
                    isinstance(before, ast.Assign | ast.AnnAssign)
                    and isinstance(after, ast.Expr)
                    and isinstance(after.value, ast.Constant)
                ):
                    skipped.add(id(after.value))
        if isinstance(node, ast.Call):
            function = node.func
            name = (
                function.attr
                if isinstance(function, ast.Attribute)
                else getattr(function, "id", "")
            )
            # t(日本語, 英語) の日本語と、ログ
            if name == "t" or (name in LOGGING and isinstance(function, ast.Attribute)):
                for argument in node.args:
                    for inner in ast.walk(argument):
                        skipped.add(id(inner))
            # pick({"ja": ..., "en": ...}) の日本語
            if name == "pick" and node.args and isinstance(node.args[0], ast.Dict):
                for key, value in zip(node.args[0].keys, node.args[0].values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "ja":
                        for inner in ast.walk(value):
                            skipped.add(id(inner))

    def visit(node: ast.AST, stack: list[str]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            stack = [*stack, node.name]
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and JAPANESE.search(node.value)
            and id(node) not in skipped
            and not _japanese_only(relative, stack)
        ):
            where = ".".join(stack) or "<module>"
            found.append(f"{relative}:{node.lineno} ({where}): {node.value[:40]!r}")
        for child in ast.iter_child_nodes(node):
            visit(child, stack)

    visit(tree, [])
    return found


@pytest.mark.parametrize(
    "path", sorted(SOURCE.rglob("*.py")), ids=lambda path: path.relative_to(SOURCE).as_posix()
)
def test_every_japanese_text_has_english(path: Path) -> None:
    """画面に出る文言は、`t(日本語, 英語)` か `pick({"ja": ..., "en": ...})` で両方を書く。"""
    assert _untranslated(path) == []
