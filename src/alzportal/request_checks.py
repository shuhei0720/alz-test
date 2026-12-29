"""申請を出す前の確かめ。フォームでは分からないところを、PR にする前に断る。

- 定義の前と後だけで分かるもの（変えられないところ、消してはいけないもの）は、`fixed`
- Azure と Entra ID のいまの様子と合うか（空き、使っている部品、相手と対象）は、`Prechecks`

ここで断らないと、PR の検査か、承認の後の適用で落ちる。直すところを、申請の画面で知らせるために、
先に確かめる。
"""

from __future__ import annotations

import ipaddress
import json
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from alzkit import dns, naming, roles
from alzkit.arm import ArmError
from alzkit.graph import GraphError
from alzportal import access, spokes
from alzportal.forms import Forms
from alzportal.i18n import t
from alzportal.records import REQUEST, Records
from alzportal.request_kinds import Kind
from alzportal.request_progress import Tracker
from alzportal.request_states import BY_KEY
from alzportal.targets import Targets

log = logging.getLogger("alzportal")

# 使う人のロールの ID（stacks/landing-zones の role_ids）。
_ROLE_IDS = {"owner": roles.OWNER, "contributor": roles.CONTRIBUTOR, "reader": roles.READER}
# Azure Bastion の SKU。後ろほど上。上げることはできるが、下げることはできない。
_BASTION_SKUS = ("Basic", "Standard", "Premium")


