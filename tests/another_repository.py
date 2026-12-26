"""作業ツリーの設定を、ほかの人が写して初期設定を済ませたリポジトリのものに書き換える。

CI が使う。単体テストと文書の検査は、写したリポジトリでも、設定を変えた後でも通ること
（ADR-0007）。落ちると、必須のチェックが通らず、設定を変える PR がマージできなくなる。

    uv run python tests/another_repository.py
    uv run pytest
    git checkout -- config lib && git clean -fdq config lib
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from alzkit import config
from alzkit.config import GitHubRepository
from alzkit.paths import RepoPaths, find_repo_root
from alzsetup import settings

ANSWERS = settings.Answers(
    root_id="ctso",
    root_display_name="Fabrikam 基盤",
    subscriptions={
        role: f"{str(number) * 8}-0000-4000-8000-000000000000"
        for number, role in enumerate(settings.ROLES, 1)
    },
    # 選べるリージョン（alzkit.config.VERIFIED_REGIONS）の最後のものを、1 つだけ使う。
    # ひな形（2 リージョン）と、数とアドレスの範囲が違う。
    regions=[{"name": list(config.VERIFIED_REGIONS)[-1], "address_space": "10.40.0.0/16"}],
    contacts=["ops@fabrikam-sample.com"],
    budgets={"control_plane": 100, "management": 200, "connectivity": 300, "security": 400},
)
# 番号は、見本の世界（tests/setup_world.py）のリポジトリと違うものにする。同じだと、見本が、
# 初期設定を済ませた自分のリポジトリだと見なして、前の答えから始めてしまう。
REPOSITORY = GitHubRepository(
    owner="fabrikam", owner_id=5151, repository="landing-zones", repository_id=123456
)


def main() -> None:
    paths = RepoPaths(find_repo_root())
    chosen = config.load(paths.config).profile
    edited = settings.edit(
        paths, ANSWERS, tenant_id="11111111-2222-4333-8444-555555555555", repository=REPOSITORY
    )
    with tempfile.TemporaryDirectory() as scratch:
        _, edited = settings.write(paths, edited, Path(scratch) / "new")
    for path in (*edited.removed, settings.SEED):
        (paths.root / path).unlink(missing_ok=True)
    for path, text in edited.files.items():
        (paths.root / path).write_text(text, encoding="utf-8")
    # プロファイルも、いま選んでいないものに替える。
    other = next(name for name in ("production", "free") if name != chosen)
    file = paths.config / config.SETTINGS_FILE
    before = file.read_text(encoding="utf-8")
    after = before.replace("\nprofile: free\n", f"\nprofile: {other}\n")
    assert f"\nprofile: {other}\n" in after
    file.write_text(after, encoding="utf-8")
    # 書き出しを試す間は、ログの書き出し先をロックしない（ADR-0042）。それも、いまと逆にする。
    file = paths.config / "logging.yaml"
    before = file.read_text(encoding="utf-8")
    after = re.sub(
        r"(?<=\n  locked: )(true|false)(?=\n)",
        lambda found: "false" if found[0] == "true" else "true",
        before,
    )
    assert after != before
    file.write_text(after, encoding="utf-8")


if __name__ == "__main__":
    main()
