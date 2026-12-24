"""リポジトリへの書き込みと、パイプラインの見守り。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from alzportal.github import GitHubError
from alzsetup.repository import BRANCH, Commit, Hub, Workflow
from tests.setup_world import pem
from tests.unit.setup.conftest import NEW

HEAD, TREE = "a" * 40, "b" * 40


class FakeGitHub:
    def __init__(self) -> None:
        self.protected = False
        self.branches: set[str] = set()
        self.pending = 0
        """PR がマージされるまでの、読む回数。"""
        self.tree = "c" * 40
        self.runs: list[dict[str, Any]] = []
        self.jobs: list[dict[str, Any]] = []
        self.annotations: dict[int, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(f"/repos/{NEW.owner}/{NEW.repository}")
        body = json.loads(request.content) if request.content else None
        if path == "/installation":
            return httpx.Response(200, json={"id": 1})
        if path.endswith("/access_tokens"):
            return httpx.Response(201, json={"token": "t"})
        self.calls.append((request.method, path, body))
        match request.method, path:
            case "GET", "/git/ref/heads/main":
                return httpx.Response(200, json={"object": {"sha": HEAD}})
            case "GET", _ if path.startswith("/git/commits/"):
                return httpx.Response(200, json={"tree": {"sha": TREE}})
            case "POST", "/git/trees":
                return httpx.Response(201, json={"sha": self.tree})
            case "POST", "/git/commits":
                return httpx.Response(201, json={"sha": "d" * 40})
            case "PATCH", "/git/refs/heads/main":
                return httpx.Response(422 if self.protected else 200, json={"message": "no"})
            case "POST", "/git/refs":
                known = body["ref"] in self.branches
                self.branches.add(body["ref"])
                return httpx.Response(422 if known else 201, json={"message": "exists"})
            case "GET", "/pulls":
                assert request.url.params["head"].startswith(f"{NEW.owner}:{BRANCH}-")
                self.pending -= 1
                merged = "2026-12-24T00:00:00Z" if self.pending < 0 else None
                # 閉じただけの PR は、数えない。
                closed = {"merged_at": None, "merge_commit_sha": "f" * 40}
                pull = {"merged_at": merged, "merge_commit_sha": "e" * 40}
                return httpx.Response(200, json=[closed, pull])
            case "GET", "/actions/runs":
                return httpx.Response(200, json={"workflow_runs": self.runs})
            case "GET", "/actions/runs/7/jobs":
                return httpx.Response(200, json={"jobs": self.jobs})
            case "GET", _ if path.startswith("/check-runs/"):
                job = int(path.split("/")[2])
                return httpx.Response(200, json=self.annotations.get(job, []))
        return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def waited() -> list[float]:
    return []


@pytest.fixture
def asked() -> list[str]:
    return []


@pytest.fixture
def hub(github: FakeGitHub, waited: list[float]) -> Hub:
    hub = Hub(NEW, transport=httpx.MockTransport(github.handler), sleep=waited.append)
    assert not hub.ready
    hub.key.import_pem(pem(), {"app_id": "1", "slug": "app"})
    assert hub.ready
    return hub


@pytest.mark.req("FR-SET-04")
def test_settings_reach_main_in_one_commit(hub: Hub, github: FakeGitHub, asked: list[str]) -> None:
    commit = hub.commit({"config/a.yaml": "a\n"}, ["config/b.yaml"], "chore: x", asked.append)

    assert commit == Commit("d" * 40, changed=True)
    assert asked == []
    tree = next(body for method, path, body in github.calls if path == "/git/trees")
    assert tree["base_tree"] == TREE
    assert [(item["path"], item.get("content"), "sha" in item) for item in tree["tree"]] == [
        ("config/a.yaml", "a\n", False),
        ("config/b.yaml", None, True),
    ]
    assert not any(path == "/pulls" for _, path, _ in github.calls)


def test_nothing_is_committed_when_nothing_changed(
    hub: Hub, github: FakeGitHub, asked: list[str]
) -> None:
    github.tree = TREE
    commit = hub.commit({"config/a.yaml": "a\n"}, [], "chore: x", asked.append)
    assert commit == Commit(HEAD, changed=False)
    assert not any(path == "/git/commits" for _, path, _ in github.calls)


@pytest.mark.req("FR-SET-04")
def test_protected_main_is_changed_by_the_person(
    hub: Hub, github: FakeGitHub, waited: list[float], asked: list[str]
) -> None:
    """App は PR を作らない。App の PR が変えてよいのは、申請のファイルだけなので、検査で落ちる。"""
    github.protected, github.pending = True, 2

    commit = hub.commit({"config/a.yaml": "a\n"}, [], "chore: x\n\ny", asked.append)

    assert commit == Commit("e" * 40, changed=True)
    branch = f"{BRANCH}-{'c' * 7}"
    assert asked == [
        f"https://github.com/{NEW.owner}/{NEW.repository}/compare/main...{branch}?expand=1"
    ]
    assert len(waited) == 2
    assert not any(method == "POST" and path == "/pulls" for method, path, _ in github.calls)


@pytest.mark.req("FR-SET-04")
def test_waiting_for_the_merge_can_be_continued(
    hub: Hub, github: FakeGitHub, asked: list[str]
) -> None:
    github.protected, github.pending = True, 10**6
    with pytest.raises(GitHubError):
        hub.commit({"config/a.yaml": "a\n"}, [], "chore: x", asked.append)

    # やり直すと、前に置いたブランチの PR を待つ。
    github.pending = 0
    assert hub.commit({"config/a.yaml": "a\n"}, [], "chore: x", asked.append).sha == "e" * 40
    assert asked[0] == asked[1]


def test_newest_run_of_each_pipeline_is_watched(hub: Hub, github: FakeGitHub) -> None:
    def run(number: int, name: str, **changes: Any) -> dict[str, Any]:
        base = {"id": number, "name": name, "event": "push", "html_url": f"https://x/{number}"}
        return base | {"status": "completed", "conclusion": "success"} | changes

    github.runs = [
        run(1, "Portal", conclusion="failure"),
        run(3, "Portal", status="in_progress", conclusion=None),
        run(2, "Landing zone"),
        run(4, "Landing zone", event="schedule"),
        run(5, "CI"),
    ]
    assert hub.workflows("d" * 40) == [
        Workflow("Landing zone", 2, "https://x/2", done=True, ok=True),
        Workflow("Portal", 3, "https://x/3", done=False, ok=False),
    ]


def test_reasons_of_a_failed_run_are_read_from_its_failed_jobs(
    hub: Hub, github: FakeGitHub
) -> None:
    """失敗したジョブに、パイプラインが書いた理由。書いていないジョブは、名前だけ。"""
    github.jobs = [
        {"id": 1, "name": "Static checks", "conclusion": "success"},
        {"id": 2, "name": "portal / Apply", "conclusion": "failure"},
        {"id": 3, "name": "Report", "conclusion": "failure"},
    ]
    github.annotations = {
        2: [
            {"annotation_level": "failure", "title": "", "message": "Error: quota exceeded"},
            {"annotation_level": "failure", "message": "Process completed with exit code 1."},
            {"annotation_level": "warning", "message": "Node 20 is deprecated"},
        ]
    }

    assert hub.reasons(7) == ["portal / Apply: Error: quota exceeded", "Report"]


def test_unreadable_reasons_do_not_stop_the_work(hub: Hub) -> None:
    assert hub.reasons(8) == []
