"""常設部分の片付け。種まきと bootstrap・portal のスタックが作ったものを、人の権限で消す。

基盤をやめるときの、最後の 1 回だけ使う。先に、基盤を「残すものも消す」を選んで削除しておく。

消すもの:

- ストレージアカウントの削除を拒否するポリシー（消す前に外す。残っていると、下が消せない）
- CI 用の ID、ポータルの ID、エージェントの ID への、ロールの割り当て（ID を消しても残る）と、
  請求のロール、独自のロールの定義とその割り当て、常設部分の予算
- ポータルのサインイン用のアプリ登録
- チームのグループとアプリの登録のうち、「削除済みの項目」に残ったもの（基盤の削除が消した後、
  30 日間残る。残ると、作り直した基盤が、同じ名前のアプリの登録を作れない）
- 常設部分とポータルのリソースグループ（state、CI 用の ID、ポータル、記録、鍵）
- エージェントが Entra に持つ ID と、そのブループリント（Foundry が作り、Foundry を消しても残る）
- 最上位の管理グループと、テナント全体の管理グループの設定。サブスクリプションは、
  テナントの直下へ移す

消さないもの:

- サブスクリプションと、その中の利用者のリソース
- リソースプロバイダーの登録、テナントの既定の利用者の権限（前の値が分からない。安全な側のまま残る）
- 削除済みのキーコンテナー。7 日の間は、だれにも完全には消せない（種まきをやり直すと、元に戻る）
- Azure が自動で置いたもの（NetworkWatcherRG など）と、GitHub の側のもの（リポジトリ、GitHub App）

どの操作も、あるものだけを消す。途中で止まっても、もう一度実行すれば、続きから進む。
常設部分のリソースグループは、最後に消す。

ふだんは、ワークフロー「Setup」から動かす（src/alzsetup）。手元からは、次のコマンドでもできる。

    uv run alzkit seed remove                        消すものを表示する（読み取りだけ）
    uv run alzkit seed remove --confirm <ID>         消す。ID は、最上位の管理グループ

基盤のもの（ログの保管など）が残っていると、断る。残したまま進むときは、--leave も付ける。
保持の設定をロックしたログの保管は、だれにも消せないので、断らずに残す。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from alzkit import leftovers, naming, seed, seed_resources
from alzkit.api_versions import (
    IDENTITY_API,
    MANAGEMENT_GROUP_API,
    POLICY_ASSIGNMENT_API,
    RESOURCE_GROUP_API,
    ROLE_ASSIGNMENT_API,
)
from alzkit.arm import ArmClient, ArmError, ArmOperationFailed, ArmWriter
from alzkit.config import Platform
from alzkit.graph import GraphClient
from alzkit.seed import DELETE, NONE, UPDATE, Change, Result

BUDGET_API = "2023-11-01"
WAIT_SECONDS = 20
# 消したロールの割り当てと、移したサブスクリプションが、Azure に行き渡るまで待つ回数。
SETTLE_TRIES = 60
# リソースグループが消えるまで待つ回数。外したポリシーが効かなくなるまでの時間も含む
# （Container Apps の環境の削除に、20 分ほどかかることがある）。
GROUP_TRIES = 180
# ほかのものを消した結果が行き渡るまで、Azure が返す断り。
UNSETTLED = (400, 403, 409, 412)

# エージェントが Entra に持つもの。画面に出す名前、Graph のパス、型。
AGENT_OBJECTS = (
    ("エージェントの ID", "/servicePrincipals", "#microsoft.graph.agentIdentity"),
    (
        "エージェントの ID のブループリント",
        "/applications",
        "#microsoft.graph.agentIdentityBlueprint",
    ),
)
# 払い出しの AI の一式（modules/ai-service）で、エージェントに付く名前。前の部分が、Foundry の名前。
SERVICE_AGENT = re.compile(r"(aif-[0-9a-f]{8})-.+")
CONTROL_GROUP = re.compile(r"rg-(?P<root>[a-z][a-z0-9]+)-control-[a-z0-9]+")


class StillDeployed(Exception):
    """基盤が、まだデプロイされている。常設部分を消すと、基盤を消す手段がなくなる。"""


def installed(arm: ArmClient) -> list[str]:
    """テナントにある常設部分の、最上位の管理グループの ID。

    読めるサブスクリプションだけを、目印のタグで探す。
    """
    rows = arm.graph(
        "resourcecontainers | where type =~ 'microsoft.resources/subscriptions/resourcegroups'"
        f" | where tags.deployed_by =~ '{seed_resources.DEPLOYED_BY}'"
        " | project name | order by name asc"
    )
    return [match["root"] for row in rows if (match := CONTROL_GROUP.fullmatch(row["name"]))]


@dataclass(frozen=True)
class Remaining:
    """基盤のリソースグループで、まだ残っているもの。"""

    groups: list[str]
    """先に消すもの（ログの保管など）の名前。常設部分を消した後は、パイプラインからは消せなくなる。"""
    locked: str | None
    """だれにも消せないので、残して進むもの。保持の設定をロックした、ログの書き出し先（ADR-0042）。"""


def remaining(arm: ArmClient, platform: Platform) -> Remaining:
    own = {
        naming.control_plane(platform).resource_group_name,
        naming.portal(platform).resource_group_name,
    }
    rows = arm.graph(
        "resourcecontainers | where type =~ 'microsoft.resources/subscriptions/resourcegroups'"
        f" | where name startswith 'rg-{platform.root_id}-' | project name | order by name asc"
    )
    groups = [row["name"] for row in rows if row["name"] not in own]
    archive = naming.platform_resources(platform)["log_archive_resource_group_name"]
    if archive not in groups or not leftovers.archive_locked(arm, platform):
        return Remaining(groups, None)
    return Remaining([name for name in groups if name != archive], archive)


def kept(archive: str, root_id: str) -> str:
    """だれにも消せない書き出し先を残したときに、知らせること。"""
    return (
        f"ログの書き出し先（{archive}）は、保持の設定をロックしてあるので、残しました。"
        "保持の期間が過ぎると、中のログは自動で消え、Azure ポータルで消せるようになります。"
        "それまでに、同じサブスクリプションで作り直すときは、"
        f"名前の先頭を {root_id} から変えてください（残っている書き出し先と、名前がぶつかります）。"
    )


class Remover:
    def __init__(
        self,
        platform: Platform,
        arm: ArmWriter,
        graph: GraphClient,
        *,
        apply: bool,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._graph = graph
        self._apply = apply
        self._sleep = sleep
        self._control = naming.control_plane(platform)
        self._portal = naming.portal(platform)
        self._groups = [
            naming.management_group_resource_id(group)
            for key, group in sorted(naming.management_group_ids(platform).items())
            if key in ("root", "canary")
        ]
        self.result = Result()

    # --- 共通 -----------------------------------------------------------------

    def _delete(self, title: str, path: str, api_version: str) -> None:
        """あれば消す。ほかのものを消した結果が行き渡るまで断られるので、間はやり直す。"""
        found = self._arm.get_or_none(path, api_version) is not None
        self.result.add(Change(DELETE if found else NONE, title, path))
        if found and self._apply:
            self._settled(lambda: self._arm.delete(path, api_version, missing_ok=True))

    def _settled(self, call: Callable[[], None]) -> None:
        for _ in range(SETTLE_TRIES - 1):
            try:
                call()
                return
            except ArmError as error:
                if error.status_code not in UNSETTLED:
                    raise
            except ArmOperationFailed:
                # 受け付けた後で失敗したもの。理由は同じ（子がまだ残って見える、など）。
                pass
            self._sleep(WAIT_SECONDS)
        call()

    def _descendants(self, group: str) -> list[dict[str, Any]]:
        if self._arm.get_or_none(group, MANAGEMENT_GROUP_API) is None:
            return []
        return list(self._arm.list(f"{group}/descendants", MANAGEMENT_GROUP_API))

    # --- 順番に ----------------------------------------------------------------

    def check(self) -> None:
        """最上位の管理グループの下に、管理グループが残っていないこと。"""
        for group in self._groups:
            if any(
                item["type"].lower().endswith("/managementgroups")
                for item in self._descendants(group)
            ):
                raise StillDeployed

    def protections(self) -> None:
        for path in (
            naming.state_protection_assignment_id(self._platform),
            naming.portal_protection_assignment_id(self._platform),
        ):
            title = "ストレージアカウントを削除させないポリシーの割り当て"
            self._delete(title, path, POLICY_ASSIGNMENT_API)
        self._delete(
            "ポリシー定義: 指定したストレージアカウントを削除させない",
            naming.state_protection_definition_id(self._platform),
            seed_resources.POLICY_DEFINITION_API,
        )

    def _principals(self) -> dict[str, str]:
        """常設部分にある ID の、オブジェクト ID => 名前。"""
        listings = [
            (
                group,
                RESOURCE_GROUP_API,
                "providers/Microsoft.ManagedIdentity/userAssignedIdentities",
                IDENTITY_API,
            )
            for group in (self._control.resource_group_id, self._portal.resource_group_id)
        ]
        foundry = seed_resources.COGNITIVE_SERVICES_API
        listings.append((self._portal.foundry_id, foundry, "projects", foundry))
        found: dict[str, str] = {}
        for parent, parent_api, children, api_version in listings:
            if self._arm.get_or_none(parent, parent_api) is None:
                continue
            for item in self._arm.list(f"{parent}/{children}", api_version):
                # ID は自分の properties に、エージェントのプロジェクトは identity に持つ。
                holder = item.get("identity") or item["properties"]
                if principal := holder.get("principalId"):
                    found[principal] = item["name"].rsplit("/", 1)[-1]
        return found

    def permissions(self) -> None:
        """ID へのロールの割り当て。範囲は、テナントの直下から、サブスクリプションの中まで。"""
        principals = self._principals()
        subscriptions = {self._control.subscription_id.lower()} | {
            item["name"].lower()
            for group in self._groups
            for item in self._descendants(group)
            if item["type"].lower().endswith("/subscriptions")
        }
        scopes = [
            seed_resources.ENTRA_DIAGNOSTICS_SCOPE,
            seed_resources.tenant_root_id(self._platform),
            *(
                group
                for group in self._groups
                if self._arm.get_or_none(group, MANAGEMENT_GROUP_API) is not None
            ),
            *(f"/subscriptions/{item}" for item in sorted(subscriptions)),
        ]
        seen: set[str] = set()
        # 独自のロールは、割り当てが 1 つでも残っていると消せない。だれに付けたものでも外す。
        custom = {path.rsplit("/", 1)[-1].lower() for path in self._custom_roles()}
        for scope in scopes:
            for item in self._arm.list(
                f"{scope}/providers/Microsoft.Authorization/roleAssignments", ROLE_ASSIGNMENT_API
            ):
                properties = item["properties"]
                name = principals.get(properties["principalId"])
                role = properties.get("roleDefinitionId", "").rsplit("/", 1)[-1].lower()
                if name is None and role in custom:
                    name = properties["principalId"]
                # 上の範囲の割り当ては、下の範囲の一覧にも出る。
                if name is None or item["id"].lower() in seen:
                    continue
                seen.add(item["id"].lower())
                self.result.add(Change(DELETE, f"{name} へのロールの割り当て", item["id"]))
                if self._apply:
                    self._arm.delete(item["id"], ROLE_ASSIGNMENT_API, missing_ok=True)
        self._billing(principals)

    def _billing(self, principals: dict[str, str]) -> None:
        scope = seed.billing_scope_of(self._platform, self._arm)
        if not scope:
            return
        try:
            held = list(self._arm.list(f"{scope}/billingRoleAssignments", seed.BILLING_API))
        except ArmError as error:
            if error.status_code not in (401, 403):
                raise
            # 請求の管理者でない人。ID が消えれば、残った割り当ては、だれにも効かない。
            self.result.add(Change(NONE, "請求のロール（権限がないので、消さない）", scope))
            return
        for item in held:
            name = principals.get(item["properties"].get("principalId", ""))
            if name is None:
                continue
            self.result.add(Change(DELETE, f"{name} への請求のロール", item["id"]))
            if self._apply:
                self._arm.delete(item["id"], seed.BILLING_API, missing_ok=True)

    def sign_in(self) -> None:
        """ポータルのサインイン用のアプリ登録。削除済みの項目からも消す（残ると、作り直せない）。"""
        title = "ポータルのサインイン用のアプリ登録"
        name = self._portal.registration_name
        path = f"/applications(uniqueName='{name}')"
        application = self._graph.get_or_none(path)
        # 前に途中で止まって、「削除済み」に残ったもの。
        found = {
            item["id"]
            for item in self._graph.list(
                seed_resources.DELETED_APPLICATIONS,
                **{"$filter": f"uniqueName eq '{name}'", "$select": "id,uniqueName"},
            )
        }
        self.result.add(Change(DELETE if application or found else NONE, title, path))
        if not self._apply:
            return
        if application:
            self._graph.delete(f"/applications/{application['id']}")
            found.add(application["id"])
        for item_id in sorted(found):
            self._purge(f"/directory/deletedItems/{item_id}")

    def teams(self) -> None:
        """チームのグループとアプリの登録のうち、「削除済みの項目」に残ったもの。

        基盤の削除（entra スタック）が消したものは、30 日間残る。作り直した基盤の ID は、前の ID の
        ものを消せないので、同じ名前のアプリの登録を作れず、apply が 403 で止まる（実環境で確認）。
        """
        kinds = (
            ("application", "アプリの登録", naming.application_prefix(self._platform)),
            ("group", "チームのグループ", naming.team_group_prefix(self._platform)),
        )
        for kind, title, prefix in kinds:
            found = self._graph.list(
                f"/directory/deletedItems/microsoft.graph.{kind}",
                **{"$filter": f"startswith(uniqueName,'{prefix}')", "$select": "id,uniqueName"},
            )
            for item in found:
                path = f"/directory/deletedItems/{item['id']}"
                self.result.add(Change(DELETE, f"削除済みの{title} {item['uniqueName']}", path))
                if self._apply:
                    self._graph.delete(path)

    def _purge(self, path: str) -> None:
        """「削除済み」に出てくるまで待って、消す。"""
        for _ in range(seed.GRAPH_WAIT_TRIES):
            if self._graph.get_or_none(path) is not None:
                self._graph.delete(path)
                return
            self._sleep(seed.GRAPH_WAIT_SECONDS)
        raise TimeoutError("アプリの登録が、「削除済み」に出てきません")

    def _custom_roles(self) -> list[str]:
        """独自のロールの定義のパス。"""
        top = naming.management_group_resource_id(self._platform.root_id)
        return [
            *(
                f"{top}/providers/Microsoft.Authorization/roleDefinitions/{role}"
                for role in naming.custom_role_ids(self._platform).values()
            ),
            self._portal.signing_role_id,
            self._portal.mail_role_id,
            self._portal.agent_projects_role_id,
            self._portal.agent_models_role_id,
        ]

    def roles(self) -> None:
        """独自のロールの定義。割り当てが残っている間は、Azure が断る。"""
        top = naming.management_group_resource_id(self._platform.root_id)
        exists = self._arm.get_or_none(top, MANAGEMENT_GROUP_API) is not None
        for path in self._custom_roles():
            if exists or not path.startswith(f"{top}/"):
                self._delete("独自のロールの定義", path, seed_resources.ROLE_DEFINITION_API)

    def budget(self) -> None:
        path = (
            f"/subscriptions/{self._control.subscription_id}/providers/Microsoft.Consumption"
            f"/budgets/budget-{self._platform.root_id}-control-plane"
        )
        self._delete("常設部分の予算", path, BUDGET_API)

    def resource_groups(self) -> None:
        """ポータル、常設部分の順。常設部分が残っているうちは、初期設定の作業から続けられる。"""
        self._group("ポータルのリソースグループ", self._portal.resource_group_id)
        # エージェントの置き場所は、消した後も「削除済み」として残り、名前とモデルの枠を押さえる。
        self._delete(
            "削除済みのエージェントの置き場所",
            seed_resources.deleted_foundry_path(self._platform),
            seed_resources.COGNITIVE_SERVICES_API,
        )
        self._agent_identities()
        title = "常設部分のリソースグループ（state、CI 用の ID）"
        self._group(title, self._control.resource_group_id)

    def _agent_identities(self) -> None:
        """エージェントが Entra に持つ ID と、そのブループリント。

        Foundry がエージェントごとに作り、置き場所の名前で始まる名前を付ける。払い出しの
        プロジェクトに利用者が作ったエージェントの分も、同じ。AI の一式の中で作ったものは、
        その Foundry がもうないときだけ消す（ほかの基盤のものを、消さない）。
        ID を先に消す（ブループリントを消しても、ID は残る）。
        """
        portal = f"{self._portal.foundry_name}-"
        running = {
            row["name"].lower()
            for row in self._arm.graph(
                "resources | where type =~ 'microsoft.cognitiveservices/accounts' | project name"
            )
        }

        def ours(name: str) -> bool:
            service = SERVICE_AGENT.fullmatch(name)
            return name.startswith(portal) or (service is not None and service[1] not in running)

        for title, path, kind in AGENT_OBJECTS:
            found = [
                item
                for item in self._graph.list(
                    path,
                    **{
                        "$filter": "startswith(displayName,'aif-')",
                        "$select": "id,displayName",
                    },
                )
                if item.get("@odata.type") == kind and ours(item["displayName"])
            ]
            if not found:
                self.result.add(Change(NONE, title, path))
            for item in found:
                item_path = f"{path}/{item['id']}"
                self.result.add(Change(DELETE, f"{title} {item['displayName']}", item_path))
                if self._apply:
                    self._graph.delete(item_path)

    def _group(self, title: str, path: str) -> None:
        found = self._arm.get_or_none(path, RESOURCE_GROUP_API) is not None
        self.result.add(Change(DELETE if found else NONE, title, path))
        if not found or not self._apply:
            return
        for _ in range(GROUP_TRIES):
            if not self._going(path):
                return
            self._sleep(WAIT_SECONDS)
        raise TimeoutError(f"{title}が、まだ消えていません")

    def _going(self, path: str) -> bool:
        """リソースグループが、まだあるか。消している途中でなければ、消し始める。

        断られるのは、外したばかりのポリシーがまだ効いている間と、中のものが使用中の間。
        途中で失敗して止まった削除も、ここで始め直す。
        """
        group = self._arm.get_or_none(path, RESOURCE_GROUP_API)
        if group is None:
            return False
        if group["properties"].get("provisioningState") != "Deleting":
            try:
                self._arm.begin_delete(path, RESOURCE_GROUP_API)
            except ArmError as error:
                if error.status_code not in (404, *UNSETTLED):
                    raise
        return True

    def hierarchy(self) -> None:
        """サブスクリプションをテナントの直下へ移してから、最上位の管理グループを消す。"""
        tenant = seed_resources.tenant_root_id(self._platform)
        # 新しいサブスクリプションの置き場所が、消す管理グループを指している。先に外す。
        # ほかの管理グループを指していれば、別の基盤か、人が決めた設定なので、触らない。
        path = f"{tenant}/settings/default"
        settings = self._arm.get_or_none(path, MANAGEMENT_GROUP_API) or {"properties": {}}
        default = settings["properties"].get("defaultManagementGroup") or ""
        if default.rsplit("/", 1)[-1].lower() == self._platform.root_id.lower():
            self._delete("テナント全体の、管理グループの設定", path, MANAGEMENT_GROUP_API)
        for group in self._groups:
            for item in self._subscriptions(group):
                title = f"サブスクリプション {item['properties']['displayName']} をテナントの直下へ"
                path = f"{tenant}/subscriptions/{item['name']}"
                self.result.add(Change(UPDATE, title, path))
                if self._apply:
                    self._arm.put(path, MANAGEMENT_GROUP_API, {})
        for group in reversed(self._groups):
            self._delete("最上位の管理グループ", group, MANAGEMENT_GROUP_API)

    def _subscriptions(self, group: str) -> Iterator[dict[str, Any]]:
        for item in self._descendants(group):
            if item["type"].lower().endswith("/subscriptions"):
                yield item


STEPS = (
    Remover.protections,
    Remover.permissions,
    Remover.sign_in,
    Remover.teams,
    Remover.roles,
    Remover.budget,
    Remover.hierarchy,
    Remover.resource_groups,
)


def run(
    platform: Platform,
    arm: ArmWriter,
    graph: GraphClient,
    *,
    apply: bool,
    report: Callable[[Change], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    """常設部分を消す。`apply` が False なら、読み取りだけで、消すものを返す。"""
    remover = Remover(platform, arm, graph, apply=apply, sleep=sleep)
    remover.result.report = report
    remover.check()
    for step in STEPS:
        step(remover)
    return remover.result
