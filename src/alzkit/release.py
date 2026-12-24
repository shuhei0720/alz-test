"""ポータルの配布物を作り、ストレージに置く（docs/adr/ADR-0032-portal-release-without-registry.md）。

配布物は、アプリ（alzkit、alzportal、ビルド済みの画面）、依存ライブラリ、設定と文書をまとめた
1 つの tar.gz。Container App は、起動のときにこれを読んで展開する（stacks/portal/start.py）。

    app/    アプリと依存ライブラリ。PYTHONPATH に入れる
    repo/   config/、schemas/、docs/

    (cd portal && npm ci && npm run build)             先に、画面をビルドする
    uv run alzkit ci release build <ファイル>           作る
    uv run alzkit ci release upload <名前> <ファイル>   ストレージに置く（パイプライン用）
"""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx

from alzkit import naming
from alzkit.arm import TokenCredential
from alzkit.ci import STORAGE_API_VERSION, STORAGE_SCOPE
from alzkit.config import Platform
from alzkit.paths import RepoPaths

# 配布物を動かす Python の版と、OS の種類。
# Container App のイメージ（stacks/portal/main.tf）と合わせる。
PYTHON_VERSION = "3.12"
PYTHON_PLATFORM = "x86_64-manylinux_2_28"
PACKAGES = ("alzkit", "alzportal")
SCREEN = "alzportal/static/index.html"
CONTENT = ("config", "schemas", "docs")
SUFFIX = ".tar.gz"
# ストレージに残す配布物の数。新しい順に残し、古いものは消す。前の版に戻すときは、作り直す。
KEEP = 10
# ロールの割り当てが効くのを待つ回数（10 秒ごと）。
WAIT_FOR_ROLE = 30
# エージェントの最後の評価の結果（tests/agents）。配布物と同じコンテナーに置き、ポータルが
# 管理の画面に出す。質問と答えの本文は入れない（src/alzportal/agents/evaluation.py の summary）。
EVALUATION = "evaluation.json"


def evaluation_url(platform: Platform) -> str:
    """評価の結果の置き場所。"""
    portal = naming.portal(platform)
    return (
        f"https://{portal.storage_account_name}.blob.core.windows.net/"
        f"{portal.releases_container_name}/{EVALUATION}"
    )


Run = Callable[..., Any]


class ScreensMissing(Exception):
    def __init__(self) -> None:
        super().__init__(
            "画面がビルドされていません。portal/ で npm ci と npm run build を実行する"
        )


def build(paths: RepoPaths, output: Path, *, run: Run = subprocess.run) -> None:
    """配布物を作る。

    依存ライブラリは、uv.lock に固定した版を、Container App の Python 用に入れる。
    """
    source = paths.root / "src"
    if not (source / SCREEN).is_file():
        raise ScreensMissing
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        requirements = work / "requirements.txt"
        run(
            [
                *("uv", "export", "--quiet", "--locked", "--no-dev", "--extra", "portal"),
                *("--no-emit-project", "--format", "requirements-txt"),
                *("--output-file", str(requirements)),
            ],
            cwd=paths.root,
            check=True,
        )
        run(
            [
                *("uv", "pip", "install", "--quiet", "--target", str(work / "app")),
                *("--python-version", PYTHON_VERSION, "--python-platform", PYTHON_PLATFORM),
                # ビルド済みのもの（wheel）だけを入れる。手元でビルドしたものは、動かない。
                *("--only-binary", ":all:", "--require-hashes"),
                *("--requirement", str(requirements)),
            ],
            cwd=paths.root,
            check=True,
        )
        for package in PACKAGES:
            shutil.copytree(
                source / package,
                work / "app" / package,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        for name in CONTENT:
            shutil.copytree(paths.root / name, work / "repo" / name)
        with tarfile.open(output, "w:gz") as archive:
            archive.add(work / "app", "app")
            archive.add(work / "repo", "repo")


class Releases:
    """ポータルの配布物を置くコンテナー。"""

    def __init__(
        self,
        platform: Platform,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        portal = naming.portal(platform)
        self._http = httpx.Client(
            base_url=(
                f"https://{portal.storage_account_name}.blob.core.windows.net/"
                f"{portal.releases_container_name}"
            ),
            headers={
                "Authorization": f"Bearer {credential.get_token(STORAGE_SCOPE).token}",
                "x-ms-version": STORAGE_API_VERSION,
            },
            transport=transport,
            timeout=300,
        )

    def __enter__(self) -> Releases:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def upload(
        self, name: str, archive: Path, *, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        """配布物を置く。

        最初のデプロイでは、書き込むロールの割り当て（bootstrap スタック）が、効くまでに数分かかる
        ことがある。その間は 403 になるので、待ってやり直す。
        """
        self._put(f"{name}{SUFFIX}", archive.read_bytes(), "application/gzip", sleep)

    def upload_evaluation(
        self, result: Path, *, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        """エージェントの評価の結果を置く（前の結果は書き換える）。"""
        self._put(EVALUATION, result.read_bytes(), "application/json", sleep)

    def _put(
        self, blob: str, content: bytes, content_type: str, sleep: Callable[[float], None]
    ) -> None:
        for attempt in range(WAIT_FOR_ROLE):
            response = self._http.put(
                f"/{blob}",
                content=content,
                headers={"x-ms-blob-type": "BlockBlob", "Content-Type": content_type},
            )
            if response.status_code != 403 or attempt == WAIT_FOR_ROLE - 1:
                break
            sleep(10)
        response.raise_for_status()

    def prune(self, keep: int = KEEP) -> list[str]:
        """新しい順に `keep` 個を残して、古い配布物を消す。消したものの名前を返す。"""
        response = self._http.get("", params={"restype": "container", "comp": "list"})
        response.raise_for_status()
        blobs = [
            (parsedate_to_datetime(blob.findtext("Properties/Last-Modified", "")), name)
            for blob in ET.fromstring(response.text).iter("Blob")
            if (name := blob.findtext("Name", "")).endswith(SUFFIX)
        ]
        old = [name for _, name in sorted(blobs, reverse=True)[keep:]]
        for name in old:
            self._http.delete(f"/{name}").raise_for_status()
        return old
