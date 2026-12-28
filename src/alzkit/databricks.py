"""Databricks の一式を作るとき、会社の Databricks のアカウントを使えるまで待つ（ADR-0055）。

Databricks のアカウントは、会社に 1 つ。Azure が、初めてのワークスペースと一緒に作る。
その管理者を決められるのは、人（Entra ID のグローバル管理者）だけで、Azure の権限では代われない。
そこで、適用は、ワークスペースを作ったところで、パイプラインの ID が管理者になるのを待つ。
2 回目からは、もう済んでいるので、待たない。

許可を足した直後のアカウントと、作ったばかりのワークスペースでは、通信の決まりが行き渡るまで、
同じ呼び出しが断られたり通ったりする。一度通っても、その後に断られることがあるので、
断られたときだけ、続きからやり直す（Terraform は alzkit.reapply、ここの呼び出しは `REFUSED`）。
"""

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from alzkit.arm import Bearer, TokenCredential, send

ACCOUNT_URL = "https://accounts.azuredatabricks.net"
SCOPE = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default"
"""Azure Databricks の、Entra ID でのアプリケーション ID（どのテナントでも同じ）。"""

MODULE = "module.databricks["
"""state での、一式のモジュールのアドレスの先頭（stacks/landing-zones/databricks.tf）。"""

POLL = 30.0
ACCOUNT_POLLS = 120
"""最初の設定を待つ間隔（秒）と回数。1 時間。人が、画面の手順（5 分ほど）を終えるのを待つ。"""
WORKSPACE_POLLS = 120
"""通信の決まりが、新しいワークスペースに行き渡るのを待つ回数。間隔は同じで、1 時間。

2026-12-27 に実環境で測ったときは、4〜5 分だった。Databricks の文書には、ふつうは 1 時間以内とある。
"""
REFUSED = "ingress network policy"
"""通信の決まりに断られたときのエラーに、必ず入っている言葉。"""
REMOVAL_POLLS = 20
"""消したワークスペースから、通信の決まりが離れるのを待つ回数。間隔は同じで、10 分。"""


SETUP_STEP = "Set up Databricks first"
"""待つ手順の、適用のジョブの中での名前（.github/workflows/terraform.yaml）。ポータルが、これで見分ける。"""
SETUP_PENDING = (
    "会社の Databricks の最初の設定が、まだ終わっていません。"
    "ポータルの申請の画面にある手順（1 回だけ、5 分ほど）を終えてから、"
    "失敗したところをやり直してください。作ったものは、そのまま使われます。"
)


class DatabricksNotReady(Exception):
    """会社の Databricks を、まだ使えない。"""


@dataclass(frozen=True)
class Workspace:
    host: str


def workspace(state: Mapping[str, Any]) -> Workspace | None:
    """払い出しの state（terraform state pull）にある、一式のワークスペース。まだなければ None。"""
    for resource in state.get("resources", []):
        if (
            resource.get("mode") == "managed"
            and str(resource.get("module", "")).startswith(MODULE)
            and (resource["type"], resource["name"]) == ("azapi_resource", "workspace")
        ):
            for instance in resource["instances"]:
                output = instance["attributes"]["output"]
                return Workspace(str(output.get("value", output)["properties"]["workspaceUrl"]))
    return None


def step(definition: Mapping[str, Any], state: Mapping[str, Any]) -> str:
    """適用の前にすること。

    none（一式がない）、first（通信の決まりを、まだ付けていない）、ready（付けてある）、
    remove（定義から外したが、まだ残っている。最初の設定が済む前に外したときも、待たずに消せる）。
    """
    if "databricks" not in definition.get("services", {}):
        return "none" if workspace(state) is None else "remove"
    attached = any(
        resource["type"] == "databricks_workspace_network_option"
        for resource in state.get("resources", [])
        if str(resource.get("module", "")).startswith(MODULE)
    )
    return "ready" if attached else "first"


def tainted(state: Mapping[str, Any]) -> list[str]:
    """作りかけの印が付いた、Databricks の中のもののアドレス。

    作った直後の読み取りだけが断られても、Terraform は、作りかけの印を付け、次に消して作り直そうと
    する。できているものなので、印を外して使う（足りない設定があれば、次の適用が足す）。チームの
    データの場所（カタログ）では、作り直しを、削除ガードが止めてしまう。
    """
    return [
        f"{resource['module']}.{resource['type']}.{resource['name']}"
        + (f"[{json.dumps(instance['index_key'])}]" if "index_key" in instance else "")
        for resource in state.get("resources", [])
        if resource.get("mode") == "managed"
        and str(resource.get("module", "")).startswith(MODULE)
        and resource["type"].startswith("databricks_")
        for instance in resource["instances"]
        if instance.get("status") == "tainted"
    ]


