"""GitHub の中の、Git の中身の代わり。ひな形の直しを取り込む画面（portal/site/setup/update.ts）
が使う API にだけ答える。オブジェクトの番号は、本物の Git と同じ決め方にする。"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any

import httpx

Tree = dict[str, tuple[str, str]]
"""ファイルの場所から、（モード、中身の番号）。"""

_NOT_FOUND = httpx.Response(404, json={"message": "Not Found"})


class Git:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, Tree] = {}
        self.commits: dict[str, dict[str, Any]] = {}
        self.branches: dict[tuple[str, str], str] = {}
        """（リポジトリ、ブランチ）から、コミット。"""
        self.private: set[str] = set()
        """サインインなしでは読めないリポジトリ。"""
        self.keyless: set[str] = set()
        """App の鍵では読めないリポジトリ（鍵なしでは読める）。"""
        self.mangle = False
        """文字として送られたファイルの、最後の改行を落とす（GitHub が中身を変えたとき）。"""
        self.corrupt = False
        """そのまま送られた中身も、変える（置き直しても、同じにならないとき）。"""
        self.writes: list[str] = []
        """書き込みの呼び出し。"""

    # --- テストが使う ---------------------------------------------------------

    def commit(self, repository: str, message: str, files: dict[str, bytes | None]) -> str:
        """`main` に、コミットを 1 つ足す。`files` は、前のコミットとの違い（None は、消す）。"""
        parent = self.branches.get((repository, "main"))
        tree = dict(self.trees[self.commits[parent]["tree"]]) if parent else {}
        for path, content in files.items():
            if content is None:
                del tree[path]
            else:
                tree[path] = ("100644", self._blob(content))
        made = self._commit(self._tree(tree), [parent] if parent else [], message)
        self.branches[repository, "main"] = made
        return made

    def files(self, repository: str, branch: str) -> dict[str, bytes]:
        tree = self.trees[self.commits[self.branches[repository, branch]]["tree"]]
        return {path: self.blobs[blob] for path, (_, blob) in tree.items()}

    # --- GitHub の API --------------------------------------------------------

    def answer(self, request: httpx.Request, *, writable: bool) -> httpx.Response | None:
        """答えられる呼び出しなら、答える。`writable` は、取り込み用の App が入っているか。"""
        found = re.match(r"/repos/([\w.-]+/[\w.-]+)(/.*)$", request.url.path)
        if not found:
            return None
        repository, rest = found.groups()
        if (repository, "main") not in self.branches:
            return None
        signed = "authorization" in request.headers
        if repository in (self.keyless if signed else self.private):
            return _NOT_FOUND
        if request.method == "GET":
            return self._read(repository, rest, request)
        self.writes.append(f"{request.method} {rest}")
        if not writable:
            message = "Resource not accessible by integration"
            return httpx.Response(403, json={"message": message})
        return self._write(repository, rest, request.method, json.loads(request.content))

    def _read(self, repository: str, rest: str, request: httpx.Request) -> httpx.Response | None:
        params = request.url.params
        head = self.branches[repository, "main"]
        if rest == "/commits/main":
            return httpx.Response(200, json=self._shown(head))
        if rest == "/commits":
            listed = [
                item for item in self._history(head) if item["date"] <= params.get("until", "9")
            ]
            size, page = int(params.get("per_page", 30)), int(params.get("page", 1))
            last = max(1, -(-len(listed) // size))
            link = f'<https://api.github.com{request.url.path}?page={last}>; rel="last"'
            shown = [self._shown(item["sha"]) for item in listed[(page - 1) * size : page * size]]
            return httpx.Response(200, json=shown, headers={"link": link} if last > 1 else {})
        if rest.startswith("/git/trees/"):
            # GitHub と同じく、コミットの番号でも、そのツリーを返す。
            sha = rest.removeprefix("/git/trees/")
            tree = self.trees.get(self.commits.get(sha, {}).get("tree", sha))
            if tree is None:
                return _NOT_FOUND
            entries = [
                {"path": path, "mode": mode, "type": "blob", "sha": blob}
                for path, (mode, blob) in sorted(tree.items())
            ]
            return httpx.Response(200, json={"tree": entries, "truncated": False})
        if rest.startswith("/git/blobs/"):
            content = self.blobs.get(rest.removeprefix("/git/blobs/"))
            if content is None:
                return _NOT_FOUND
            # GitHub と同じく、途中に改行を入れる。
            text = base64.encodebytes(content).decode()
            return httpx.Response(200, json={"content": text, "encoding": "base64"})
        if rest.startswith("/compare/"):
            base, _, to = rest.removeprefix("/compare/").partition("...")
            newer = []
            for item in self._history(to):
                if item["sha"] == base:
                    break
                newer.append({"commit": {"message": item["message"]}})
            return httpx.Response(200, json={"commits": newer[::-1]})
        return None

    def _write(
        self, repository: str, rest: str, method: str, body: dict[str, Any]
    ) -> httpx.Response:
        if rest == "/git/blobs":
            content = base64.b64decode(body["content"])
            if self.corrupt:
                content = content.removesuffix(b"\n")
            return httpx.Response(201, json={"sha": self._blob(content)})
        if rest == "/git/trees":
            tree = dict(self.trees[body["base_tree"]])
            for entry in body["tree"]:
                if "content" in entry:
                    content = entry["content"].encode()
                    if self.mangle:
                        content = content.removesuffix(b"\n")
                    tree[entry["path"]] = (entry["mode"], self._blob(content))
                elif entry["sha"] is None:
                    if entry["path"] not in tree:
                        return httpx.Response(422, json={"message": "path does not exist"})
                    del tree[entry["path"]]
                else:
                    tree[entry["path"]] = (entry["mode"], entry["sha"])
            return httpx.Response(201, json={"sha": self._tree(tree)})
        if rest == "/git/commits":
            made = self._commit(body["tree"], body["parents"], body["message"])
            return httpx.Response(201, json={"sha": made})
        if rest == "/git/refs":
            branch = body["ref"].removeprefix("refs/heads/")
            if (repository, branch) in self.branches:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.branches[repository, branch] = body["sha"]
            return httpx.Response(201, json={})
        if method == "PATCH" and rest.startswith("/git/refs/heads/"):
            self.branches[repository, rest.removeprefix("/git/refs/heads/")] = body["sha"]
            return httpx.Response(200, json={})
        return _NOT_FOUND

    # --- オブジェクト -----------------------------------------------------------

    def _blob(self, content: bytes) -> str:
        sha = hashlib.sha1(b"blob %d\0%b" % (len(content), content)).hexdigest()
        self.blobs[sha] = content
        return sha

    def _tree(self, tree: Tree) -> str:
        sha = hashlib.sha1(json.dumps(sorted(tree.items())).encode()).hexdigest()
        self.trees[sha] = tree
        return sha

    def _commit(self, tree: str, parents: list[str], message: str) -> str:
        date = f"2026-01-01T00:00:{len(self.commits):02d}Z"
        commit = {"tree": tree, "parents": parents, "message": message, "date": date}
        sha = hashlib.sha1(json.dumps(commit).encode()).hexdigest()
        self.commits[sha] = {**commit, "sha": sha}
        return sha

    def _history(self, sha: str) -> list[dict[str, Any]]:
        """新しい順。"""
        found = []
        while sha:
            found.append(self.commits[sha])
            sha = next(iter(self.commits[sha]["parents"]), "")
        return found

    def _shown(self, sha: str) -> dict[str, Any]:
        commit = self.commits[sha]
        return {
            "sha": sha,
            "commit": {
                "message": commit["message"],
                "tree": {"sha": commit["tree"]},
                "committer": {"date": commit["date"]},
            },
        }
