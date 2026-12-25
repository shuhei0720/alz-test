"""サブスクリプションと、だれがどれを使えるか。

ポータルのマネージド ID で Azure を読む。ポータルは、権限の台帳を持たない。
Azure でロールを外せば、ポータルでも見えなくなる。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from alzkit import naming, roles
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzportal.auth import Principal
from alzportal.cache import TtlCache
from alzportal.i18n import t

log = logging.getLogger(__name__)

ROLE_ASSIGNMENT_API = "2022-04-01"

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
SUBSCRIPTIONS_QUERY = """// alzportal:subscriptions
resourcecontainers
| where type == 'microsoft.resources/subscriptions'
| project id = subscriptionId, name, state = tostring(properties.state),
          groups = properties.managementGroupAncestorsChain,
          landing_zone = tostring(tags.landing_zone)
| order by name asc"""

GROUPS_QUERY = """// alzportal:management-groups
resourcecontainers
| where type == 'microsoft.management/managementgroups'
| project name, display_name = tostring(properties.displayName),
          parent = tostring(properties.details.parent.name)"""

# 権限の強さ。大きいほど強い。
READER = "reader"
CONTRIBUTOR = "contributor"
OWNER = "owner"
ADMIN = "admin"
_RANK = {READER: 1, CONTRIBUTOR: 2, OWNER: 3, ADMIN: 4}
_LEVEL_BY_ROLE = {roles.OWNER: OWNER, roles.CONTRIBUTOR: CONTRIBUTOR}


class _PlatformLabels(Mapping[str, str]):
    """基盤用のサブスクリプションの、役割ごとの呼び名。読むたびに、いまの言語のものを返す。"""

    def _texts(self) -> dict[str, str]:
        return {
            "management": t("管理用", "Management"),
            "connectivity": t("接続用", "Connectivity"),
            "security": t("セキュリティ用", "Security"),
            "identity": t("ID 用", "Identity"),
        }

    def __getitem__(self, role: str) -> str:
        return self._texts()[role]

    def __iter__(self) -> Iterator[str]:
        return iter(self._texts())

    def __len__(self) -> int:
        return len(self._texts())


PLATFORM_LABELS: Mapping[str, str] = _PlatformLabels()
"""基盤用のサブスクリプションの、役割（platform.yaml の subscriptions のキー）から呼び名。"""

LandingZones = Callable[[], Mapping[str, Mapping[str, Any]]]
"""払い出しの定義（config/landing-zones/）を返す関数。キーは払い出しの名前。"""


@dataclass(frozen=True)
class Subscription:
    id: str
    name: str
    """Azure での名前。"""
    display_name: str
    """ポータルでの呼び名。払い出しは定義の表示名、基盤用は役割。ほかは Azure での名前。"""
    kind: str
    """platform（基盤用）、landing-zone（払い出したもの）、other（定義のないもの）。"""
    landing_zone: str
    """払い出しの名前（定義のファイル名）。払い出したものでなければ空文字。"""
    management_group: str
    """直上の管理グループの表示名。"""
    state: str
    group_id: str = ""
    """直上の管理グループの ID。"""
    level: str = ""
    """見ている人の権限。reader、contributor、owner、admin（基盤管理者）。"""

    @property
    def can_request(self) -> bool:
        """このサブスクリプションについて、申請できるか。"""
        return _RANK.get(self.level, 0) >= _RANK[CONTRIBUTOR]


class Directory:
    def __init__(
        self,
        platform: Platform,
        arm: ArmClient,
        landing_zones: LandingZones,
        *,
        remember: float = 15,
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._landing_zones = landing_zones
        self._root = naming.management_group_ids(platform)["root"]
        # 構成図が、デプロイと削除の進み具合を追えるよう、短くしている。
        self._shared = TtlCache(remember)
        self._levels = TtlCache(300)
        self.was_deployed = False
        """最後に Azure から読めたときに、基盤があったか（読めない間の、枠の表示に使う）。"""

    def forget(self) -> None:
        """覚えている読み取り結果を捨てる。"""
        self._shared.clear()
        self._levels.clear()

    def groups(self) -> list[dict[str, str]]:
        """最上位の管理グループと、その下にある管理グループ。名前（ID）、表示名、親の名前。"""

        def load() -> list[dict[str, str]]:
            return self._arm.graph(GROUPS_QUERY, management_groups=[self._root])

        return self._shared.get("groups", load)

    def definitions(self) -> Mapping[str, Mapping[str, Any]]:
        """払い出しの定義（`main` の config/landing-zones/）。キーは払い出しの名前。"""
        return self._landing_zones()

    def graph(self, query: str) -> list[dict[str, Any]]:
        """最上位の管理グループの下を、Resource Graph で検索する。結果は、少しの間覚えておく。"""
        return self._shared.get(
            query, lambda: self._arm.graph(query, management_groups=[self._root])
        )

    def deployed(self) -> bool:
        """基盤があるか。最上位の管理グループの下に、階層があるかで決める。"""
        self.was_deployed = any(group["name"] != self._root for group in self.groups())
        return self.was_deployed

    def all(self) -> list[Subscription]:
        """最上位の管理グループの下にある、すべてのサブスクリプション。"""

        def load() -> tuple[list[dict[str, Any]], Mapping[str, Mapping[str, Any]]]:
            rows = self._arm.graph(SUBSCRIPTIONS_QUERY, management_groups=[self._root])
            return rows, self._landing_zones()

        # 覚えておくのは、読んだものだけ。呼び名（基盤用の役割）は、見る人の言語で付ける。
        rows, definitions = self._shared.get("subscriptions", load)
        return [self._describe(row, definitions) for row in rows]

    def visible_to(self, principal: Principal) -> list[Subscription]:
        """この人が見られるサブスクリプション。権限の強さを付けて返す。"""
        subscriptions = self.all()
        if principal.admin:
            return [replace(subscription, level=ADMIN) for subscription in subscriptions]
        if not subscriptions:
            return []

        def load() -> dict[str, str]:
            with ThreadPoolExecutor(max_workers=8) as pool:
                levels = pool.map(
                    lambda subscription: self._level(principal.object_id, subscription.id),
                    subscriptions,
                )
                return dict(zip((s.id for s in subscriptions), levels, strict=True))

        levels: dict[str, str] = self._levels.get(principal.object_id, load)
        return [
            replace(subscription, level=levels[subscription.id])
            for subscription in subscriptions
            if levels.get(subscription.id)
        ]

    def find(self, principal: Principal, subscription_id: str) -> Subscription | None:
        """この人が見られるサブスクリプションのうち、ID が一致するもの。見られなければ None。"""
        for subscription in self.visible_to(principal):
            if subscription.id == subscription_id.lower():
                return subscription
        return None

    def _describe(
        self, row: Mapping[str, Any], definitions: Mapping[str, Mapping[str, Any]]
    ) -> Subscription:
        """Azure のサブスクリプションに、設定から呼び名を付ける。"""
        platform = self._platform
        kind, display_name, landing_zone = "other", row["name"], ""
        for role, subscription_id in platform.subscriptions.items():
            if subscription_id == row["id"]:
                kind, display_name = "platform", PLATFORM_LABELS.get(role, role)
        for name, definition in definitions.items():
            # 既存のサブスクリプションを使う払い出しは ID で見分ける。新しく作ったものは、
            # 払い出しのスタックが付けるタグ（landing_zone）で見分ける（名前は、所有者が
            # 変えられる）。タグを付ける前のものは、作った時の名前で見分ける。
            created_name = naming.landing_zone_subscription_name(platform, name)
            if (
                definition.get("subscription_id", "") == row["id"]
                or row.get("landing_zone") == name
                or row["name"] == created_name
            ):
                kind, display_name, landing_zone = "landing-zone", definition["display_name"], name
        return Subscription(
            id=row["id"],
            name=row["name"],
            display_name=display_name,
            kind=kind,
            landing_zone=landing_zone,
            management_group=(row.get("groups") or [{}])[0].get("displayName", ""),
            state=row.get("state", ""),
            group_id=(row.get("groups") or [{}])[0].get("name", ""),
        )

    def _level(self, object_id: str, subscription_id: str) -> str:
        """このサブスクリプションでの、この人の最も強い権限。なければ空文字。

        `assignedTo` は、所属するグループへの割り当てと、上位の管理グループからの継承も返す。
        リソースグループやリソースだけへの割り当ては数えない。サブスクリプション全体の費用や
        準拠の状態を見せる根拠にならないため。

        割り当てを読むのを断られたサブスクリプションは、見えないものとして扱う。作ったばかりの
        サブスクリプションは、ポータルの ID の権限が効くまで、読めないことがある。
        そこで失敗にすると、1 つ払い出すたびに、基盤管理者ではない全員の画面が、読めなくなる。
        """
        scope = f"/subscriptions/{subscription_id}"
        best = ""
        try:
            assignments = list(
                self._arm.list(
                    f"{scope}/providers/Microsoft.Authorization/roleAssignments",
                    ROLE_ASSIGNMENT_API,
                    **{"$filter": f"assignedTo('{object_id}')"},
                )
            )
        except ArmError as error:
            if error.status_code not in (401, 403, 404):
                raise
            log.warning("権限を読めなかった（%s）: %s", subscription_id, error)
            return best
        for assignment in assignments:
            properties = assignment["properties"]
            if "/resourcegroups/" in properties["scope"].lower():
                continue
            role = properties["roleDefinitionId"].rsplit("/", 1)[-1].lower()
            level = _LEVEL_BY_ROLE.get(role, READER)
            if _RANK[level] > _RANK.get(best, 0):
                best = level
        return best
