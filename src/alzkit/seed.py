"""種まき。パイプラインが自分で動けるようになるまでの最小限を、人の権限で作る。

作るもの（すべて常設部分。基盤を削除しても残す）:

- state 用のストレージアカウントと、`bootstrap` スタックの state を置くコンテナー
- state 用のストレージアカウントを削除させないポリシー
- CI 用の ID のうち、テナントの管理者にしか与えられない権限が要るもの（`plan`、`bootstrap`、
  `directory`、`management`、`vending`）と、ポータルの ID。CI 用の ID は、このリポジトリの
  GitHub Actions だけを信頼する。ほかの CI 用の ID は、bootstrap スタックが作る
- 上の ID への、Microsoft Graph の権限（チームとアプリの登録。docs/adr/ADR-0038）
- `management` への、Entra ID の診断設定を変える権限（監査ログとサインインログの送信。
  テナント全体の設定だが、中身は management スタックが持つ）
- サブスクリプションの請求先。`vending` に、新しいサブスクリプションを作る権限を与え、請求先を、
  state のリソースグループのタグに控える（公開のリポジトリには書かない）
- テナントの既定の利用者の権限。グループ、アプリの登録、テナントは、申請（チームの定義）で
  だけ作る
- 最上位の管理グループ（基盤の置き場所）と、テナント全体の管理グループの設定
- 上の ID へのロール割り当て
- ポータルの置き場所（リソースグループ、ストレージアカウント、Container Apps の環境）と、
  サインイン用のアプリ登録。アプリ登録は Entra ID のオブジェクトで、パイプラインの ID には作れない。
  サインイン先の URL が Container Apps の環境ごとに決まるので、環境もここで作る
- ポータルの記録を置くテーブルと、GitHub App の秘密鍵を置くキーコンテナー、その鍵の取り込みと
  署名だけができるロール。CI 用の ID には、キーコンテナーやロールを作る権限を与えない
- エージェントの置き場所（Foundry のリソース）と、共通と基盤管理者用のプロジェクト、その ID の権限
  （docs/adr/ADR-0036）。最上位の管理グループへのロールの割り当てを、CI 用の ID にさせない

基盤用サブスクリプションが最上位の管理グループの外にあれば、その直下へ移す。

Terraform の state を置く場所そのものを作るので、Terraform では管理しない。
何度実行しても同じ結果になる。`plan` は読み取りだけで、何が変わるかを表示する。

    uv run alzkit seed plan
    uv run alzkit seed apply
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from alzkit import naming, roles
from alzkit.api_versions import (
    MANAGEMENT_GROUP_API,
    POLICY_ASSIGNMENT_API,
    RESOURCE_GROUP_API,
)
from alzkit.arm import (
    PROVIDER_API_VERSION,
    ArmClient,
    ArmError,
    ArmOperationFailed,
    ArmWriter,
)
from alzkit.config import SEED_FILE, Platform
from alzkit.graph import GRAPH_BETA, GraphClient, GraphError
from alzkit.seed_resources import (
    ADMIN_ROLE_ID,
    ARM_MCP_APP_ID,
    BILLING_TAG,
    DELETED_APPLICATIONS,
    Resource,
    RoleAssignment,
    agent_models_role,
    agent_project,
    agent_projects_role,
    arm_mcp_connection,
    blob_service,
    deleted_foundry_path,
    deleted_vault_path,
    federated_credential,
    foundry,
    hierarchy_settings,
    identity,
    last,
    management_groups,
    portal_environment,
    portal_hostname,
    portal_identity,
    portal_mail_role,
    portal_protection_assignment,
    portal_resource_group,
    portal_signing_role,
    portal_storage_account,
    portal_vault,
    records_table,
    registration,
    releases_container,
    resource_group,
    role_assignment,
    role_assignments,
    short_scope,
    state_container,
    state_protection_assignment,
    state_protection_definition,
    storage_account,
    subscription_placement,
)

# Defender for Cloud が、サブスクリプションに自動で置く MCSB の割り当ての名前。
DEFAULT_BENCHMARK = "SecurityCenterBuiltIn"
# 種まきが作る CI 用の ID。テナントの管理者にしか与えられない権限（Microsoft Graph、Entra ID の
# 診断設定、請求）が要るもの。ほかの ID は bootstrap スタックが作る。
IDENTITIES = ("plan", "bootstrap", "directory", "management", "vending")
# Microsoft Graph の権限（アプリケーションの権限）。ID ごとに、ここにあるものだけを与え、
# ほかは外す。
# - plan:      チームとアプリの登録の plan に、読むだけ
# - directory: チームのグループとアプリの登録を作る。変えられるのは、自分が所有者のものだけ。
#              読むのはテナント全体（削除済みの項目に、同じ名前のアプリが残っていないかを見る）。
#              グループも、名前と説明をテナント全体で読む。読めないと、手で消されたグループが
#              404 ではなく 403 になり、Terraform が「消えた」と分からず、apply が止まる
#              （実環境で確認）
# - vending:   払い出しの使う人に書いたチームの、グループの ID を、一意な名前で探す。チームの
#              アプリは、アプリの登録を一意な名前で探し、そのサービスプリンシパルの ID を読む
# - ポータル:  チームのメンバーの足し引き（所有者のグループだけ）、アカウントの作成
GRAPH_PERMISSIONS = {
    "plan": ("Application.Read.All", "Group.ReadBasic.All", "User.ReadBasic.All"),
    "directory": (
        "Application.Read.All",
        "Application.ReadWrite.OwnedBy",
        "Group.Create",
        "Group.ReadBasic.All",
        "User.ReadBasic.All",
    ),
    "vending": ("Application.Read.All", "Group.ReadBasic.All"),
}
PORTAL_GRAPH_PERMISSIONS = (
    "Application.Read.All",
    "Group.Create",
    "Group.ReadBasic.All",
    "User.Create",
    "User.ReadBasic.All",
)
# テナントの既定の利用者の権限。グループ、アプリの登録、テナント、エージェント ID の
# ブループリントは、利用者に作らせない（グループとアプリの登録は、申請で作る）。
# ゲストの招待は、管理者とゲストの招待元のロールを持つ人だけ（ポータルでは招待しない）。
# allowedToCreateAgentIdentityBlueprints は beta にしかない（2026-12、実テナントで確かめた）。
# v1.0 に入るまで、この設定は beta で読み書きする。
AUTHORIZATION_POLICY_PATH = f"{GRAPH_BETA}/policies/authorizationPolicy/authorizationPolicy"
AUTHORIZATION_POLICY = {
    "allowInvitesFrom": "adminsAndGuestInviters",
    "defaultUserRolePermissions": {
        "allowedToCreateAgentIdentityBlueprints": False,
        "allowedToCreateApps": False,
        "allowedToCreateSecurityGroups": False,
        "allowedToCreateTenants": False,
    },
}
BILLING_API = "2024-04-01"
# 請求先の中で、サブスクリプションを作ることだけができる、請求のロール。契約の種類で名前が違う。
SUBSCRIPTION_CREATOR_ROLES = ("Azure subscription creator", "SubscriptionCreator")
# 作ったばかりの ID は、Graph からまだ見えないことがある。見えるまで待つ回数と間隔（秒）。
GRAPH_WAIT_TRIES = 12
GRAPH_WAIT_SECONDS = 10
# 作ったばかり・消したばかりのものを、Azure のほかの場所がまだ知らない間の、一時的な失敗。
# 待って、もう一度送る（PUT と登録は、何度送っても結果が同じ）。
UNSETTLED = (
    # 消した管理グループと同じ名前で作り直すと、作った人へのロールの割り当てに、たまに失敗する
    # （2026-12-24、実環境。管理グループのモジュールも、同じものをやり直す）。
    "could not be reconciled",
    "MalformedRoleAssignmentRequest",
    "ManagementGroupNotFound",
    "PrincipalNotFound",
    "RoleDefinitionDoesNotExist",
    "does not exist",
)
# 常設部分のサブスクリプションで、種まきが作るリソースに必要なリソースプロバイダー。
PROVIDERS = (
    "Microsoft.Storage",
    "Microsoft.ManagedIdentity",
    "Microsoft.App",
    "Microsoft.KeyVault",
    # 定期通知のメール（Communication Services）。メールでも送るときに、ポータルのスタックが作る。
    "Microsoft.Communication",
    # エージェント（Foundry）。
    "Microsoft.CognitiveServices",
)
# 本番の階層の最上位の管理グループに登録するリソースプロバイダー。
# ネットワークの管理（AVNM）が、管理グループを範囲にするのに要る。
GROUP_PROVIDERS = ("Microsoft.Network",)
SEED_FILE_HEADER = (
    "# `alzkit seed apply` が書く。手で編集しない。どれも秘密ではない。\n"
    "#\n"
    "# plan_client_id:   パイプラインが最初に Azure へサインインするときに使う ID\n"
    "# portal_client_id: ポータルのサインイン用のアプリ登録\n"
    "# portal_hostname:  ポータルのホスト名\n"
    "# region:           常設部分を置いたリージョン（種まきのときの主リージョン）と、その短縮名。\n"
    "#                   常設部分の名前に入っているので、主リージョンは、種まきの後は変えられない\n"
)
# Microsoft Graph。サインインに要る委任のアクセス許可（下の SIGN_IN_SCOPES）の持ち主。
MICROSOFT_GRAPH_APP_ID = "00000003-0000-0000-c000-000000000000"
# サインインで受け取る情報。だれか（openid）、名前（profile）、メールアドレス（email）。
SIGN_IN_SCOPES = "openid profile email"
CREATE = "create"
UPDATE = "update"
NONE = "none"
DELETE = "delete"
PENDING = "pending"
ALWAYS = "always"
SYMBOLS = {
    CREATE: "+ 作成    ",
    UPDATE: "~ 変更    ",
    NONE: "= 変更なし",
    DELETE: "- 削除    ",
    PENDING: "+ 作成    ",
    ALWAYS: "> 毎回実行",
}


@dataclass(frozen=True)
class Change:
    action: str
    title: str
    path: str
    differences: tuple[str, ...] = ()

    def __str__(self) -> str:
        lines = [f"{SYMBOLS[self.action]} {self.title}"]
        lines += [f"             {difference}" for difference in self.differences]
        return "\n".join(lines)


@dataclass
class Result:
    changes: list[Change] = field(default_factory=list)
    client_ids: dict[str, str] = field(default_factory=dict)
    portal_client_id: str | None = None
    portal_hostname: str | None = None
    report: Callable[[Change], None] | None = None
    """1 件ごとに呼ぶ。初期設定の画面が、進み具合を出すのに使う。"""

    def add(self, change: Change) -> None:
        self.changes.append(change)
        if self.report:
            self.report(change)

    @property
    def pending(self) -> list[Change]:
        return [change for change in self.changes if change.action not in (NONE, ALWAYS)]


# --- 比較 -------------------------------------------------------------------


def differences(desired: Any, actual: Any, path: str = "") -> Iterator[str]:
    """`desired` に書いた項目のうち、`actual` と違うものを「項目: 今の値 → あるべき値」で返す。"""
    if isinstance(desired, Mapping):
        actual_mapping = actual if isinstance(actual, Mapping) else {}
        for key, value in desired.items():
            yield from differences(value, actual_mapping.get(key), f"{path}.{key}" if path else key)
    elif _lists_of_mappings(desired, actual):
        # 並びと数が同じなら、要素ごとに、書いた項目だけを比べる（Azure が足した項目は見ない）。
        for index, (wanted, found) in enumerate(zip(desired, actual, strict=True)):
            yield from differences(wanted, found, f"{path}[{index}]")
    elif not _same(path, desired, actual):
        yield f"{path}: {actual!r} → {desired!r}"


def _lists_of_mappings(desired: Any, actual: Any) -> bool:
    return (
        isinstance(desired, list)
        and isinstance(actual, list)
        and len(desired) == len(actual)
        and all(isinstance(item, Mapping) for item in (*desired, *actual))
    )


def _same(path: str, desired: Any, actual: Any) -> bool:
    if isinstance(desired, str) and isinstance(actual, str):
        if path == "location":
            # Azure は、表示名（Japan East）で返すことがある。
            return desired.replace(" ", "").lower() == actual.replace(" ", "").lower()
        if path.endswith(("roleDefinitionId", "defaultManagementGroup")):
            # 前半は、スコープによって変わるか、返ってこない。末尾の ID で比べる。
            return desired.rsplit("/", 1)[-1].lower() == actual.rsplit("/", 1)[-1].lower()
        if path.endswith("condition"):
            return desired.split() == actual.split()
        if desired.startswith("/"):
            return desired.lower() == actual.lower()
    return desired == actual


# --- 実行 -------------------------------------------------------------------


class BillingRoleRefused(Exception):
    """選んだ請求先で、ロールを割り当てられない人が、種まきをした。"""


# 最上位の管理グループの中身の種類。日本語と英語での呼び方。
CONTENT_KINDS = {
    "group": ("管理グループ", "management group"),
    "subscription": ("サブスクリプション", "subscription"),
    "policy": ("ポリシー", "policy"),
}


# 最上位の管理グループに直接あるポリシー。削除の後の検査（tests/spec/test_destroyed.py）と同じもの。
TOP_GROUP_POLICIES = ("policyAssignments", "policySetDefinitions", "policyDefinitions")


# ポリシーの定義の一覧。絞り込み（atExactScope）を実環境で確かめた版。
POLICY_LIST_API = "2023-04-01"


# 理由の文に名前を出す数。残りは、件数だけ。
SHOWN_CONTENTS = 5


class TopGroupInUse(Exception):
    """初めての種まきで、最上位の管理グループにする ID の管理グループが、もうあって、中身がある。"""

    def __init__(self, found: Sequence[tuple[str, str, str]]) -> None:
        self.found = tuple(found)
        """管理グループの ID、種類（`CONTENT_KINDS` のキー）、名前。"""
        super().__init__(self.ja)

    @property
    def ja(self) -> str:
        groups, contents = self._named(0, "、", "ほか {} 件")
        return (
            f"管理グループ {groups} が、もうあって、中身があります（{contents}）。"
            "基盤は、最上位の管理グループの下を全部自分で持つので、中身のある管理グループは使えません。"
            "リソースの名前の先頭を別のものにするか、Azure で中身を外へ出してから"
            "（空の管理グループとポリシーは消してから）、やり直してください。"
        )

    @property
    def en(self) -> str:
        groups, contents = self._named(1, ", ", "{} more")
        return (
            f"The management group {groups} already exists and is not empty ({contents}). "
            "The platform owns everything under its top management groups, so it cannot use one "
            "that has contents. Choose another prefix of resource names, or empty it in Azure "
            "(move its subscriptions out, delete its child management groups and policies), "
            "then retry."
        )

    def _named(self, language: int, comma: str, more: str) -> tuple[str, str]:
        groups = comma.join(dict.fromkeys(group for group, _, _ in self.found))
        contents = [f"{CONTENT_KINDS[kind][language]} {name}" for _, kind, name in self.found]
        shown = contents[:SHOWN_CONTENTS]
        if len(contents) > SHOWN_CONTENTS:
            shown.append(more.format(len(contents) - SHOWN_CONTENTS))
        return groups, comma.join(shown)


def top_group_contents(platform: Platform, arm: ArmClient) -> list[tuple[str, str, str]]:
    """最上位の管理グループにする ID の管理グループが、もうあるときの、その中身。

    子孫の管理グループ、基盤用ではないサブスクリプション、直接あるポリシー（割り当てと、独自の定義）。
    基盤は、最上位の管理グループの下を、設定どおりに過不足なく持つ（FR-GOV-01）。前からある中身を
    残して使うと、デプロイの検査が知らない管理グループで止まり、知らないサブスクリプションには
    基盤のポリシーが掛かる。初めての種まきの前に確かめる。その後の中身は、基盤のもの。
    """
    own = {value.lower() for value in platform.subscriptions.values()}
    found: list[tuple[str, str, str]] = []
    for group_id in naming.management_group_ids(platform).values():
        top = naming.management_group_resource_id(group_id)
        if arm.get_or_none(top, MANAGEMENT_GROUP_API) is None:
            continue
        for item in arm.list(f"{top}/descendants", MANAGEMENT_GROUP_API):
            name = item.get("properties", {}).get("displayName") or item["name"]
            if not item["type"].lower().endswith("/subscriptions"):
                found.append((group_id, "group", name))
            elif item["name"].lower() not in own:
                found.append((group_id, "subscription", name))
        for kind in TOP_GROUP_POLICIES:
            api_version = POLICY_ASSIGNMENT_API if kind == "policyAssignments" else POLICY_LIST_API
            listed = arm.list(
                f"{top}/providers/Microsoft.Authorization/{kind}",
                api_version,
                **{"$filter": "atExactScope()"},
            )
            # 組み込みの定義は、どのスコープの一覧にも出てくる。
            found += [
                (group_id, "policy", item["name"])
                for item in listed
                if item["id"].lower().startswith(f"{top.lower()}/")
            ]
    return found


class Seeder:
    def __init__(
        self,
        arm: ArmWriter,
        graph: GraphClient,
        *,
        apply: bool,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._arm = arm
        self._graph = graph
        self._apply = apply
        self._sleep = sleep
        self.result = Result()

    def provider(self, subscription_id: str, namespace: str) -> None:
        path = f"/subscriptions/{subscription_id}/providers/{namespace}"
        title = f"リソースプロバイダー {namespace} の登録"
        state = self._arm.get(path, PROVIDER_API_VERSION).get("registrationState")
        if state == "Registered":
            self.result.add(Change(NONE, title, path))
            return
        self.result.add(
            Change(UPDATE, title, path, (f"registrationState: {state!r} → 'Registered'",))
        )
        if self._apply:
            self._arm.register_provider(subscription_id, namespace)

    def group_provider(self, group_id: str, namespace: str) -> None:
        """管理グループへの、リソースプロバイダーの登録。

        登録の状態を読む方法がないので、apply のたびに頼む。何度頼んでも、結果は同じ。
        """
        path = f"{naming.management_group_resource_id(group_id)}/providers/{namespace}"
        title = f"管理グループ {group_id} への、リソースプロバイダー {namespace} の登録"
        self.result.add(Change(ALWAYS, title, path))
        if self._apply:
            self._settled(lambda: self._arm.post(f"{path}/register", MANAGEMENT_GROUP_API))

    def ensure(self, resource: Resource) -> dict[str, Any] | None:
        """リソースをあるべき姿にする。今の状態（plan で、まだなければ None）を返す。"""
        current = self._arm.get_or_none(resource.path, resource.api_version)
        found = () if current is None else tuple(differences(resource.body, current))
        action = CREATE if current is None else UPDATE if found else NONE
        self.result.add(Change(action, resource.title, resource.path, found))
        if action != NONE and self._apply:
            current = self._put(resource.path, resource.api_version, dict(resource.body))
        return current

    def _put(self, path: str, api_version: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._settled(lambda: self._arm.put(path, api_version, body))

    def _settled[T](self, call: Callable[[], T]) -> T:
        """作ったばかり・消したばかりのものが行き渡るまで、待ってやり直す。ほかの失敗は、すぐ返す。"""
        for _ in range(GRAPH_WAIT_TRIES - 1):
            try:
                return call()
            except (ArmError, ArmOperationFailed) as error:
                if not any(reason in str(error) for reason in UNSETTLED):
                    raise
                self._sleep(GRAPH_WAIT_SECONDS)
        return call()

    def revive(self, resource: Resource, deleted: str, how: Mapping[str, Any]) -> None:
        """消してから日が浅く、Azure が名前を押さえているものを、元に戻す。

        キーコンテナーとエージェントの置き場所は、消してもしばらく「削除済み」として残り、その間は
        同じ名前で作れない。`deleted` は、削除済みのものを読むパス。`how` は、元に戻すときに足す
        プロパティ。戻した後の中身は、続けて `ensure` があるべき姿にする。
        """
        if self._arm.get_or_none(resource.path, resource.api_version) is not None:
            return
        if self._arm.get_or_none(deleted, resource.api_version) is None:
            return
        self.result.add(Change(UPDATE, f"{resource.title}（削除済みのものを元に戻す）", deleted))
        if self._apply:
            properties = {**resource.body["properties"], **how}
            body = {**resource.body, "properties": properties}
            self._put(resource.path, resource.api_version, body)

    def inside(self, platform: Platform) -> set[str] | None:
        """最上位の管理グループの下（子孫を含む）にあるサブスクリプション。

        管理グループがなければ None。
        """
        root = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
        if self._arm.get_or_none(root, MANAGEMENT_GROUP_API) is None:
            return None
        return {
            item["name"].lower()
            for item in self._arm.list(f"{root}/descendants", MANAGEMENT_GROUP_API)
            if item["type"].lower().endswith("/subscriptions")
        }

    def place(self, platform: Platform, subscription_id: str, inside: set[str] | None) -> None:
        """基盤用サブスクリプションが階層の外にあれば、最上位の管理グループの直下へ移す。

        すでに階層の中（子孫の管理グループを含む）にあれば動かさない。配置はパイプラインが行う。
        """
        resource = subscription_placement(platform, subscription_id)
        if inside is not None and subscription_id.lower() in inside:
            self.result.add(Change(NONE, resource.title, resource.path))
            return
        self.result.add(Change(UPDATE, resource.title, resource.path))
        if self._apply:
            self._put(resource.path, resource.api_version, dict(resource.body))

    def remove_default_benchmark(self, subscription_id: str) -> None:
        """Defender for Cloud が自動で割り当てた MCSB（SecurityCenterBuiltIn）が残っていれば消す。

        基盤の MCSB は、最上位の管理グループに割り当てる。階層に入る前から Defender for Cloud を
        使っていたサブスクリプションには、自動の割り当てが残り、同じ推奨事項を二重に評価する。
        管理グループに割り当てがあれば作り直されない（実環境で確かめた）ので、
        ここで 1 回消せば足りる。
        CI 用の ID には、割り当てを消す権限（権限の管理）を与えないので、種まきで消す。
        払い出したサブスクリプションでは、払い出しのスタックが消す。
        """
        path = (
            f"/subscriptions/{subscription_id}/providers/Microsoft.Authorization"
            f"/policyAssignments/{DEFAULT_BENCHMARK}"
        )
        title = f"自動で割り当てられた MCSB（{DEFAULT_BENCHMARK}）: {subscription_id}"
        found = self._arm.get_or_none(path, POLICY_ASSIGNMENT_API) is not None
        self.result.add(Change(DELETE if found else NONE, title, path))
        if found and self._apply:
            self._arm.delete(path, POLICY_ASSIGNMENT_API)

    def agents(self, platform: Platform) -> None:
        """エージェントの置き場所と、共通と基盤管理者用のプロジェクト（ADR-0036）。

        - 共通（shared）: サブスクリプションを選ばない相談。ID にロールを付けない
          （Azure の資源を読めない）
        - 基盤管理者用（admin）: 調査。ID に、本番の階層の最上位の管理グループの閲覧者を付ける
        払い出しごとのプロジェクトは、払い出しのスタックが作る。
        """
        self.service_principal(ARM_MCP_APP_ID, "ARM MCP サーバーのサービスプリンシパル")
        self.ensure(agent_projects_role(platform))
        self.ensure(agent_models_role(platform))
        self.revive(foundry(platform), deleted_foundry_path(platform), {"restore": True})
        if self.ensure(foundry(platform)) is None:
            for name in (naming.SHARED_PROJECT, naming.ADMIN_PROJECT):
                self.pending(f"エージェントのプロジェクト {name} と、ARM MCP サーバーへの接続")
            self.pending("admin のプロジェクトの ID に Reader: 最上位の管理グループ")
            return
        projects = {
            naming.SHARED_PROJECT: "サブスクリプションを選ばない相談。Azure の資源は読めない。",
            naming.ADMIN_PROJECT: "基盤管理者の調査。本番の階層の全体を読める。",
        }
        for name, description in projects.items():
            resource = agent_project(platform, name, description)
            current = self.ensure(resource)
            if current is None:
                self.pending(f"ARM MCP サーバーへの接続: {name}")
                continue
            self.ensure(arm_mcp_connection(resource.path))
            if name != naming.ADMIN_PROJECT:
                continue
            root = naming.management_group_resource_id(
                naming.management_group_ids(platform)["root"]
            )
            assignment = RoleAssignment(f"{name} のプロジェクトの ID", root, roles.READER)
            self.ensure(role_assignment(assignment, current["identity"]["principalId"]))

    def subscription_creator(
        self, platform: Platform, billing_scope: str, principal_id: str | None
    ) -> None:
        """vending に、請求先の中でサブスクリプションを作ることだけができる、請求のロールを与える。

        請求のロールは、Azure のロールとは別の仕組み。与えられるのは、請求先の所有者。
        """
        title = "vending に、サブスクリプションを作る請求のロール"
        if principal_id is None:
            self.pending(title)
            return
        try:
            self._subscription_creator(platform, billing_scope, principal_id, title)
        except ArmError as error:
            if error.status_code in (401, 403):
                raise BillingRoleRefused(str(error)) from error
            raise

    def _subscription_creator(
        self, platform: Platform, billing_scope: str, principal_id: str, title: str
    ) -> None:
        path = f"{billing_scope}/billingRoleAssignments"
        role = next(
            item["id"]
            for item in self._arm.list(f"{billing_scope}/billingRoleDefinitions", BILLING_API)
            if item["properties"]["roleName"] in SUBSCRIPTION_CREATOR_ROLES
        )
        held = any(
            item["properties"].get("principalId") == principal_id
            and last(item["properties"]["roleDefinitionId"]) == last(role)
            for item in self._arm.list(path, BILLING_API)
        )
        self.result.add(Change(NONE if held else CREATE, title, path))
        if held or not self._apply:
            return
        body = {
            "principalId": principal_id,
            "principalTenantId": platform.tenant_id,
            "roleDefinitionId": role,
        }
        if "/enrollmentAccounts/" in billing_scope:
            # 企業契約（EA）。名前（GUID）を自分で決めて、置く。
            name = uuid.uuid5(uuid.NAMESPACE_URL, f"{billing_scope}/{principal_id}/{role}")
            assignment = f"{path}/{name}"
            self._when_visible(lambda: self._arm.put(assignment, BILLING_API, {"properties": body}))
            return
        action = f"{billing_scope}/createBillingRoleAssignment"
        self._when_visible(lambda: self._arm.post(action, BILLING_API, body))

    def _when_visible[T](self, call: Callable[[], T]) -> T:
        """作ったばかりのものが、請求の仕組みや、Graph の別の複製から見えるまで、待ってやり直す。"""
        for _ in range(GRAPH_WAIT_TRIES - 1):
            try:
                return call()
            except (ArmError, GraphError) as error:
                if error.status_code not in (400, 404):
                    raise
                self._sleep(GRAPH_WAIT_SECONDS)
        return call()

    def service_principal(self, app_id: str, title: str) -> None:
        """Microsoft のアプリの、テナントの中での実体。なければ作る。"""
        path = f"/servicePrincipals(appId='{app_id}')"
        found = self._graph.get_or_none(path) is not None
        self.result.add(Change(NONE if found else CREATE, title, path))
        if not found and self._apply:
            self._graph.post("/servicePrincipals", {"appId": app_id})

    def graph_permissions(
        self, name: str, principal_id: str | None, permissions: Sequence[str]
    ) -> None:
        """ID に、Microsoft Graph の権限（アプリケーションの権限）を与える。

        ほかの Graph の権限は外す。`principal_id` が None なら、ID がまだない。
        """
        title = f"{name} に Microsoft Graph の権限: {', '.join(permissions)}"
        if principal_id is None:
            self.pending(title)
            return
        graph = self._graph.get(
            f"/servicePrincipals(appId='{MICROSOFT_GRAPH_APP_ID}')", **{"$select": "id,appRoles"}
        )
        role_ids = {role["value"]: role["id"] for role in graph["appRoles"]}
        names = {role_id: value for value, role_id in role_ids.items()}
        path = f"/servicePrincipals/{principal_id}/appRoleAssignments"
        held = {
            item["appRoleId"]: item["id"]
            for item in self._when_visible(lambda: self._graph.list(path))
            if item["resourceId"] == graph["id"]
        }
        missing = [permission for permission in permissions if role_ids[permission] not in held]
        extra = {
            role_id: item for role_id, item in held.items() if names.get(role_id) not in permissions
        }
        found = tuple(
            [f"足す: {permission}" for permission in missing]
            + [f"外す: {names.get(role_id, role_id)}" for role_id in extra]
        )
        action = CREATE if not held else UPDATE if found else NONE
        self.result.add(Change(action, title, path, found))
        if not self._apply:
            return
        for permission in missing:
            body = {
                "principalId": principal_id,
                "resourceId": graph["id"],
                "appRoleId": role_ids[permission],
            }
            self._when_visible(partial(self._graph.post, path, body))
        for item in extra.values():
            self._graph.delete(f"{path}/{item}")

    def tenant_defaults(self) -> None:
        """テナントの既定の利用者の権限。グループ、アプリの登録、テナント、ブループリントを作らせない。

        ゲストも招待させない。
        """
        title = "テナントの既定の利用者の権限（作成できるものと、ゲストの招待）"
        current = self._graph.get(AUTHORIZATION_POLICY_PATH)
        found = tuple(differences(AUTHORIZATION_POLICY, current))
        self.result.add(Change(UPDATE if found else NONE, title, AUTHORIZATION_POLICY_PATH, found))
        if found and self._apply:
            self._graph.patch(AUTHORIZATION_POLICY_PATH, AUTHORIZATION_POLICY)

    def deleted_applications(self, platform: Platform) -> None:
        """チームのアプリの登録のうち、「削除済みの項目」に残ったものを、完全に消す。

        消したアプリの登録は、30 日間「削除済みの項目」に残り、その間は同じ名前で作れない。entra
        スタックは、作る前にそれを消すが、消せるのは、directory の ID が所有者のものだけ。基盤を
        全部消して作り直すと、ID は新しくなり、前の ID のものを消せずに、apply が 403 で止まる
        （実環境で確認）。

        だれが消したものかは、分けない。削除済みの項目は、所有者を読めない（いつも空で返る。実環境で
        確認）。なくなるのは、30 日の間は戻せることだけで、基盤は、戻す操作を使わない。
        """
        found = self._graph.list(
            DELETED_APPLICATIONS,
            **{
                "$filter": f"startswith(uniqueName,'{naming.application_prefix(platform)}')",
                "$select": "id,uniqueName",
            },
        )
        for item in found:
            path = f"/directory/deletedItems/{item['id']}"
            title = f"削除済みの項目に残った、アプリの登録 {item['uniqueName']}"
            self.result.add(Change(DELETE, title, path))
            if self._apply:
                self._graph.delete(path)

    def pending(self, title: str) -> None:
        """前のリソースがまだないので、中身を決められないもの。plan でだけ起こる。"""
        self.result.add(Change(PENDING, title, ""))

    def sign_in(self, platform: Platform, hostname: str | None) -> None:
        """ポータルのサインイン用のアプリ登録と、その使い始めに要るもの。

        - アプリ登録と、テナントの中での実体（エンタープライズ アプリケーション）
        - 種まきを実行した人への、基盤管理者のアプリロールの割り当て
        - サインインに要るアクセス許可への、テナント全体の同意。利用者が、最初のサインインで
          同意を求められないようにする（利用者の同意を禁じているテナントでも、サインインできる）
        """
        titles = (
            "ポータルのサインイン用のアプリ登録",
            "エンタープライズ アプリケーション（アプリ登録の、テナントの中での実体）",
            "種まきを実行した人への、基盤管理者のアプリロールの割り当て",
            "サインインに要るアクセス許可への、テナント全体の同意",
        )
        if hostname is None:
            for title in titles:
                self.pending(title)
            return

        app_path = f"/applications(uniqueName='{naming.portal(platform).registration_name}')"
        desired = registration(platform, hostname)
        application = self._graph.get_or_none(app_path)
        found = () if application is None else tuple(differences(desired, application))
        action = CREATE if application is None else UPDATE if found else NONE
        self.result.add(Change(action, titles[0], app_path, found))
        if action != NONE and self._apply:
            self._graph.upsert(app_path, desired)
            application = self._when_visible(lambda: self._graph.get(app_path))
        if application is None:
            for title in titles[1:]:
                self.pending(title)
            return
        self.result.portal_client_id = application["appId"]
        self.result.portal_hostname = hostname

        principal_path = f"/servicePrincipals(appId='{application['appId']}')"
        principal = self._graph.get_or_none(principal_path)
        self.result.add(Change(CREATE if principal is None else NONE, titles[1], principal_path))
        if principal is None and self._apply:
            # このタグがあると、Azure ポータルの「エンタープライズ アプリケーション」の一覧に出る。
            tags = {"tags": ["WindowsAzureActiveDirectoryIntegratedApp"]}
            self._when_visible(lambda: self._graph.upsert(principal_path, tags))
            principal = self._when_visible(lambda: self._graph.get(principal_path))
        if principal is None:
            for title in titles[2:]:
                self.pending(title)
            return

        me = self._graph.get("/me", **{"$select": "id"})["id"]
        assigned_path = f"/servicePrincipals/{principal['id']}/appRoleAssignedTo"
        assigned = any(
            item["principalId"] == me and item["appRoleId"] == ADMIN_ROLE_ID
            for item in self._when_visible(lambda: self._graph.list(assigned_path))
        )
        self.result.add(Change(NONE if assigned else CREATE, titles[2], assigned_path))
        if not assigned and self._apply:
            role = {"principalId": me, "resourceId": principal["id"], "appRoleId": ADMIN_ROLE_ID}
            self._when_visible(lambda: self._graph.post(assigned_path, role))

        graph_id = self._graph.get(
            f"/servicePrincipals(appId='{MICROSOFT_GRAPH_APP_ID}')", **{"$select": "id"}
        )["id"]
        grants = self._graph.list(
            "/oauth2PermissionGrants",
            **{
                "$filter": f"clientId eq '{principal['id']}' and resourceId eq '{graph_id}' "
                "and consentType eq 'AllPrincipals'"
            },
        )
        consent = {
            "clientId": principal["id"],
            "resourceId": graph_id,
            "consentType": "AllPrincipals",
            "scope": SIGN_IN_SCOPES,
        }
        if not grants:
            self.result.add(Change(CREATE, titles[3], "/oauth2PermissionGrants"))
            if self._apply:
                self._when_visible(lambda: self._graph.post("/oauth2PermissionGrants", consent))
            return
        wanted = set(SIGN_IN_SCOPES.split())
        held = set(str(grants[0].get("scope", "")).split())
        grant_path = f"/oauth2PermissionGrants/{grants[0]['id']}"
        found = (f"scope: {' '.join(sorted(wanted - held))} を足す",) if wanted - held else ()
        self.result.add(Change(UPDATE if found else NONE, titles[3], grant_path, found))
        if found and self._apply:
            self._graph.patch(grant_path, {"scope": " ".join(sorted(wanted | held))})


def run(
    platform: Platform,
    arm: ArmWriter,
    graph: GraphClient,
    *,
    apply: bool,
    billing_scope: str | None = None,
    report: Callable[[Change], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    """種まきを実行する。`apply` が False なら、読み取りだけで差分を返す。

    `billing_scope` は、払い出しで新しく作るサブスクリプションの請求先。省略すると、前に控えたもの
    （なければ、新しくは作れない）。`report` は、変更の 1 件ごとに呼ぶ。
    """
    seeder = Seeder(arm, graph, apply=apply, sleep=sleep)
    seeder.result.report = report
    control = naming.control_plane(platform)
    # 初めての種まき（常設部分がまだない）なら、何かを作る前に確かめる。
    if arm.get_or_none(control.resource_group_id, RESOURCE_GROUP_API) is None and (
        found := top_group_contents(platform, arm)
    ):
        raise TopGroupInUse(found)
    known_scope = billing_scope_of(platform, arm)
    billing_scope = billing_scope or known_scope

    for namespace in PROVIDERS:
        seeder.provider(control.subscription_id, namespace)

    # 請求先は、ロールを割り当てられた後に控える。先に控えると、割り当てられない請求先が残り、
    # 選び直しても、次の種まきが同じところで止まる。
    seeder.ensure(resource_group(platform, known_scope if apply else billing_scope))
    seeder.ensure(storage_account(platform))
    seeder.ensure(blob_service(platform))
    seeder.ensure(state_container(platform, "bootstrap"))
    seeder.ensure(state_protection_definition(platform))
    seeder.ensure(state_protection_assignment(platform))

    principal_ids: dict[str, str] = {}
    for name in IDENTITIES:
        current = seeder.ensure(identity(platform, name))
        if current is not None:
            principal_ids[name] = current["properties"]["principalId"]
            seeder.result.client_ids[name] = current["properties"]["clientId"]
        seeder.ensure(federated_credential(platform, name))
    portal = seeder.ensure(portal_identity(platform))
    if billing_scope:
        seeder.subscription_creator(platform, billing_scope, principal_ids.get("vending"))
        if apply and billing_scope != known_scope:
            seeder.ensure(resource_group(platform, billing_scope))

    for group in management_groups(platform):
        seeder.ensure(group)
    seeder.ensure(hierarchy_settings(platform))
    for namespace in GROUP_PROVIDERS:
        seeder.group_provider(naming.management_group_ids(platform)["root"], namespace)

    inside = seeder.inside(platform)
    for subscription_id in platform.subscriptions.values():
        seeder.place(platform, subscription_id, inside)
        seeder.remove_default_benchmark(subscription_id)

    for assignment in role_assignments(platform):
        if assignment.identity in principal_ids:
            seeder.ensure(role_assignment(assignment, principal_ids[assignment.identity]))
        else:
            role_name = roles.NAMES[assignment.role]
            seeder.pending(f"{assignment.identity} に {role_name}: {short_scope(assignment.scope)}")

    seeder.ensure(portal_resource_group(platform))
    seeder.ensure(portal_storage_account(platform))
    seeder.ensure(releases_container(platform))
    seeder.ensure(records_table(platform))
    seeder.ensure(portal_protection_assignment(platform))
    seeder.revive(portal_vault(platform), deleted_vault_path(platform), {"createMode": "recover"})
    seeder.ensure(portal_vault(platform))
    seeder.ensure(portal_signing_role(platform))
    seeder.ensure(portal_mail_role(platform))
    environment = seeder.ensure(portal_environment(platform))
    seeder.sign_in(platform, environment and portal_hostname(platform, environment))
    seeder.agents(platform)

    seeder.tenant_defaults()
    seeder.deleted_applications(platform)
    for name, permissions in GRAPH_PERMISSIONS.items():
        seeder.graph_permissions(name, principal_ids.get(name), permissions)
    seeder.graph_permissions(
        "ポータルの ID", portal and portal["properties"]["principalId"], PORTAL_GRAPH_PERMISSIONS
    )

    return seeder.result


def billing_scope_of(platform: Platform, arm: ArmClient) -> str | None:
    """控えてある請求先。なければ None（新しいサブスクリプションは作れない）。"""
    path = naming.control_plane(platform).resource_group_id
    group = arm.get_or_none(path, RESOURCE_GROUP_API)
    return ((group or {}).get("tags") or {}).get(BILLING_TAG)


def write_seed_file(config_dir: Path, platform: Platform, result: Result) -> bool:
    """パイプラインとポータルが使う ID とホスト名、常設部分の場所を書く。内容が変わったら True。"""
    path = config_dir / SEED_FILE
    region = platform.primary_region
    content = (
        f'{SEED_FILE_HEADER}\nplan_client_id: "{result.client_ids["plan"]}"\n'
        f'portal_client_id: "{result.portal_client_id}"\n'
        f'portal_hostname: "{result.portal_hostname}"\n'
        f'region: "{region.name}"\n'
        f'region_short_name: "{region.short_name}"\n'
    )
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8")
    return True