def fixed(
    kind: Kind, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """定義の前と後だけで分かる、申請では変えられないところ。"""
    # アプリの登録を消す申請は、ほかの検査（払い出しの使う人が、そのアプリを指しているなど）
    # より先に断る。申請では、どう直しても通らないので、その理由だけを知らせる。
    return _retired(kind, current) or (
        _removed_applications(kind, current, definition)
        + fixed_networks(current, definition)
        + fixed_services(current, definition)
    )


class Prechecks:
    def __init__(
        self,
        records: Records,
        forms: Forms,
        tracker: Tracker,
        *,
        room: Callable[[], Mapping[str, Mapping[str, Any]]],
        free: Callable[[], Mapping[str, list[str]]],
        deployed: Callable[[], bool],
        unknown: Callable[[list[str]], list[str]],
        landing_zones: Callable[[], Mapping[str, Mapping[str, Any]]],
        networks: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None],
        targets: Targets | None,
        clock: Callable[[], float],
    ) -> None:
        self._records = records
        self._forms = forms
        self._tracker = tracker
        self._room_of = room
        """リージョンごとの、払い出しに使える空き（addresses.py の `room`）。"""
        self._free_of = free
        """プールの範囲から、その中の空いている範囲（addresses.py の `free`）。"""
        self._deployed = deployed
        """基盤が、いまデプロイされているか。"""
        self._unknown = unknown
        """サインインの名前のうち、テナントにいない人（teams.py の `unknown`）。"""
        self._landing_zones = landing_zones
        """`main` にある払い出しの定義（directory.py の `definitions`）。"""
        self._networks = networks
        """払い出しの VNet の、Azure でのいまの様子（spokes.py の `virtual_network`）。"""
        self._targets = targets
        """申請に書いた相手と対象の、Azure と Entra ID でのいまの様子（targets.py）。"""
        self._clock = clock

    def problems(
        self,
        kind: Kind,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """Azure と Entra ID のいまの様子と、合わないところ。形が正しいと分かってから、確かめる。"""
        return (
            self._no_room(current, definition)
            + self._taken(current, definition)
            + self._in_use(current, definition)
            + self._strangers(current, definition)
            + self._zones_requested(kind, name, current, definition)
            + self._subnets(name, current, definition)
            + self._contended(kind, name, current, definition)
            + self._grantees(name, current, definition)
            + self._exemption_targets(name, current, definition)
            + self._platform_targets(kind, current, definition)
        )

    def room(self) -> Mapping[str, Mapping[str, Any]]:
        """リージョンごとの空き。読めなければ、分からないものとして進める（パイプラインが確かめる）。"""
        try:
            return self._room_of()
        except ArmError as error:
            log.warning("アドレスの空きを読めませんでした: %s", error)
            return {}

    def _no_room(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく払い出す VNet と、広げる VNet のうち、いまの空きに入らないもの。

        広げる分は、Azure が同じ場所で広げるか、元の大きさにそろった範囲を足す（実環境で確認）。
        空きの合計が足りて、元の大きさの空きが 1 つはあることを確かめる。
        """
        before = (current or {}).get("networks", {})
        wanted = {
            region: network
            for region, network in definition.get("networks", {}).items()
            if region not in before or network["size"] < before[region]["size"]
        }
        room = self.room() if wanted else {}
        problems = []
        for region, network in wanted.items():
            if region not in room:
                continue
            free = room[region]
            if region not in before:
                if free["largest"] is None or network["size"] < free["largest"]:
                    message = t(
                        f"空きが足りません。いま払い出せるのは、{largest(free)}",
                        f"Not enough free space. Available now: {largest(free)}",
                    )
                    problems.append({"location": f"/networks/{region}/size", "message": message})
                continue
            old = before[region]["size"]
            extra = 2 ** (32 - network["size"]) - 2 ** (32 - old)
            if free["largest"] is None or old < free["largest"] or free["available"] < extra:
                message = t(
                    f"広げる分の空きが足りません。足すアドレスは {extra:,} 個で、"
                    f"/{old} 以上の空きが要ります。いま払い出せるのは、{largest(free)}",
                    f"Not enough free space to expand. {extra:,} more addresses are needed, in "
                    f"free space of /{old} or larger. Available now: {largest(free)}",
                )
                problems.append({"location": f"/networks/{region}/size", "message": message})
        return problems

    def _taken(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく予約する範囲のうち、もう使われているもの（VNet か、ほかの予約に割り当て済み）。"""
        before = {item["name"]: item["prefix"] for item in (current or {}).get("reservations", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("reservations", []))
            if before.get(item["name"]) != item["prefix"]
        ]
        if not wanted:
            return []
        try:
            free = self._free_of()
        except ArmError as error:
            log.warning("アドレスの空きを読めませんでした: %s", error)
            return []
        spaces = {name: region["address_space"] for name, region in definition["regions"].items()}
        problems = []
        for index, item in wanted:
            found = naming.reservation_pool(item["prefix"], spaces)
            assert found is not None  # 設定の検証が、先に確かめている。
            pool = str(naming.pool_prefixes(spaces[found[0]])[found[1]])
            if pool not in free:
                # プールが、まだない（ネットワークをデプロイしていない）。パイプラインが確かめる。
                continue
            network = ipaddress.ip_network(item["prefix"])
            if not any(network.subnet_of(ipaddress.ip_network(prefix)) for prefix in free[pool]):
                message = t(
                    "この範囲は、もう使われています。"
                    "空いている範囲は、「IP アドレス」で確かめられます",
                    'This range is already in use. Free ranges are shown in "IP addresses"',
                )
                problems.append({"location": f"/reservations/{index}/prefix", "message": message})
        return problems

    def _contended(
        self,
        kind: Kind,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """ほかの払い出しの、進行中の申請と取り合うもの（同じサブスクリプション、アドレスの空き）。

        進行中の申請（承認を待っているものと、承認されて適用を待っているもの）は、まだ Azure に
        何も作っていない。1 件ずつなら入っても、合わせると入らないことがある。ほかの申請が
        使う分を先に取ったものとして、この申請が入るかを確かめる。
        """
        if kind.target != "landing_zone":
            return []
        others = self._pending(name)
        if not others:
            return []
        problems = []
        subscription = definition.get("subscription_id")
        if kind.new and subscription:
            for row in others:
                after = json.loads(row["After"]) or {}
                if not json.loads(row["Before"]) and after.get("subscription_id") == subscription:
                    message = t(
                        f"このサブスクリプションは、進行中の申請 {row['RowKey']}"
                        f"（{row['LandingZone']}）が使います。別のサブスクリプションにしてください",
                        f"This subscription is used by the request {row['RowKey']} in progress "
                        f"({row['LandingZone']}). Choose another subscription",
                    )
                    problems.append({"location": "/subscription_id", "message": message})
        mine = _demands(current, definition)
        room = self.room() if mine else {}
        for region, sizes in mine.items():
            if region not in room or "free" not in room[region]:
                continue
            free = [ipaddress.ip_network(prefix) for prefix in room[region]["free"]]
            numbers = []
            for row in others:
                theirs = _demands(json.loads(row["Before"]), json.loads(row["After"])).get(region)
                if not theirs:
                    continue
                numbers.append(row["RowKey"])
                # 入らない分は、その申請の適用が失敗する。取れるだけ取ったものとする。
                for size in sorted(theirs):
                    left = spokes.take(free, [size])
                    if left is not None:
                        free = left
            if numbers and not spokes.fits(free, sizes):
                message = t(
                    f"ほかの進行中の申請（{'、'.join(numbers)}）と合わせると、{region} の"
                    "空きが足りません。先の申請が終わってから、出し直してください",
                    f"Together with other requests in progress ({', '.join(numbers)}), there is "
                    f"not enough free space in {region}. Submit again after those requests finish",
                )
                problems.append({"location": f"/networks/{region}/size", "message": message})
        return problems

    def _pending(self, name: str) -> list[dict[str, Any]]:
        """ほかの払い出しへの、進行中の申請。出した順。

        承認されたものは、適用が終わったか（ポータルの記録か GitHub）で見分ける。分からなければ、
        進行中として数える（空きを、多めに見積もる）。
        """
        rows = []
        for row in self._records.rows(REQUEST):
            kind = BY_KEY.get(row["Kind"])
            if (
                kind is None
                or kind.target != "landing_zone"
                or kind.account
                or row.get("LandingZone") == name
                or not self._tracker.unfinished(row)
            ):
                continue
            rows.append(row)
        return sorted(rows, key=lambda row: row.get("At", ""))

    def _subnets(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """消すサブネットのうち、Azure で使われているもの。足すサブネットのうち、Azure に
        同じ名前のものがあるものと、VNet の空きに入らないもの。

        消すのは、中が空のときだけ受け付ける。読めなければ、確かめられないので、断る。足す分は、
        読めなければ、分からないものとして進める（パイプラインが確かめる）。VNet を同じ申請で
        広げるときは、空きが増えるので、空きに入るかは確かめない（設定の検証が、定義の上で確かめる）。
        """
        before = (current or {}).get("networks", {})
        problems = []
        for region, network in definition.get("networks", {}).items():
            if region not in before:
                continue
            had = {item["name"]: item["size"] for item in before[region].get("subnets", [])}
            wanted = {item["name"]: item["size"] for item in network.get("subnets", [])}
            gone = [subnet for subnet in had if subnet not in wanted]
            new = [subnet for subnet in wanted if subnet not in had]
            added = [wanted[subnet] for subnet in new]
            grows = network["size"] < before[region]["size"]
            if not gone and not added:
                continue
            location = f"/networks/{region}/subnets"
            try:
                found = self._networks(name, current or {}, region)
            except ArmError as error:
                log.warning("VNet を読めませんでした: %s", error)
                if gone:
                    message = t(
                        "いま、Azure の VNet を読めないので、消すサブネットが空かを"
                        "確かめられません。少し待ってから、出し直してください",
                        "The VNet in Azure cannot be read now, so it cannot be checked that the "
                        "subnets to remove are empty. Wait a little and submit again",
                    )
                    problems.append({"location": location, "message": message})
                continue
            if found is None:
                # まだ VNet がない（適用の前、基盤がないとき）。消すものも、場所を取るものもない。
                continue
            for subnet in gone:
                using = spokes.in_use(found, subnet)
                if using:
                    message = t(
                        f"サブネット {subnet} は、使われているので消せません（{using}）。"
                        "中のリソースを消すか移してから、出し直してください",
                        f"The subnet {subnet} is in use, so it cannot be removed ({using}). "
                        "Delete or move the resources in it, then submit again",
                    )
                    problems.append({"location": location, "message": message})
            # 利用者が Azure で作ったサブネットと同じ名前で足すと、適用が、そのサブネットを
            # 書き換えに行く。
            names = {item["name"].lower() for item in found["properties"].get("subnets", [])}
            for subnet in new:
                if subnet.lower() in names:
                    message = t(
                        f"サブネット {subnet} は、Azure の VNet に、もうあります"
                        "（利用者が作ったもの）。別の名前にしてください",
                        f"The subnet {subnet} already exists in the VNet in Azure "
                        "(made by a user). Choose another name",
                    )
                    problems.append({"location": location, "message": message})
            if added and not grows:
                free = spokes.free_space(found)
                if not spokes.fits(free, added):
                    room = spokes.largest(free)
                    left = (
                        t(f"いちばん大きい空きは /{room}", f"the largest free range is /{room}")
                        if room is not None
                        else t("空きはありません", "there is no free space")
                    )
                    sizes = "、".join(f"/{size}" for size in sorted(added))
                    message = t(
                        f"足すサブネット（{sizes}）が、VNet の空きに入りません（{left}。"
                        "利用者が作ったサブネットも、空きを使っています）。"
                        "サブネットを小さくするか、VNet を広げてください",
                        f"The subnets to add ({sizes.replace('、', ', ')}) do not fit in the "
                        f"free space of the VNet ({left}; subnets that users made also use the "
                        "space). Make the subnets smaller, or make the VNet larger",
                    )
                    problems.append({"location": location, "message": message})
        return problems

    def _strangers(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """新しく書いたチームの管理者のうち、テナントにいない人。いれば、plan が失敗する。"""
        before = set((current or {}).get("admins", []))
        wanted = [upn for upn in definition.get("admins", []) if upn not in before]
        unknown = set(self._unknown(wanted)) if wanted else set()
        return [
            {
                "location": f"/admins/{index}",
                "message": t(
                    "このサインインの名前の人は、テナントにいません",
                    "No one with this sign-in name is in the tenant",
                ),
            }
            for index, upn in enumerate(definition.get("admins", []))
            if upn in unknown
        ]

    def _zones_requested(
        self,
        kind: Kind,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
    ) -> list[dict[str, str]]:
        """新しく作るカスタムの Private DNS ゾーンのうち、ほかの払い出しのゾーンと重なるもの。

        ほかの払い出しの、`main` にある定義と、進行中の申請を見る。配布物の設定との重なりは、
        設定の検証（alzkit.validate）が確かめている。配布物は、`main` より遅れることがある。
        """
        before = list((current or {}).get("private_dns_zones", []))
        zones = list(definition.get("private_dns_zones", []))
        if all(zone in before for zone in zones):
            return []
        # ゾーンの名前から、(持ち主, 進行中の申請か)。
        taken: dict[str, tuple[str, bool]] = {}
        for owner, found in self._landing_zones().items():
            if owner != name and not found.get("removed"):
                for zone in found.get("private_dns_zones", []):
                    taken[zone] = (owner, False)
        for row in self._records.rows(REQUEST):
            kind_of = BY_KEY.get(row["Kind"])
            if (
                kind_of is None
                or kind_of.target != "landing_zone"
                or row["LandingZone"] == name
                # 適用に失敗した申請は、名前を押さえない（main に入った分は、上で数えている）。
                or not self._tracker.unfinished(row)
            ):
                continue
            was = set((json.loads(row["Before"]) or {}).get("private_dns_zones", []))
            for zone in (json.loads(row["After"]) or {}).get("private_dns_zones", []):
                if zone not in was:
                    taken.setdefault(zone, (row["LandingZone"], True))
        # 足すだけの申請では、位置は、フォームの中の位置（足す分だけの並び）。
        offset = len(before) if kind.append else 0
        problems = []
        for index, zone in enumerate(zones):
            clash = next((other for other in taken if dns.overlaps(zone, other)), None)
            if zone in before or clash is None:
                continue
            owner, asked = taken[clash]
            if asked:
                message = t(
                    f"{owner} の進行中の申請のゾーン {clash} と重なります",
                    f"Overlaps the zone {clash} in a request in progress for {owner}",
                )
            elif clash == zone:
                message = t(
                    f"{owner} に同じ名前のゾーンがあります",
                    f"{owner} already has a zone with the same name",
                )
            else:
                message = t(
                    f"{owner} のゾーン {clash} と重なります"
                    "（一方が他方の下にある名前は作れません）",
                    f"Overlaps the zone {clash} of {owner} (one zone name cannot be under the "
                    "other)",
                )
            problems.append(
                {"location": f"/private_dns_zones/{index - offset}", "message": message}
            )
        return problems

    def _in_use(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """デプロイ済みのリージョンのうち、短縮名かアドレス空間を変えようとしているものと、
        外すもの。

        ハブの名前と、払い出したアドレスが、これで決まっている。変えるのは、基盤を削除してから。
        外すのも、基盤を削除してから（ネットワークの管理の構成を消す順番を、1 回の apply
        では守れない。plan の検査も断る。DES-005 の 5 章）。リージョンを足すのは、
        デプロイ済みでもできる。
        """
        before = (current or {}).get("regions", {})
        after = definition.get("regions", {})
        changed = [
            name
            for name, region in before.items()
            if name in after
            and any(after[name][key] != region[key] for key in ("short_name", "address_space"))
        ]
        removed = [name for name in before if name not in after]
        if not (changed or removed) or not self._deployed():
            return []
        message = t(
            "デプロイ済みのリージョンの、短縮名とアドレス空間は、変えられません。"
            "変えるには、先に、基盤を削除してください",
            "The short name and address space of a deployed region cannot be changed. "
            "To change them, destroy the platform first",
        )
        gone = t(
            "デプロイ済みの基盤からは、リージョン {names} を外せません。外すには、先に、"
            "基盤を削除してください（リージョンを足すのは、デプロイ済みでもできます）",
            "Region {names} cannot be removed from the deployed platform. To remove it, destroy "
            "the platform first (regions can be added while the platform is deployed)",
        )
        return [
            *({"location": "/regions", "message": gone.format(names=name)} for name in removed),
            *({"location": f"/regions/{name}", "message": message} for name in changed),
        ]

    def _grantees(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """使う人のうち、新しく書いたもの。オブジェクト ID の相手が Entra ID にいて、書いた種類と
        合うか。サブスクリプションに、定義の外で付けた同じロールがないか（あると、Azure は同じ
        割り当てを 2 つ作れず、適用が落ちる）。"""
        if self._targets is None:
            return []
        before = {_grant(item) for item in (current or {}).get("access", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("access", []))
            if _grant(item) not in before
        ]
        if not wanted:
            return []
        problems = []
        ids = [item["principal_id"] for _, item in wanted if item.get("principal_id")]
        kinds = self._targets.kinds(ids) if ids else {}
        if kinds is None:
            log.warning("使う人の相手を、Entra ID から読めませんでした")
        for index, item in wanted:
            if not item.get("principal_id") or kinds is None:
                continue
            found = kinds.get(item["principal_id"].lower())
            if not found:
                problems.append(
                    {
                        "location": f"/access/{index}/principal_id",
                        "message": t(
                            "このオブジェクト ID は、Entra ID にありません"
                            "（消えた人やグループ、写し間違い）",
                            "This object ID is not in Entra ID (a deleted user or group, "
                            "or a copying mistake)",
                        ),
                    }
                )
            elif item.get("principal_type") and item["principal_type"] != found:
                problems.append(
                    {
                        "location": f"/access/{index}/principal_type",
                        "message": t(
                            f"このオブジェクト ID は、{_principal_kinds()[found]}です",
                            f"This object ID is a {_principal_kinds()[found]}",
                        ),
                    }
                )
        return problems + self._granted_elsewhere(name, current, definition, wanted)

    def _granted_elsewhere(
        self,
        name: str,
        current: Mapping[str, Any] | None,
        definition: Mapping[str, Any],
        wanted: list[tuple[int, Mapping[str, Any]]],
    ) -> list[dict[str, str]]:
        assert self._targets is not None
        subscription = self._targets.subscription(name, definition)
        if not subscription:
            return []
        # 払い出しのスタックが作った割り当て（いまの定義と、この申請の定義から決まる名前）は、除く。
        ours = {
            access.assignment_name(name, item)
            for source in (current or {}, definition)
            for item in source.get("access", [])
        }
        try:
            granted = [
                row for row in self._targets.granted(subscription) if row["name"] not in ours
            ]
        except ArmError as error:
            log.warning("サブスクリプションのロールの割り当てを読めませんでした: %s", error)
            return []
        problems = []
        for index, item in wanted:
            try:
                principal = self._principal_of(item)
            except GraphError as error:
                log.warning("使う人の相手を、Entra ID から読めませんでした: %s", error)
                continue
            role = _ROLE_IDS[item["role"]]
            if any(row["principal_id"] == principal and row["role_id"] == role for row in granted):
                problems.append(
                    {
                        "location": f"/access/{index}",
                        "message": t(
                            "この相手には、このサブスクリプションで、同じロールがもう付いています"
                            "（払い出しの定義の外で付けたもの）。先に、その割り当てを外してください"
                            "（「権限の台帳」で確かめられます）",
                            "This principal already has the same role on this subscription "
                            "(assigned outside the landing zone definition). Remove that "
                            'assignment first (shown in "Access ledger")',
                        ),
                    }
                )
        return problems

    def _principal_of(self, item: Mapping[str, Any]) -> str:
        """使う人の相手のオブジェクト ID（小文字）。チームとアプリがまだないときは空文字。"""
        assert self._targets is not None
        if item.get("team"):
            return self._targets.team_principal(item["team"])
        if item.get("application"):
            return self._targets.application_principal(item["application"])
        return str(item["principal_id"]).lower()

    def _exemption_targets(
        self, name: str, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """適用除外のうち、新しく書いたものと変えたもの。期限が過ぎていないか、MCSB のポリシーが
        MCSB にあるか。基盤があるときは、対象の割り当てと、その中のポリシー、範囲のリソース
        グループとリソースがあるか（ないと、plan か適用が落ちる。基盤がないあいだは、適用除外を
        作らない）。"""
        before = {item["name"]: item for item in (current or {}).get("exemptions", [])}
        wanted = [
            (index, item)
            for index, item in enumerate(definition.get("exemptions", []))
            if before.get(item["name"]) != item
        ]
        if not wanted:
            return []
        today = datetime.fromtimestamp(self._clock(), UTC).date().isoformat()
        problems = [
            {
                "location": f"/exemptions/{index}/expires",
                "message": t(
                    "過ぎた日付です。今日（協定世界時）より後の日付にするか、書かないでください",
                    "This date has passed. Write a date after today (UTC), or leave it out",
                ),
            }
            for index, item in wanted
            if item.get("expires") and item["expires"] < today
        ]
        problems += self._outside_benchmark(
            [(f"/exemptions/{index}/mcsb", item.get("mcsb", [])) for index, item in wanted]
        )
        if self._targets is None or not self._deployed():
            return problems
        subscription = self._targets.subscription(name, definition)
        for index, item in wanted:
            pointer = f"/exemptions/{index}"
            try:
                problems += self._exempted_assignment(pointer, item)
                problems += self._exempted_scope(pointer, item, subscription)
            except ArmError as error:
                log.warning("適用除外の対象を読めませんでした: %s", error)
        return problems

    def _exempted_assignment(self, pointer: str, item: Mapping[str, Any]) -> list[dict[str, str]]:
        assert self._targets is not None
        if "assignment" not in item:
            return []
        found = self._targets.assignment(item["assignment"])
        if found is None:
            return [{"location": f"{pointer}/assignment", "message": _no_assignment()}]
        if not item.get("policies"):
            return []
        references = self._targets.references(found)
        if references is None:
            message = t(
                "この割り当ては、ポリシー 1 つだけです。対象のポリシーは書かないでください"
                "（割り当ての全体を除外します）",
                "This assignment has only one policy. Leave the policies out "
                "(the whole assignment is exempted)",
            )
            return [{"location": f"{pointer}/policies", "message": message}]
        return [
            {
                "location": f"{pointer}/policies/{index}",
                "message": t(
                    "この割り当てのイニシアティブに、この参照 ID のポリシーはありません",
                    "The initiative of this assignment has no policy with this reference ID",
                ),
            }
            for index, reference in enumerate(item["policies"])
            if reference not in references
        ]

    def _exempted_scope(
        self, pointer: str, item: Mapping[str, Any], subscription: str
    ) -> list[dict[str, str]]:
        assert self._targets is not None
        group = item.get("resource_group")
        if not group:
            return []
        if not subscription:
            message = t(
                "サブスクリプションが、まだありません。払い出しが終わってから、リソースグループを"
                "作って、申請してください",
                "The subscription does not exist yet. After the landing zone is vended, create "
                "the resource group, then submit",
            )
            return [{"location": f"{pointer}/resource_group", "message": message}]
        if not self._targets.resource_group(subscription, group):
            message = t(
                "このリソースグループは、サブスクリプションにありません。先に作ってください",
                "This resource group is not in the subscription. Create it first",
            )
            return [{"location": f"{pointer}/resource_group", "message": message}]
        if item.get("resource") and not self._targets.resource(
            subscription, group, item["resource"]
        ):
            message = t(
                "このリソースは、リソースグループにありません。先に作ってください",
                "This resource is not in the resource group. Create it first",
            )
            return [{"location": f"{pointer}/resource", "message": message}]
        return []

    def _outside_benchmark(self, wanted: list[tuple[str, list[str]]]) -> list[dict[str, str]]:
        """MCSB のポリシー（定義の名前の GUID）のうち、MCSB のどの版にもないもの。"""
        if self._targets is None or not any(guids for _, guids in wanted):
            return []
        try:
            benchmark = self._targets.benchmark()
        except ArmError as error:
            log.warning("MCSB のイニシアティブを読めませんでした: %s", error)
            return []
        if not benchmark:
            return []
        return [
            {
                "location": f"{pointer}/{index}",
                "message": t(
                    "MCSB（v1、v2）にないポリシーです。推奨事項の画面の、ポリシーの定義の名前を"
                    "写してください",
                    "This policy is not in MCSB (v1, v2). Copy the policy definition name shown "
                    "on the recommendations page",
                ),
            }
            for pointer, guids in wanted
            for index, guid in enumerate(guids)
            if guid.lower() not in benchmark
        ]

    def _platform_targets(
        self, kind: Kind, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """基盤の設定のうち、Azure のいまの様子と合わないもの。

        - 基盤全体の MCSB の除外（benchmark）: ポリシーが MCSB にあるか
        - 定期通知の重要なポリシー（settings）: 割り当てが基盤にあるか（基盤があるとき）
        - 部品の切り替え（toggles）: デプロイ済みの Azure Bastion の SKU を下げていないか
        """
        if kind.key == "benchmark":
            before = {
                item["name"]: item for item in (current or {}).get("benchmark_exemptions", [])
            }
            return self._outside_benchmark(
                [
                    (f"/benchmark_exemptions/{index}/policies", item["policies"])
                    for index, item in enumerate(definition.get("benchmark_exemptions", []))
                    if before.get(item["name"]) != item
                ]
            )
        if kind.key == "settings":
            return self._notified(current, definition)
        if kind.key == "toggles":
            return self._bastion_downgraded(current, definition)
        return []

    def _notified(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """定期通知の重要なポリシーのうち、新しく書いた割り当てが、基盤にあるか。"""
        if self._targets is None or not self._deployed():
            return []
        before = set((current or {}).get("notifications", {}).get("policies", []))
        problems = []
        for index, reference in enumerate(definition.get("notifications", {}).get("policies", [])):
            if reference in before:
                continue
            try:
                found = self._targets.assignment(reference)
            except ArmError as error:
                log.warning("ポリシーの割り当てを読めませんでした: %s", error)
                continue
            if found is None:
                problems.append(
                    {"location": f"/notifications/policies/{index}", "message": _no_assignment()}
                )
        return problems

    def _bastion_downgraded(
        self, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        """デプロイ済みの Azure Bastion の SKU を下げる変更。Azure が受け付けず、適用が落ちる。"""
        if not current or not self._deployed():
            return []
        before = self._forms.effective(current)
        after = self._forms.effective(definition)
        if not (before["bastion"] and after["bastion"]):
            return []
        if _BASTION_SKUS.index(after["bastion_sku"]) >= _BASTION_SKUS.index(before["bastion_sku"]):
            return []
        message = t(
            f"デプロイ済みの Azure Bastion の SKU は、下げられません（いまは "
            f"{before['bastion_sku']}。Azure の制約）。下げるには、bastion を無効にして"
            "適用してから、有効にして SKU を選んでください",
            f"The SKU of the deployed Azure Bastion cannot be lowered (it is "
            f"{before['bastion_sku']} now; an Azure limitation). To lower it, disable bastion "
            "and apply, then enable it and choose the SKU",
        )
        return [{"location": "/toggles/bastion_sku", "message": message}]


def _demands(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any] | None
) -> dict[str, list[int]]:
    """この変更が、リージョンごとに、払い出し用のプールから新しく取る範囲（プレフィックス長）。

    新しい VNet は、その大きさの範囲を 1 つ。広げる VNet は、元の大きさにそろった範囲を、
    足す分だけ（Azure は、同じ場所で広げるか、元の大きさの範囲を足す）。
    """
    before = (current or {}).get("networks", {})
    demands: dict[str, list[int]] = {}
    for region, network in (definition or {}).get("networks", {}).items():
        size = network["size"]
        if region not in before:
            demands[region] = [size]
        elif size < before[region]["size"]:
            old = before[region]["size"]
            demands[region] = [old] * (2 ** (old - size) - 1)
    return demands


def _grant(item: Mapping[str, Any]) -> tuple[str, str, str]:
    """使う人の 1 項目を比べる形（相手、ロール、相手の種類）。"""
    return access.grantee(item), item["role"], item.get("principal_type", "")


def _principal_kinds() -> dict[str, str]:
    return {
        "User": t("ユーザー", "user"),
        "Group": t("グループ", "group"),
        "ServicePrincipal": t("サービスプリンシパル", "service principal"),
    }


def _no_assignment() -> str:
    return t(
        "この割り当ては、基盤にありません。ポータルの準拠の画面に出る、割り当ての名前を"
        "写してください",
        "This assignment is not in the platform. Copy the assignment name shown on the "
        "compliance page of the portal",
    )


def _retired(kind: Kind, current: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """取り消した払い出しと、廃止した払い出しへの申請。

    取り消した払い出しは、作ったものを消してある。申請しても、何も作られない。廃止した払い出しは、
    廃止用の管理グループにあり、新しいリソースを作れない。受け付けるのは、廃止を戻す申請だけ。
    """
    if kind.target != "landing_zone" or not current:
        return []
    if current.get("removed", False):
        message = t(
            "この払い出しは、取り消してあるので、申請できません。"
            "使い直すときは、基盤管理者に問い合わせてください",
            "This landing zone has been cancelled, so no request can be made for it. "
            "To use it again, ask a platform administrator",
        )
        return [{"location": "", "message": message}]
    if current.get("decommissioned", False) and kind.key != "retire":
        message = t(
            "この払い出しは、廃止してあるので、この申請はできません。"
            "使い直すときは、先に、「サブスクリプションの廃止」の申請で、廃止を戻してください",
            "This landing zone has been decommissioned, so this request cannot be made. "
            "To use it again, first undo it with a Subscription decommissioning request",
        )
        return [{"location": "", "message": message}]
    return []


def _removed_applications(
    kind: Kind, current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """いまあるアプリの登録を、消す（名前を変える）申請。

    消すと、アプリケーション ID が戻らない。plan の検査も、許可がなければ止める
    （config/destroy-allowlist.yaml。申請では書けない）。
    """
    if not kind.team or "applications" not in kind.fields:
        return []
    kept = {item["name"] for item in definition.get("applications", [])}
    gone = [
        item["name"] for item in (current or {}).get("applications", []) if item["name"] not in kept
    ]
    if not gone:
        return []
    message = t(
        f"アプリの登録（{'、'.join(gone)}）は、申請では消せません（名前も変えられません）。"
        "消すと、アプリケーション ID が戻らないので、基盤管理者に問い合わせてください",
        f"App registrations ({', '.join(gone)}) cannot be deleted or renamed with a request. "
        "A deleted application ID cannot be restored, so ask a platform administrator",
    )
    return [{"location": "/applications", "message": message}]


def fixed_networks(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """払い出した VNet を外す申請、狭める申請、AI ワークロード用かを変える申請と、
    払い出したサブネットの大きさを変える申請。

    VNet は、IPAM の割り当ての個数を増やして広げられる（Azure が同じ場所で広げるか、範囲を足す）。
    狭めると、使っている範囲を返すことになるので、できない。AI ワークロード用かは、DNS の向きと
    基盤が作るサブネットが変わるので、払い出した後は変えない。VNet を外すと、中のリソースごと
    消える（plan の検査も、削除の許可がなければ止める）ので、基盤管理者に頼んでもらう。
    サブネットの大きさは、作った後は Azure で変わらない（作った後は利用者に任せている）。
    """
    before = (current or {}).get("networks", {})
    problems = []
    gone = [region for region in before if region not in definition.get("networks", {})]
    if gone:
        problems.append(
            {
                "location": "/networks",
                "message": t(
                    f"払い出した VNet（{'、'.join(gone)}）は、申請では外せません。"
                    "中のリソースを片付けてから、基盤管理者に、VNet の返却を頼んでください",
                    f"Vended VNets ({', '.join(gone)}) cannot be removed with a request. "
                    "Clean up the resources in them, then ask a platform administrator to take "
                    "the VNet back",
                ),
            }
        )
    for region, network in definition.get("networks", {}).items():
        if region not in before:
            continue
        if network["size"] > before[region]["size"]:
            problems.append(
                {
                    "location": f"/networks/{region}/size",
                    "message": t(
                        "払い出した VNet は、狭められません"
                        f"（いまは /{before[region]['size']}。広げるときは、数を小さくする）",
                        f"A vended VNet cannot be made smaller (it is /{before[region]['size']} "
                        "now; to make it larger, use a smaller number)",
                    ),
                }
            )
        if network.get("ai", False) != before[region].get("ai", False):
            problems.append(
                {"location": f"/networks/{region}/ai", "message": _kind_is_fixed(region, before)}
            )
        sizes = {item["name"]: item["size"] for item in before[region].get("subnets", [])}
        for index, subnet in enumerate(network.get("subnets", [])):
            old = sizes.get(subnet["name"])
            if old is not None and subnet["size"] != old:
                problems.append(
                    {
                        "location": f"/networks/{region}/subnets/{index}/size",
                        "message": t(
                            f"払い出したサブネットの大きさは、変えられません（いまは /{old}）。"
                            "大きいサブネットが要るときは、サブネットを足してください",
                            f"The size of a vended subnet cannot be changed (it is /{old} now). "
                            "If you need a larger subnet, add a subnet",
                        ),
                    }
                )
    return problems


def fixed_services(
    current: Mapping[str, Any] | None, definition: Mapping[str, Any]
) -> list[dict[str, str]]:
    """サービスの一式を外す申請、会社で共有するものと専用のものを入れ替える申請と、
    チームのデータの場所をなくす申請。

    外すと、中のデータが消える（plan の検査も、削除の許可がなければ止める）。
    入れ替えると、使っているチームの場所が、いったん全部消える。
    """
    problems = []
    names = {
        "ai": (
            t("AI の一式", "The AI services"),
            t("会話、ファイル、索引", "Conversations, files and indexes"),
        ),
        "data": (
            t("データの一式", "The data services"),
            t("ためたデータとレポート", "Stored data and reports"),
        ),
        "databricks": (
            t("Databricks の一式", "The Databricks service"),
            t("ためたデータとノートブック", "Stored data and notebooks"),
        ),
    }
    before = (current or {}).get("services", {})
    after = definition.get("services", {})
    for service, (name, contents) in names.items():
        if service not in before:
            continue
        if service not in after:
            problems.append(
                {
                    "location": f"/services/{service}",
                    "message": t(
                        f"{name}は、申請では外せません。{contents}も消えるので、"
                        "中身を片付けてから、基盤管理者に頼んでください",
                        f"{name} cannot be removed with a request. {contents} would be deleted "
                        "too, so clean them up, then ask a platform administrator",
                    ),
                }
            )
        elif after[service].get("shared", False) != before[service].get("shared", False):
            problems.append(
                {
                    "location": f"/services/{service}/shared",
                    "message": t(
                        "共有のものと専用のものは、作った後は入れ替えられません"
                        "（使っているチームの場所が消えるため）。新しい払い出しに作ってください",
                        "A shared one and a dedicated one cannot be switched after creation (the "
                        "places of the teams that use it would be deleted). Create it in a new "
                        "landing zone",
                    ),
                }
            )
    places = {
        "data": (
            t("チームのデータの場所", "The data workspace of a team"),
            t("データとレポート", "The data and reports"),
        ),
        "databricks": (
            t("チームの Databricks の場所", "The Databricks place of a team"),
            t("データ", "The data"),
        ),
    }
    for service, (place, contents) in places.items():
        kept = {user["team"] for user in after.get(service, {}).get("users", [])}
        gone = [
            user["team"]
            for user in before.get(service, {}).get("users", [])
            if user["team"] not in kept
        ]
        stopped = bool((current or {}).get(service)) and not definition.get(service)
        if stopped or (gone and not problems):
            problems.append(
                {
                    "location": f"/{service}" if stopped else f"/services/{service}/users",
                    "message": t(
                        f"{place}は、申請ではなくせません。中の{contents}が消えるので、"
                        "中身を片付けてから、基盤管理者に頼んでください",
                        f"{place} cannot be removed with a request. {contents} in it would be "
                        "deleted, so clean it up, then ask a platform administrator",
                    ),
                }
            )
    return problems


def _kind_is_fixed(region: str, before: Mapping[str, Any]) -> str:
    """払い出した VNet の種別を変えようとしたときに、何を直せばよいかを知らせる。"""
    if before[region].get("ai", False):
        return t(
            f"{region} の VNet は、AI ワークロード用として払い出してあり、"
            "普通の VNet には戻せません。「AI ワークロード用」のチェックを入れたままにしてください",
            f"The VNet in {region} is already vended for AI workloads and cannot be turned back "
            "into a regular VNet. Keep 'For AI workloads' checked",
        )
    others = [name for name, network in before.items() if network.get("ai", False)]
    if others:
        where = t(
            f"この払い出しでは、{'、'.join(others)} の VNet が AI ワークロード用です。"
            "そちらを使うか、",
            f"In this landing zone, the VNet in {', '.join(others)} is for AI workloads. "
            "Use it, or ",
        )
    else:
        where = t(
            "AI ワークロード用の VNet が要るときは、まだ VNet のないリージョンに足すか、",
            "If you need a VNet for AI workloads, add one in a region without a VNet, or ",
        )
    return t(
        f"{region} の VNet は、普通の VNet として払い出してあり、"
        "AI ワークロード用には変えられません。"
        f"「AI ワークロード用」のチェックを外してください。{where}新しい払い出しを申請してください",
        f"The VNet in {region} is already vended as a regular VNet and cannot be changed into one "
        f"for AI workloads. Clear 'For AI workloads'. {where}request a new landing zone",
    )


def largest(room: Mapping[str, Any]) -> str:
    """いちばん大きい空きを、人が読める形にする。"""
    largest = room["largest"]
    if largest is None:
        return t("ありません（空きがない）", "none (no free space)")
    return t(
        f"/{largest}（アドレス {2 ** (32 - largest):,} 個）まで",
        f"up to /{largest} ({2 ** (32 - largest):,} addresses)",
    )
