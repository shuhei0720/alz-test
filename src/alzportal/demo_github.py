"""見本の GitHub と、その App の鍵を置く Key Vault。申請の PR とパイプラインの実行も。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, Concatenate

import httpx
import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa, utils

from alzkit import config
from alzkit.config import Platform, Stack
from alzportal.demo_addresses import reservations
from alzportal.demo_config import LANDING_ZONES, PROFILE
from alzportal.demo_http import json_response
from alzportal.demo_teams import TEAMS
from alzportal.forms import PLATFORM_FILE
from alzportal.pipeline import DRIFT_STEP

# 見本の GitHub の画面の代わり。ポータル自身が答える。
GITHUB_WEB = "/api/demo/github"

# 見本のパイプラインの、ジョブ 1 つの長さ（秒）。画面を通したテストは、短くして起動する。
PACE = float(os.environ.get("ALZPORTAL_DEMO_PACE", "1.5"))


class DemoVault:
    """キーコンテナーの代わりに答える。取り込んだ鍵で、本物と同じ署名を返す。"""

    URL = "https://demo.vault.azure.net"

    def __init__(self) -> None:
        self._key: dict[str, Any] | None = None
        self.version = 0
        """いまの鍵の版。取り込むたびに、1 つ進む。"""

    @property
    def key(self) -> dict[str, Any] | None:
        """取り込まれた鍵（JSON Web Key）と札。なければ None。"""
        return self._key

    @key.setter
    def key(self, value: dict[str, Any] | None) -> None:
        self._key = value
        self.version += 1

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/keys/github-app" and request.method == "PUT":
            self.key = json.loads(request.content)
            return json_response(self._bundle())
        if self.key is None:
            return json_response({"error": {"code": "KeyNotFound"}}, 404)
        if path == "/keys/github-app" and request.method == "GET":
            return json_response(self._bundle())
        # 署名は、本物と同じく、版を指定したものだけを受け付ける。
        if path == f"/keys/github-app/{self.version}/sign" and request.method == "POST":
            digest = _unbase64(json.loads(request.content)["value"])
            signature = _private_key(self.key["key"]).sign(
                digest, padding.PKCS1v15(), utils.Prehashed(hashes.SHA256())
            )
            return json_response(
                {"value": base64.urlsafe_b64encode(signature).rstrip(b"=").decode()}
            )
        return json_response({"error": {"code": "NotInDemo"}}, 404)

    def _bundle(self) -> dict[str, Any]:
        """鍵の公開の部分と札。秘密の部分は、本物と同じく、返さない。"""
        assert self.key is not None
        public = {name: self.key["key"][name] for name in ("kty", "n", "e")}
        kid = f"{self.URL}/keys/github-app/{self.version}"
        return {"key": {**public, "kid": kid}, "tags": self.key["tags"]}


def _one_at_a_time[**P, R](
    method: Callable[Concatenate[DemoGitHub, P], R],
) -> Callable[Concatenate[DemoGitHub, P], R]:
    """見本の GitHub を、1 つずつ呼ぶ。

    画面は、いくつもの問い合わせを同時に送り、サーバーは、それを別々のスレッドで受ける。
    状態の切り替え（reset_runs）と重なると、読んでいる途中の一覧が入れ替わる。
    """

    def call(self: DemoGitHub, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._lock:
            return method(self, *args, **kwargs)

    return call


class DemoGitHub:
    """GitHub の代わりに答える。App を作る、インストールする、その結果を問い合わせる。"""

    APP_ID = 4242
    SLUG = "alz-portal-demo"
    CODE = "demo-code"
    TOKEN = "demo-installation-token"
    FIRST_DEPLOY = "0a1b2c3d"
    """はじめからある履歴の、最初のデプロイに付いている番号。見本の記録（DemoTable）と対になる。"""

    def __init__(
        self,
        platform: Platform,
        stacks: Iterable[Stack] = (),
        settings: Mapping[str, Any] | None = None,
    ) -> None:
        # 同じスレッドから、重ねて入れる（答えの途中で、ほかの入口を呼ぶ）。
        self._lock = threading.RLock()
        self._repository = platform.github
        # `main` にある、基盤の設定（config/settings.yaml）。通知先は、見本の宛先にする。
        # プロファイルは、見本のもの（PROFILE）。変えた切り替え項目もない。
        self._settings = {
            **{key: value for key, value in (settings or {}).items() if key != "toggles"},
            "profile": PROFILE,
            "reservations": reservations(platform),
            "contacts": {
                "security": ["security@contoso.example"],
                "platform_alerts": ["platform@contoso.example"],
            },
        }
        self._stacks = [stack.name for stack in stacks if stack.layer != "portal"]
        self._removable = [stack.name for stack in stacks if stack.removable]
        self._on_request = {stack.name for stack in stacks if stack.removable_on_request}
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        """App の秘密鍵。GitHub が作り、App を作った人に 1 回だけ渡す。"""
        self.exists = False
        """GitHub に App があるか。"""
        self.installed = False
        """App を、このリポジトリにインストールしたか。"""
        self.protected = False
        """`main` に、PR と検査の合格を必須にするルールがあるか。"""
        self.on_finish: Callable[[str], None] = lambda action: None
        """基盤のデプロイか削除が終わったときに呼ぶ。見本の Azure の状態を、結果に合わせる。"""
        self.clock: Callable[[], float] = time.time
        """見本のパイプラインが見る時計。テストが、時間を進めるのに差し替える。"""
        self.runs: list[dict[str, Any]] = []
        """基盤のパイプラインの実行。新しい順。"""
        self._newest_run = 1003
        """いちばん新しい実行の番号。元に戻しても使い回さない（本物と同じ。覚えた結果と混ざらない）。"""
        self.vending = False
        """払い出しのパイプラインが、いま動いているか。"""
        self.on_applied: Callable[[str, dict[str, Any]], None] = lambda path, definition: None
        """パイプラインが、申請を適用し終えたときに呼ぶ。変えたファイルの場所と、その中身。"""
        self.files: dict[str, str] = {}
        """`main` にあるファイル。場所から中身。払い出しの定義と、基盤の設定だけを持つ。"""
        self.branches: dict[str, dict[str, str]] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        """PR。番号から。"""
        self.checks_fail = False
        """PR の検査を、失敗させる。"""
        self.apply_fails = False
        """払い出しの適用を、失敗させる。"""
        self.deploy_fails = False
        """これから起動する基盤のデプロイを、途中（接続の適用）で失敗させる。"""
        self.reset_runs()

    @_one_at_a_time
    def reset_runs(self) -> None:
        """基盤のパイプラインの履歴と、リポジトリの中身を、はじめの状態に戻す。"""
        self.vending = self.checks_fail = self.apply_fails = self.deploy_fails = False
        self.files = {
            f"{LANDING_ZONE_FILES}{name}.yaml": yaml.safe_dump(definition, allow_unicode=True)
            for name, definition in LANDING_ZONES.items()
        }
        self.files.update(
            {
                f"{TEAM_FILES}{name}.yaml": yaml.safe_dump(
                    definition, allow_unicode=True, sort_keys=False
                )
                for name, definition in TEAMS.items()
            }
        )
        self.files[PLATFORM_FILE] = yaml.safe_dump(
            self._settings, allow_unicode=True, sort_keys=False
        )
        self.branches, self.pulls = {}, {}
        day = 24 * 3600
        now = self.clock()
        self.runs = [
            {"id": 1003, "event": "schedule", "title": "Landing zone", "at": now - day / 2},
            {"id": 1002, "event": "push", "title": "feat: 予算を見直す", "at": now - 2 * day},
            {
                "id": 1001,
                "event": "workflow_dispatch",
                "title": f"deploy {self.FIRST_DEPLOY}",
                "at": now - 3 * day,
            },
        ]
        for run in self.runs:
            run["reported"] = True

    @_one_at_a_time
    def changed(self) -> dict[str, bool]:
        """動いているデプロイか削除が、ここまでに作った（True）、消した（False）スタック。"""
        now = self.clock()
        for run in self.runs:
            action = run["title"].split(" ")[0]
            if run["event"] != "workflow_dispatch" or action not in ("deploy", "destroy"):
                continue
            if run["reported"]:
                # 終わっていて、結果は、基盤の状態に映っている。
                break
            applied = (
                re.fullmatch(r"(?:destroy )?([a-z-]+)(?: \(.*\))? / Apply", name)
                for name, _, end in self._timeline(run)
                if end <= now
            )
            return {found[1]: action == "deploy" for found in applied if found}
        return {}

    @_one_at_a_time
    def definitions(self) -> dict[str, dict[str, Any]]:
        """`main` にある、払い出しの定義。名前から。"""
        return {
            path.rsplit("/", 1)[1].removesuffix(".yaml"): config.parse_yaml(text)
            for path, text in self.files.items()
            if path.startswith(LANDING_ZONE_FILES)
        }

    @_one_at_a_time
    def teams(self) -> dict[str, dict[str, Any]]:
        """`main` にある、チームの定義。名前から。"""
        return {
            path.rsplit("/", 1)[1].removesuffix(".yaml"): config.parse_yaml(text)
            for path, text in self.files.items()
            if path.startswith(TEAM_FILES)
        }

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    @_one_at_a_time
    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/app-manifests/{self.CODE}/conversions" and request.method == "POST":
            self.exists = True
            return json_response(
                {
                    "id": self.APP_ID,
                    "slug": self.SLUG,
                    "owner": {"login": self._repository.owner, "id": self._repository.owner_id},
                    "pem": self.key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.TraditionalOpenSSL,
                        serialization.NoEncryption(),
                    ).decode(),
                },
                201,
            )
        repository = f"/repos/{self._repository.owner}/{self._repository.repository}"
        if path == f"{repository}/installation":
            if not self.exists or not self._signed_by_the_app(request):
                return json_response({"message": "Bad credentials"}, 401)
            if not self.installed:
                return json_response({"message": "Not Found"}, 404)
            return json_response({"id": 1, "app_id": self.APP_ID, "app_slug": self.SLUG})
        if path == "/app/installations/1/access_tokens" and request.method == "POST":
            if not (self.installed and self._signed_by_the_app(request)):
                return json_response({"message": "Bad credentials"}, 401)
            return json_response({"token": self.TOKEN, "expires_at": "2099-01-01T00:00:00Z"}, 201)
        if path.startswith(f"{repository}/"):
            if request.headers.get("Authorization") != f"Bearer {self.TOKEN}":
                return json_response({"message": "Bad credentials"}, 401)
            if path.startswith(f"{repository}/actions/"):
                return self._actions(request, path.removeprefix(f"{repository}/actions"))
            return self._repo(request, path.removeprefix(repository))
        return json_response({"message": "Not Found"}, 404)

    # --- リポジトリ（申請の PR） ---------------------------------------------

    def _repo(self, request: httpx.Request, path: str) -> httpx.Response:
        method = request.method
        body = json.loads(request.content) if request.content else {}
        if path.startswith("/contents/"):
            return self._contents(method, path.removeprefix("/contents/"), body)
        if path == "/git/ref/heads/main":
            return json_response({"object": {"sha": "main"}})
        if path == "/rules/branches/main":
            checks = {"required_status_checks": [{"context": "Static checks"}]}
            rules = [
                {"type": "pull_request", "parameters": {}},
                {"type": "required_status_checks", "parameters": checks},
            ]
            return json_response(rules if self.protected else [])
        if path == "/git/refs" and method == "POST":
            self.branches[body["ref"].removeprefix("refs/heads/")] = dict(self.files)
            return json_response({"ref": body["ref"]}, 201)
        if path.startswith("/git/refs/heads/") and method == "DELETE":
            self.branches.pop(path.removeprefix("/git/refs/heads/"), None)
            return httpx.Response(204)
        if path == "/pulls" and method == "POST":
            number = 101 + len(self.pulls)
            self.pulls[number] = {
                "number": number,
                "title": body["title"],
                "body": body["body"],
                # main と違うファイルだけが、この PR の変更。
                "changed": {
                    path: text
                    for path, text in self.branches[body["head"]].items()
                    if self.files.get(path) != text
                },
                "state": "open",
                "merged": False,
                "at": self.clock(),
                "applied": False,
            }
            return json_response(self._pull(number), 201)
        found = re.fullmatch(r"/pulls/(\d+)(/merge)?", path)
        if found and int(found.group(1)) in self.pulls:
            number = int(found.group(1))
            pull = self.pulls[number]
            if found.group(2) and method == "PUT":
                if pull["state"] != "open" or body["sha"] != f"head{number}":
                    return json_response({"message": "Head branch was modified"}, 409)
                self.files.update(pull["changed"])
                # マージするのは、ポータルの GitHub App。
                pull.update(state="closed", merged=True, at=self.clock(), by="alz-portal[bot]")
            elif method == "PATCH":
                pull["state"] = body["state"]
            return json_response(self._pull(number))
        checks = re.fullmatch(r"/commits/head(\d+)/check-runs", path)
        if checks and int(checks.group(1)) in self.pulls:
            return json_response({"check_runs": self._checks(self.pulls[int(checks.group(1))])})
        annotations = re.fullmatch(r"/check-runs/(\d+)/annotations", path)
        if annotations:
            return json_response(self._annotations(int(annotations.group(1))))
        return json_response({"message": "Not Found"}, 404)

    def _contents(self, method: str, path: str, body: dict[str, Any]) -> httpx.Response:
        if method == "PUT":
            self.branches[body["branch"]][path] = base64.b64decode(body["content"]).decode()
            return json_response({"content": {"path": path}}, 201)
        if path not in self.files:
            return json_response({"message": "Not Found"}, 404)
        text = self.files[path].encode()
        return json_response(
            {"content": base64.b64encode(text).decode(), "sha": hashlib.sha1(text).hexdigest()}
        )

    def _pull(self, number: int) -> dict[str, Any]:
        pull = self.pulls[number]
        return {
            "number": number,
            "title": pull["title"],
            "state": pull["state"],
            "merged": pull["merged"],
            "merge_commit_sha": f"merge{number}" if pull["merged"] else None,
            "merged_at": (
                datetime.fromtimestamp(pull["at"], UTC).isoformat(timespec="seconds")
                if pull["merged"]
                else None
            ),
            "merged_by": {"login": pull["by"]} if pull["merged"] else None,
            "head": {"sha": f"head{number}"},
            "html_url": f"https://github.com/{self._repository.owner}"
            f"/{self._repository.repository}/pull/{number}",
        }

    def _checks(self, pull: dict[str, Any]) -> list[dict[str, Any]]:
        """PR の検査。静的検査が先に終わり、続けて plan が終わる。"""
        elapsed = self.clock() - pull["at"]
        checks = []
        for index, (name, after) in enumerate((("Static checks", 2), ("Plan", 4))):
            done = elapsed >= after * PACE
            failed = done and self.checks_fail
            check_id = pull["number"] * 10 + index
            checks.append(
                {
                    "id": check_id,
                    "name": name,
                    "status": "completed" if done else "in_progress",
                    "conclusion": ("failure" if failed else "success") if done else None,
                    "html_url": self._page(),
                    "output": {
                        "annotations_count": len(self._annotations(check_id)) if failed else 0
                    },
                }
            )
        # PR では動かないジョブ。本物の GitHub は、飛ばされた検査として、すぐに返す。
        # 行列のジョブの名前は、展開の前の形のまま。
        for index, name in enumerate(("Apply", "purchases (${{ matrix.name }})"), len(checks)):
            checks.append(
                {
                    "id": pull["number"] * 10 + index,
                    "name": name,
                    "status": "completed",
                    "conclusion": "skipped",
                    "html_url": self._page(),
                    "output": {"annotations_count": 0},
                }
            )
        return checks

    def _annotations(self, check_id: int) -> list[dict[str, Any]]:
        """失敗した検査の注釈。GitHub が、失敗したステップに必ず付けるものと、パイプラインが
        書いた落ちた理由（alzkit.annotations）。静的検査には、理由を書いていない（ログを見る）。"""
        exit_code = {"annotation_level": "failure", "title": "", "message": _EXIT_CODE}
        if any(run["id"] == check_id // _JOBS_PER_RUN for run in self.runs):
            # 基盤のパイプラインのジョブ。失敗するのは、接続の適用だけ（FAILING_JOB）。
            reason = {
                "title": "connectivity の適用: Failed to create/update resource",
                "message": (
                    "creating/updating Resource: (ResourceId "
                    '"/subscriptions/bbbbbbbb-0000-4000-8000-000000000002/resourceGroups'
                    "/rg-alz-network-jpe"
                    '/providers/Microsoft.Network/virtualNetworks/vnet-alz-hub-jpe"): PUT ...\n'
                    "RESPONSE 409: 409 Conflict\nERROR CODE: AnotherOperationInProgress"
                ),
            }
            return [exit_code, {"annotation_level": "failure", **reason}]
        applied = self.pulls.get(check_id // _JOBS_PER_RUN - _VENDING_RUNS)
        if applied is not None:
            # 払い出しのパイプラインのジョブ。失敗するのは、適用だけ（`apply_fails`）。
            names = [job["name"] for job in self._vending_jobs(applied) if job["id"] == check_id]
            if not names:
                return [exit_code]
            name = names[0].split(" / ")[0]
            stack = "entra" if name == "entra" else f"landing-zones {name}"
            reason = {
                "title": f"{stack} の適用: Failed to create/update resource",
                "message": (
                    "creating/updating Resource: PUT https://management.azure.com/...\n"
                    "RESPONSE 429: 429 Too Many Requests\nERROR CODE: TooManyRequests"
                ),
            }
            return [exit_code, {"annotation_level": "failure", **reason}]
        pull = self.pulls.get(check_id // 10)
        if pull is None or check_id % 10 == 0:
            return [exit_code]
        path, text = next(iter(pull["changed"].items()))
        if path.startswith(LANDING_ZONE_FILES):
            name = path.removeprefix(LANDING_ZONE_FILES).removesuffix(".yaml")
            subscription = (yaml.safe_load(text) or {}).get("subscription_id", "")
            stack, url = (
                f"landing-zones {name}",
                f"/subscriptions/{subscription}/providers/Microsoft.Consumption/budgets/"
                f"budget-{name}",
            )
        else:
            stack, url = "connectivity", "/providers/Microsoft.Management/managementGroups/alz"
        reason = {
            "annotation_level": "failure",
            "title": f"{stack} の plan: Failed to retrieve resource",
            "message": (
                f"retrieving resource: GET https://management.azure.com{url}\n"
                "RESPONSE 503: 503 Service Unavailable\nERROR CODE: ServiceUnavailable"
            ),
        }
        return [reason, exit_code]

    def _applying_runs(self, sha: str, *, platform: bool = False) -> list[dict[str, Any]]:
        """マージしたコミットに対する、適用の実行。

        払い出しの定義を変えた PR は、払い出しのパイプラインが適用する。
        基盤の設定を変えた PR は、基盤のパイプライン（`platform`）が適用する。
        """
        found = re.fullmatch(r"merge(\d+)", sha)
        pull = self.pulls.get(int(found.group(1))) if found else None
        if not pull or not pull["merged"] or (PLATFORM_FILE in pull["changed"]) != platform:
            return []
        done = self.clock() - pull["at"] >= 4 * PACE
        fails = self._apply_fails(pull)
        if done and not fails and not pull["applied"]:
            pull["applied"] = True
            for path, text in pull["changed"].items():
                self.on_applied(path, config.parse_yaml(text))
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pull["at"]))
        return [
            {
                "id": _VENDING_RUNS + pull["number"],
                "event": "push",
                "display_title": pull["title"],
                "status": "completed" if done else "in_progress",
                "conclusion": ("failure" if fails else "success") if done else None,
                "run_started_at": started,
                "created_at": started,
                "html_url": self._page(),
            }
        ]

    def _apply_fails(self, pull: Mapping[str, Any]) -> bool:
        """この PR の適用が、失敗するか。やり直すと、成功する（一時的な失敗の見本）。"""
        return self.apply_fails and not pull.get("retried")

    def _vending_jobs(self, pull: dict[str, Any]) -> list[dict[str, Any]]:
        """払い出しの実行のジョブ。払い出しごとに、plan、apply、実環境テストの順に動く。"""
        elapsed = (self.clock() - pull["at"]) / PACE
        jobs: list[dict[str, Any]] = []
        for path in pull["changed"]:
            # チームの定義は、entra スタックが適用する。
            name = (
                "entra"
                if path.startswith(TEAM_FILES)
                else path.rsplit("/", 1)[1].removesuffix(".yaml")
            )
            for phase, start, end in (("Plan", 0, 1), ("Apply", 1, 4), ("Live spec", 4, 4)):
                if elapsed < start:
                    break
                done = elapsed >= end
                failed = self._apply_fails(pull) and phase == "Apply"
                jobs.append(
                    {
                        "id": (_VENDING_RUNS + pull["number"]) * _JOBS_PER_RUN + len(jobs),
                        "name": f"{name} / {phase}",
                        "status": "completed" if done else "in_progress",
                        "conclusion": ("failure" if failed else "success") if done else None,
                        "html_url": self._page(),
                    }
                )
                if done and failed:
                    break
        return jobs

    # --- 基盤のパイプライン -------------------------------------------------

    def _actions(self, request: httpx.Request, path: str) -> httpx.Response:
        if path == "/workflows/landing-zone.yaml/dispatches" and request.method == "POST":
            inputs = json.loads(request.content)["inputs"]
            self._newest_run += 1
            run = {
                "id": self._newest_run,
                "event": "workflow_dispatch",
                "title": " ".join(
                    [
                        inputs["action"],
                        *(["everything"] if inputs.get("everything") == "true" else []),
                        *([inputs["request"]] if inputs.get("request") else []),
                    ]
                ),
                "at": self.clock(),
                "reported": False,
                "fails": self.deploy_fails and inputs["action"] == "deploy",
            }
            self.runs.insert(0, run)
            return json_response({"workflow_run_id": run["id"], "html_url": self._page()})
        sha = request.url.params.get("head_sha")
        if path == "/workflows/landing-zone.yaml/runs":
            if sha:
                # 基盤の設定の申請が、マージされたコミット。
                return json_response({"workflow_runs": self._applying_runs(sha, platform=True)})
            return json_response({"workflow_runs": [self._run(run) for run in self.runs[:10]]})
        if path == "/workflows/vending.yaml/runs":
            if sha:
                return json_response({"workflow_runs": self._applying_runs(sha)})
            runs = [
                run
                for number in sorted(self.pulls, reverse=True)
                for run in self._applying_runs(f"merge{number}")
            ]
            if self.vending:
                # 申請によらない実行（だれかが、リポジトリで直接マージした）。
                now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
                other = {"id": _VENDING_RUNS, "event": "push", "status": "in_progress"}
                runs.insert(0, {**other, "created_at": now, "html_url": self._page()})
            return json_response({"workflow_runs": runs})
        rerun = re.fullmatch(r"/runs/(\d+)/rerun-failed-jobs", path)
        if rerun and request.method == "POST":
            # 払い出しの適用の、やり直し。失敗して終わった実行だけ、受け付ける。
            pull = self.pulls.get(int(rerun.group(1)) - _VENDING_RUNS)
            run = self._applying_runs(f"merge{pull['number']}") if pull else []
            if not run or run[0]["conclusion"] != "failure":
                return json_response({"message": "This workflow run cannot be retried"}, 403)
            assert pull is not None
            pull.update(retried=True, at=self.clock())
            return json_response({}, 201)
        jobs = re.fullmatch(r"/runs/(\d+)/jobs", path)
        if jobs:
            run_id = int(jobs.group(1))
            found = [run for run in self.runs if run["id"] == run_id]
            if found:
                return json_response({"jobs": self._jobs(found[0])})
            if run_id == _VENDING_RUNS:
                return json_response({"jobs": []})
            if run_id - _VENDING_RUNS in self.pulls:
                return json_response(
                    {"jobs": self._vending_jobs(self.pulls[run_id - _VENDING_RUNS])}
                )
        return json_response({"message": "Not Found"}, 404)

    def _page(self) -> str:
        """見本には、実行のページがない。本物のリポジトリの、Actions のページを指す。"""
        return f"https://github.com/{self._repository.owner}/{self._repository.repository}/actions"

    def _timeline(self, run: dict[str, Any]) -> list[tuple[str, float, float]]:
        """この実行のジョブ。(名前, 始まる時刻, 終わる時刻)。

        スタックは、上から順に 1 つずつ動く。払い出しのスタックでは、払い出しごとのジョブが、
        同時に動く。
        """
        action = run["title"].split(" ")[0]
        phases = ["Plan", "Apply", "Live spec"]
        if run["event"] == "workflow_dispatch" and action == "destroy":
            everything = " everything" in run["title"]
            stacks = [
                f"destroy {stack}"
                for stack in reversed(self._stacks)
                if stack in self._removable or (everything and stack in self._on_request)
            ]
        else:
            stacks = list(self._stacks)
            if run["event"] == "schedule":
                # 毎日の確認は、plan だけ。
                phases = ["Plan"]
        together = [["Settings"]]
        for stack in stacks:
            jobs = [stack]
            if stack.endswith("landing-zones"):
                jobs = [f"{stack} ({name})" for name in sorted(self.definitions())]
            # 払い出しが 1 つもなければ、払い出しのジョブはない。
            together += [[f"{job} / {phase}" for job in jobs] for phase in phases if jobs]
        if stacks[0].startswith("destroy "):
            together.append(["Verify nothing is left"])
        timeline, at = [], self._begins(run)
        for names in together:
            # 削除のあとに、実環境テストはない（飛ばす）。
            skipped = names[0].startswith("destroy ") and names[0].endswith("Live spec")
            length = 0.0 if skipped else PACE
            timeline += [(name, at, at + length) for name in names]
            at += length
            if run.get("fails") and names == [FAILING_JOB]:
                # 失敗したら、その先は動かない。
                break
        return timeline

    def _begins(self, run: dict[str, Any]) -> float:
        """この実行が、動き出す時刻。先に始まった実行が終わるまで、順番を待つ（本物と同じ）。"""
        older = [other for other in self.runs if other["at"] < run["at"]]
        if not older:
            return float(run["at"])
        return max(float(run["at"]), self._timeline(max(older, key=lambda item: item["at"]))[-1][2])

    @_one_at_a_time
    def busy(self, *, failed: bool = False) -> None:
        """main へのマージで始まった実行が、いま動いていることにする。

        `failed` なら、途中で失敗して、もう終わっていることにする。
        """
        self._newest_run += 1
        run = {"id": self._newest_run, "event": "push", "title": "feat: 通知先を足す"}
        started = self.clock() - (_LONG_AGO if failed else 0)
        self.runs.insert(0, {**run, "at": started, "reported": True, "fails": failed})

    def _run(self, run: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        finished = self._timeline(run)[-1][2] <= now
        failed = bool(run.get("fails"))
        if finished and not run["reported"]:
            run["reported"] = True
            if not failed:
                self.on_finish(run["title"].split(" ")[0])
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(run["at"]))
        waiting = now < self._begins(run)
        return {
            "id": run["id"],
            "event": run["event"],
            "display_title": run["title"],
            "status": "completed" if finished else "queued" if waiting else "in_progress",
            "conclusion": ("failure" if failed else "success") if finished else None,
            "run_started_at": started,
            "created_at": started,
            "html_url": self._page(),
            # 起動したのは、ポータルの App。テストは、ほかの人が起動した実行を足すことがある。
            "triggering_actor": {"login": run.get("actor", f"{self.SLUG}[bot]")},
        }

    def _jobs(self, run: dict[str, Any]) -> list[dict[str, Any]]:
        now = self.clock()
        jobs = []
        for index, (name, start, end) in enumerate(self._timeline(run)):
            if start > now:
                # 順番が来ていないジョブは、本物でも、まだ一覧に出てこない。
                break
            done = end <= now
            conclusion = ("skipped" if start == end else "success") if done else None
            if done and run.get("fails") and name == FAILING_JOB:
                conclusion = "failure"
            # 毎日の確認が、1 つのスタックに、設定との差分を見つけている。
            drifted = run["event"] == "schedule" and name == f"{DRIFTED_STACK} / Plan"
            jobs.append(
                {
                    "id": run["id"] * _JOBS_PER_RUN + index,
                    "name": name,
                    "status": "completed" if done else "in_progress",
                    "conclusion": conclusion,
                    "html_url": self._page(),
                    "steps": [{"name": DRIFT_STEP, "conclusion": "success"}] if drifted else [],
                }
            )
        return jobs

    def _signed_by_the_app(self, request: httpx.Request) -> bool:
        """App としてのトークン（JWT）が、この App の鍵で署名されていて、期限内か。"""
        try:
            token = request.headers["Authorization"].removeprefix("Bearer ")
            signing_input, _, signature = token.rpartition(".")
            claims = json.loads(_unbase64(signing_input.split(".")[1]))
            self.key.public_key().verify(
                _unbase64(signature),
                hashlib.sha256(signing_input.encode()).digest(),
                padding.PKCS1v15(),
                utils.Prehashed(hashes.SHA256()),
            )
        except (KeyError, IndexError, ValueError, InvalidSignature):
            return False
        return claims.get("iss") == str(self.APP_ID) and claims.get("exp", 0) > time.time()


LANDING_ZONE_FILES = "config/landing-zones/"

_EXIT_CODE = "Process completed with exit code 1."

TEAM_FILES = f"config/{config.TEAMS_DIR}/"

_VENDING_RUNS = 2000
"""払い出しのパイプラインの実行の番号は、これに PR の番号を足したもの。"""

_JOBS_PER_RUN = 1000
"""基盤のパイプラインのジョブの番号は、実行の番号 × これ + 順番。検査（PR）の番号と重ならない。"""

_LONG_AGO = 600
"""終わっている実行を足すときに、さかのぼる秒数（どの実行も、これより短い）。"""

FAILING_JOB = "connectivity / Apply"
"""失敗させる基盤のデプロイ（`deploy_fails`）が、止まるジョブ。"""

DRIFTED_STACK = "management"
"""見本で、毎日の確認が差分を見つけているスタック。"""


def _private_key(key: dict[str, Any]) -> rsa.RSAPrivateKey:
    """取り込まれた鍵（JSON Web Key）を、署名に使える形に戻す。"""
    n, e, d, p, q, dp, dq, qi = (
        int.from_bytes(_unbase64(key[name]), "big")
        for name in ("n", "e", "d", "p", "q", "dp", "dq", "qi")
    )
    return rsa.RSAPrivateNumbers(p, q, d, dp, dq, qi, rsa.RSAPublicNumbers(e, n)).private_key()


def _unbase64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
