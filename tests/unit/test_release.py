"""ポータルの配布物（alzkit.release）と、起動の手順（stacks/portal/start.py）。"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from alzkit import config, naming, release
from alzkit.__main__ import main
from alzkit.paths import RepoPaths

from .conftest import FakeCredential

pytestmark = pytest.mark.req("FR-CICD-12")


def _project(root: Path, *, screens: bool = True) -> RepoPaths:
    files = {
        "src/alzkit/naming.py": "",
        "src/alzkit/__pycache__/naming.cpython-313.pyc": "",
        "src/alzportal/app.py": "",
        "config/platform.yaml": "",
        "schemas/platform.schema.json": "",
        "docs/guide/GUIDE-001-portal.md": "",
        "tests/unit/test_x.py": "",
    }
    if screens:
        files["src/alzportal/static/index.html"] = "<!doctype html>"
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return RepoPaths(root)


def _fake_uv(calls: list[list[str]]) -> Any:
    """uv の代わり。書き出し先と入れ先に、ファイルを 1 つずつ作る。"""

    def run(command: list[str], **_: Any) -> None:
        calls.append(command)
        if command[:2] == ["uv", "export"]:
            Path(command[command.index("--output-file") + 1]).write_text("httpx==1\n")
        else:
            target = Path(command[command.index("--target") + 1]) / "httpx"
            target.mkdir(parents=True)
            (target / "__init__.py").write_text("")

    return run


def test_release_holds_the_app_its_libraries_and_the_documents(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    output = tmp_path / "release.tar.gz"

    release.build(_project(tmp_path / "repo"), output, run=_fake_uv(calls))

    with tarfile.open(output) as archive:
        names = {member.name for member in archive.getmembers() if member.isfile()}
    assert names == {
        "app/alzkit/naming.py",
        "app/alzportal/app.py",
        "app/alzportal/static/index.html",
        "app/httpx/__init__.py",
        "repo/config/platform.yaml",
        "repo/schemas/platform.schema.json",
        "repo/docs/guide/GUIDE-001-portal.md",
    }


@pytest.mark.req("NFR-OPS-04")
def test_libraries_are_the_locked_versions_built_for_the_container(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    release.build(_project(tmp_path / "repo"), tmp_path / "release.tar.gz", run=_fake_uv(calls))

    export, install = calls
    # uv.lock に固定した版だけ。開発用のもの（テストの道具）は入れない。
    assert {"--locked", "--no-dev", "--no-emit-project"} <= set(export)
    assert export[export.index("--extra") + 1] == "portal"
    # ハッシュを確かめ、Container App の Python 用にビルド済みのものを入れる。
    assert "--require-hashes" in install
    assert install[install.index("--python-version") + 1] == release.PYTHON_VERSION
    assert install[install.index("--only-binary") + 1] == ":all:"


def test_container_image_runs_the_python_the_release_is_built_for(repo: RepoPaths) -> None:
    stack = (repo.root / "stacks" / "portal" / "main.tf").read_text(encoding="utf-8")

    (tag,) = re.findall(r'image\s*=\s*"mcr\.microsoft\.com/[\w/]+/python:([\d.]+)"', stack)
    assert tag == release.PYTHON_VERSION


def test_release_is_not_built_without_the_screens(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path / "repo", screens=False)

    with pytest.raises(release.ScreensMissing):
        release.build(project, tmp_path / "release.tar.gz", run=_fake_uv([]))
    assert not (tmp_path / "release.tar.gz").exists()


def _listing(names: list[str]) -> str:
    """コンテナーの一覧の応答。後ろにあるものほど新しい。"""
    blobs = "".join(
        f"<Blob><Name>{name}</Name><Properties>"
        f"<Last-Modified>Fri, 18 Dec 2026 10:{index:02d}:00 GMT</Last-Modified>"
        "</Properties></Blob>"
        for index, name in enumerate(names)
    )
    return f"<EnumerationResults><Blobs>{blobs}</Blobs></EnumerationResults>"


@pytest.mark.req("NFR-SEC-04", "NFR-CST-05")
def test_upload_uses_entra_id_and_keeps_only_recent_releases(
    repo: RepoPaths, tmp_path: Path
) -> None:
    platform = config.load(repo.config)
    portal = naming.portal(platform)
    archive = tmp_path / "release.tar.gz"
    archive.write_bytes(b"release")
    stored = [f"{index:040x}.tar.gz" for index in range(12)]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, text=_listing([*stored, "notes.txt"]))
        return httpx.Response(201 if request.method == "PUT" else 202)

    with release.Releases(
        platform, FakeCredential(), transport=httpx.MockTransport(handler)
    ) as releases:
        releases.upload("f" * 40, archive)
        removed = releases.prune()

    put = requests[0]
    assert put.url == (
        f"https://{portal.storage_account_name}.blob.core.windows.net/"
        f"{portal.releases_container_name}/{'f' * 40}.tar.gz"
    )
    assert put.content == b"release"
    assert put.headers["authorization"] == "Bearer token"
    assert put.headers["x-ms-blob-type"] == "BlockBlob"
    # 新しい 10 個を残す。配布物でないものには触らない。
    assert removed == [stored[1], stored[0]]
    assert [request.url.path.rsplit("/", 1)[-1] for request in requests[2:]] == removed
    assert all(request.method == "DELETE" for request in requests[2:])


@pytest.mark.req("NFR-TST-08")
def test_evaluation_result_is_kept_next_to_the_releases(repo: RepoPaths, tmp_path: Path) -> None:
    """評価の結果は、配布物のコンテナーに 1 つだけ置くこと（前のものは書き換える）。

    古い配布物と一緒に消さない。
    """
    platform = config.load(repo.config)
    result = tmp_path / "evaluation.json"
    result.write_text('{"passed": true}', encoding="utf-8")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, text=_listing([release.EVALUATION]))
        return httpx.Response(201)

    with release.Releases(
        platform, FakeCredential(), transport=httpx.MockTransport(handler)
    ) as releases:
        releases.upload_evaluation(result)
        removed = releases.prune(keep=0)

    assert str(requests[0].url) == release.evaluation_url(platform)
    assert requests[0].headers["content-type"] == "application/json"
    assert requests[0].content == b'{"passed": true}'
    assert removed == []


def test_upload_waits_for_the_role_assignment_to_take_effect(
    repo: RepoPaths, tmp_path: Path
) -> None:
    """最初のデプロイでは、書き込むロールが効くまで 403 になる。待ってやり直すこと。"""
    archive = tmp_path / "release.tar.gz"
    archive.write_bytes(b"release")
    answers = [403, 403, 201]
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(answers.pop(0))

    transport = httpx.MockTransport(handler)
    with release.Releases(config.load(repo.config), FakeCredential(), transport=transport) as r:
        r.upload("f" * 40, archive, sleep=waits.append)

    assert answers == []
    assert waits == [10, 10]


def test_upload_gives_up_when_the_role_never_arrives(repo: RepoPaths, tmp_path: Path) -> None:
    archive = tmp_path / "release.tar.gz"
    archive.write_bytes(b"release")
    transport = httpx.MockTransport(lambda request: httpx.Response(403))

    with (
        release.Releases(config.load(repo.config), FakeCredential(), transport=transport) as r,
        pytest.raises(httpx.HTTPStatusError),
    ):
        r.upload("f" * 40, archive, sleep=lambda seconds: None)


def test_portal_url_comes_from_the_seed_file(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture
) -> None:
    seed = scratch_repo.config / "seed.yaml"
    seed.write_text('plan_client_id: "p"\nportal_hostname: "portal.example.net"\n', "utf-8")

    assert main(["--root", str(scratch_repo.root), "ci", "portal-url"]) == 0
    assert capsys.readouterr().out.strip() == "https://portal.example.net"


def test_portal_url_fails_clearly_before_seeding(
    scratch_repo: RepoPaths, capsys: pytest.CaptureFixture
) -> None:
    (scratch_repo.config / "seed.yaml").write_text('plan_client_id: "p"\n', "utf-8")

    assert main(["--root", str(scratch_repo.root), "ci", "portal-url"]) == 1
    assert "alzkit seed apply" in capsys.readouterr().err


# --- 起動の手順 ---------------------------------------------------------------


class _Azure(BaseHTTPRequestHandler):
    """Container App の中から見える、マネージド ID の受付口と、ストレージ。"""

    release: ClassVar[bytes] = b""
    refusals: ClassVar[int] = 0
    seen: ClassVar[list[tuple[str, Any]]] = []

    def do_GET(self) -> None:
        url = urlparse(self.path)
        type(self).seen.append((self.path, self.headers))
        if url.path == "/identity":
            body = json.dumps({"access_token": "storage-token"}).encode()
        elif type(self).refusals:
            # 配布物を読むロールが、まだ効いていない。
            type(self).refusals -= 1
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        else:
            body = type(self).release
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        return


def _release(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def _start(repo: RepoPaths, root: Path, files: dict[str, str], *, refusals: int = 0) -> Any:
    """起動の手順を、マネージド ID の受付口とストレージの代わりを相手に実行する。"""
    _Azure.release = _release(files)
    _Azure.refusals = refusals
    _Azure.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Azure)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    script = (repo.root / "stacks/portal/start.py").read_text("utf-8")
    # テストでは待たない。
    assert "time.sleep(10)" in script
    try:
        return subprocess.run(
            [sys.executable, "-c", script.replace("time.sleep(10)", "time.sleep(0)")],
            env={
                "PATH": os.environ["PATH"],
                "ALZPORTAL_ROOT": str(root),
                "ALZPORTAL_IDENTITY": IDENTITY,
                "ALZPORTAL_RELEASE_URL": f"{address}/releases/abc.tar.gz",
                "IDENTITY_ENDPOINT": f"{address}/identity",
                "IDENTITY_HEADER": "header-secret",
            },
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    finally:
        server.shutdown()


IDENTITY = "/subscriptions/s/resourceGroups/g/providers/x/userAssignedIdentities/id-portal"
# アプリの代わりに、受け取った置き場所を表示するだけのもの。
APP = {
    "app/alzportal/__init__.py": "",
    "app/alzportal/__main__.py": (
        "import os, sys; print(os.environ['ALZPORTAL_REPO'], sys.path[1], sep='|')"
    ),
    "repo/config/platform.yaml": "",
}


@pytest.mark.req("NFR-SEC-01")
def test_container_reads_the_release_with_its_identity_and_starts_the_app(
    repo: RepoPaths, tmp_path: Path
) -> None:
    root = tmp_path / "portal"

    result = _start(repo, root, APP)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"{root / 'repo'}|{root / 'app'}"
    assert (root / "repo" / "config" / "platform.yaml").is_file()
    assert not (root / "release.tar.gz").exists()
    (token_path, token_headers), (release_path, release_headers) = _Azure.seen
    # ポータルの ID を、リソース ID で指定してトークンを受け取る。
    query = parse_qs(urlparse(token_path).query)
    assert query["mi_res_id"] == [IDENTITY]
    assert query["resource"] == ["https://storage.azure.com/"]
    assert token_headers["X-IDENTITY-HEADER"] == "header-secret"
    # そのトークンで、配布物を読む。
    assert release_path == "/releases/abc.tar.gz"
    assert release_headers["Authorization"] == "Bearer storage-token"


def test_container_waits_for_the_role_assignment_to_take_effect(
    repo: RepoPaths, tmp_path: Path
) -> None:
    """最初のデプロイでは、配布物を読むロールが効くまで 403 になる。待ってやり直すこと。"""
    root = tmp_path / "portal"

    result = _start(repo, root, APP, refusals=2)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"{root / 'repo'}|{root / 'app'}"
    assert [path for path, _ in _Azure.seen] == [
        "/identity?" + urlparse(_Azure.seen[0][0]).query
    ] + ["/releases/abc.tar.gz"] * 3
