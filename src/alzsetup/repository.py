"""リポジトリ。設定をコミットして、パイプラインを見守る。

紹介ページで作った GitHub App として操作する。App は、できあがるポータルが、そのまま使う
（alzportal.github）。秘密鍵は、キーコンテナーができるまでメモリーに置き、できたら取り込む。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from alzkit.config import GitHubRepository
from alzportal import github
from alzportal.github import GitHubApp, GitHubError
from alzportal.vault import Key

# 設定のコミットで動く、待つワークフロー（.github/workflows/ の name）。
WORKFLOWS = ("Landing zone", "Portal")
# `main` が保護されているときに、変更を置くブランチ。
BRANCH = "setup/initial"
# PR のマージを待つ回数（10 秒ごと。2 時間）。
MERGE_TRIES = 720


class MemoryKey:
    """GitHub App の秘密鍵を、メモリーにだけ持つ（alzportal.vault.Signer）。"""

    def __init__(self) -> None:
        self._key: RSAPrivateKey | None = None
        self.pem = ""
        self._tags: dict[str, str] = {}

    def read(self) -> Key | None:
        return Key("memory", self._tags) if self._key else None

    def import_pem(self, pem: str, tags: Mapping[str, str]) -> None:
        key = load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, RSAPrivateKey):
            raise ValueError("RSA の秘密鍵ではありません")
        self._key, self.pem, self._tags = key, pem, dict(tags)

    def sign(self, key: Key, message: bytes) -> bytes:
        assert self._key
        return self._key.sign(message, PKCS1v15(), hashes.SHA256())


@dataclass(frozen=True)
class Commit:
    """`main` の先頭のコミット。"""

    sha: str
    changed: bool
    """いま入れたものか。前と同じ内容なら、何も入れない。"""


@dataclass(frozen=True)
class Workflow:
    """パイプラインの実行。"""

    name: str
    id: int
    url: str
    done: bool
    ok: bool


class Hub:
    def __init__(
        self,
        repository: GitHubRepository,
        *,
        web_url: str = github.WEB_URL,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.repository = repository
        self.key = MemoryKey()
        self._web_url = web_url
        self._sleep = sleep
        self._client = GitHubApp(
            repository,
            self.key,
            root_id="",
            portal_url="",
            web_url=web_url,
            transport=transport,
            clock=clock,
        )

    @property
    def ready(self) -> bool:
        """App の鍵を、受け取っているか。"""
        return self.key.read() is not None

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._client.request(method, path, **kwargs)

    def head(self) -> str:
        """`main` の先頭のコミット。"""
        return str(self.request("GET", "/git/ref/heads/main")["object"]["sha"])

    def commit(
        self,
        files: Mapping[str, str],
        removed: Sequence[str],
        message: str,
        ask: Callable[[str], None],
    ) -> Commit:
        """ファイルを書き換えて `main` に入れ、`main` の先頭のコミットを返す。

        `main` が保護されていれば、変更を置いたブランチから PR を作る画面の URL を `ask` に渡し、
        サインインした人が PR を作って、マージするのを待つ。App は PR を作らない。App の PR が変えて
        よいのは、申請のファイルだけ（.github/workflows/ci.yaml）。
        """
        head = self.head()
        base = self.request("GET", f"/git/commits/{head}")["tree"]["sha"]
        entries: list[dict[str, Any]] = [
            {"path": path, "mode": "100644", "type": "blob", "content": text}
            for path, text in files.items()
        ]
        entries += [
            {"path": path, "mode": "100644", "type": "blob", "sha": None} for path in removed
        ]
        tree = self.request("POST", "/git/trees", json={"base_tree": base, "tree": entries})["sha"]
        if tree == base:
            return Commit(head, changed=False)
        commit = self.request(
            "POST", "/git/commits", json={"message": message, "tree": tree, "parents": [head]}
        )["sha"]
        try:
            self.request("PATCH", "/git/refs/heads/main", json={"sha": commit})
            return Commit(str(commit), changed=True)
        except GitHubError as error:
            # 保護されたブランチへの直接の書き込みは、断られる。
            if error.status not in (403, 409, 422):
                raise
        # 中身が同じなら、やり直しても、同じブランチになる。
        return self._merged(f"{BRANCH}-{tree[:7]}", str(commit), ask)

    def _merged(self, branch: str, commit: str, ask: Callable[[str], None]) -> Commit:
        owner, name = self.repository.owner, self.repository.repository
        try:
            self.request("POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": commit})
        except GitHubError as error:
            # 前に置いたもの。
            if error.status != 422:
                raise
        ask(f"{self._web_url}/{owner}/{name}/compare/main...{branch}?expand=1")
        for _ in range(MERGE_TRIES):
            for pull in self.request(
                "GET", "/pulls", params={"head": f"{owner}:{branch}", "state": "all"}
            ):
                if pull["merged_at"]:
                    return Commit(str(pull["merge_commit_sha"]), changed=True)
            self._sleep(10)
        raise GitHubError(0, "プル リクエストが、マージされない")

    # --- パイプライン -------------------------------------------------------

    def workflows(self, commit: str) -> list[Workflow]:
        """このコミットで動いた、待つワークフロー。"""
        runs = self.request("GET", "/actions/runs", params={"head_sha": commit})["workflow_runs"]
        newest: dict[str, dict[str, Any]] = {}
        for run in runs:
            if run["name"] in WORKFLOWS and run["event"] == "push":
                known = newest.get(run["name"])
                if known is None or run["id"] > known["id"]:
                    newest[run["name"]] = run
        return [
            Workflow(
                name=name,
                id=newest[name]["id"],
                url=newest[name]["html_url"],
                done=newest[name]["status"] == "completed",
                ok=newest[name]["conclusion"] == "success",
            )
            for name in WORKFLOWS
            if name in newest
        ]

    def reasons(self, run_id: int) -> list[str]:
        """失敗した実行の、失敗したジョブと、パイプラインが書いた理由。

        読めないときは、空（実行へのリンクは、いつも出している）。
        """
        try:
            jobs = self.request(
                "GET",
                f"/actions/runs/{run_id}/jobs",
                params={"filter": "latest", "per_page": "100"},
            )["jobs"]
            found: list[str] = []
            for job in jobs:
                if job.get("conclusion") != "failure":
                    continue
                reasons = github.failure_reasons(self._client, job["id"])
                found += [f"{job['name']}: {reason.message}" for reason in reasons] or [job["name"]]
        except GitHubError:
            return []
        return found

    def rerun(self, run_id: int) -> None:
        """失敗したジョブから、やり直す。"""
        self.request("POST", f"/actions/runs/{run_id}/rerun-failed-jobs")