class Databricks:
    """1 つのワークスペースと、そのアカウントを読むクライアント。"""

    def __init__(
        self,
        found: Workspace,
        credential: TokenCredential,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        report: Callable[[str], None] = print,
    ) -> None:
        self._host = found.host
        self._credential = credential
        self._http = httpx.Client(transport=transport, timeout=30)
        self._sleep = sleep
        self._report = report

    def account_id(self) -> str | None:
        """会社のアカウントの ID。サインインなしで読める入口に書いてある。"""
        response = self._get(f"https://{self._host}/.well-known/databricks-config", signed=False)
        if response.status_code != 200:
            return None
        return response.json().get("account_id") or None

    def wait_for_account(self) -> str:
        """パイプラインの ID が、アカウントの管理者として通るまで待つ。アカウントの ID を返す。"""
        for attempt in range(ACCOUNT_POLLS):
            account = self.account_id()
            if account is not None and self._opens(
                f"{ACCOUNT_URL}/api/2.0/accounts/{account}/network-policies"
            ):
                self._report("会社の Databricks のアカウントを、管理者として使える")
                return account
            if attempt == 0:
                self._report(
                    "会社の Databricks の最初の設定（1 回だけ）を待っている。"
                    "手順は、ポータルの申請の画面にある"
                )
            self._sleep(POLL)
        raise DatabricksNotReady(SETUP_PENDING)

    def wait_for_workspace(self) -> None:
        """新しいワークスペースの中に、パイプラインから触れるようになるまで待つ。"""
        for attempt in range(WORKSPACE_POLLS):
            if self._opens(
                f"https://{self._host}/api/2.1/unity-catalog/current-metastore-assignment"
            ):
                self._report("ワークスペースの中に触れる")
                return
            if attempt == 0:
                self._report("通信の決まりが、ワークスペースに行き渡るのを待っている（5 分ほど）")
            self._sleep(POLL)
        raise DatabricksNotReady(
            "通信の決まりが、まだワークスペースに行き渡っていません。"
            "しばらくして、失敗したところをやり直してください。作ったものは、そのまま使われます。"
        )

    def _opens(self, url: str) -> bool:
        """読めるか。断られたら、まだ。確かめるたびに、サインインし直す。"""
        response = self._get(url, signed=True)
        if response.status_code in (400, 401, 403, 404):
            return False
        response.raise_for_status()
        return True

    def _get(self, url: str, *, signed: bool) -> httpx.Response:
        bearer = Bearer(self._credential, SCOPE)
        return send(
            self._http,
            "GET",
            httpx.URL(url),
            headers=lambda: {"Authorization": bearer()} if signed else {},
            resend=True,
            sleep=self._sleep,
        )


def remove_gone_groups(
    credential: TokenCredential,
    account: str,
    names: Iterable[str],
    in_directory: Callable[[str], bool],
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """チームのグループ `names` のうち、もう Entra ID にないものを、会社のアカウントから外す。

    外したグループの名前を返す。`in_directory` は、オブジェクト ID が Entra ID にあるかを答える。

    Entra ID のグループを消しても、会社のアカウントには残る。アカウントは、同じ名前のグループを 2 つ
    持てないので、同じ名前で作り直したチームが、使えるようになる前に断られる（2026-12-28、実環境で確認）。
    最初の設定の直後に動くので、通信の決まりに断られたら、行き渡るまで待つ（`REFUSED`）。
    """
    bearer = Bearer(credential, SCOPE)
    groups = f"{ACCOUNT_URL}/api/2.0/accounts/{account}/scim/v2/Groups"
    removed = []
    with httpx.Client(transport=transport, timeout=30) as http:

        def ask(method: str, url: str, **params: str) -> httpx.Response:
            for attempt in range(ACCOUNT_POLLS):
                response = send(
                    http,
                    method,
                    url,
                    headers=lambda: {"Authorization": bearer()},
                    resend=True,
                    sleep=sleep,
                    params=params,
                )
                if response.status_code != 403 or REFUSED not in response.text:
                    break
                if attempt < ACCOUNT_POLLS - 1:
                    sleep(POLL)
            return response

        for name in names:
            listed = ask("GET", groups, filter=f'displayName eq "{name}"')
            listed.raise_for_status()
            for group in listed.json().get("Resources", []):
                # externalId がないものは、だれかが Databricks の中で作ったもの。触らない。
                object_id = group.get("externalId")
                if group["displayName"] != name or not object_id or in_directory(object_id):
                    continue
                gone = ask("DELETE", f"{groups}/{group['id']}")
                if gone.status_code != 404:
                    gone.raise_for_status()
                removed.append(name)
    return removed


def remove_policies(
    credential: TokenCredential,
    account: str,
    name: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[str]:
    """払い出し `name` の、通信の決まりを消す。消せずに残ったものの名前を返す。

    決まりは会社のアカウントにあり、ワークスペースを消しても残る。消してから 2 分ほどは、
    「まだ付いている」と断られるので（2026-12-27、実環境で確認）、待ってやり直す。
    会社で初めての設定が済む前に取り消したときは、アカウントを読めない。決まりも、まだ作っていない。
    """
    bearer = Bearer(credential, SCOPE)
    policies = f"{ACCOUNT_URL}/api/2.0/accounts/{account}/network-policies"

    def ask(method: str, url: str) -> httpx.Response:
        return send(
            http,
            method,
            url,
            headers=lambda: {"Authorization": bearer()},
            resend=True,
            sleep=sleep,
        )

    with httpx.Client(transport=transport, timeout=30) as http:
        # 名前は、modules/databricks-service/account.tf が決める（払い出しの名前と、8 桁の番号）。
        named = re.compile(rf"{re.escape(name)}-[0-9a-f]{{8}}")
        left, page = [], ""
        while True:
            listed = ask("GET", f"{policies}?page_token={page}" if page else policies)
            if listed.status_code in (401, 403):
                return []
            listed.raise_for_status()
            found = [item["network_policy_id"] for item in listed.json().get("items", [])]
            left += [policy for policy in found if named.fullmatch(policy)]
            if not (page := listed.json().get("next_page_token", "")):
                break
        for attempt in range(REMOVAL_POLLS):
            left = [
                policy
                for policy in left
                if ask("DELETE", f"{policies}/{policy}").status_code not in (200, 204, 404)
            ]
            if not left:
                break
            if attempt < REMOVAL_POLLS - 1:
                sleep(POLL)
    return left
