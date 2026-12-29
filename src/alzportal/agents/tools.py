"""エージェントが呼ぶ、ポータルの関数（ツール）。

ポータルの画面に出ている情報（申請と進み具合、お知らせ、払い出しの定義、台帳、
IP アドレスの割り当て、基盤の設定、費用、セキュリティ、準拠、推奨事項、文書）を、
画面を作る関数をそのまま使って返す（FR-AGT-14）。質問した人の権限で読む（FR-AGT-04、05）。利用者は、自分が見られるサブスクリプションと、
自分の申請だけを読める。ログの検索、パイプラインの実行、操作の記録、基盤の設定、基盤全体の推奨事項は、基盤管理者だけ。
エージェントの定義にも、基盤管理者の調査にしか入れていないが、ここでも確かめる（指示文やツールの組に
頼らない）。どれも読むだけで、推奨の構成を相談の記録に残すほかは、何も変えない。

結果は JSON の文字列で返す。長すぎるものは切り詰める（トークンの使い過ぎを防ぐ）。

関数の説明と、ここで書く結果の文（断る理由、仮の値の指摘など）は、モデルへの文なので、指示文と同じ
日本語で書く（ADR-0048。答える言語は、質問ごとに伝える）。画面を作る関数が返すもの（文書、状態の
説明など）は、質問した人の画面の言語になる。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from alzkit import config, naming
from alzkit.arm import ArmClient, ArmError
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal import i18n
from alzportal.addresses import Addresses
from alzportal.auth import Principal
from alzportal.costs import Costs
from alzportal.directory import Directory, Subscription
from alzportal.documents import Library
from alzportal.github import INSTALLED, GitHubApp, GitHubError
from alzportal.ledger import Ledger
from alzportal.notices import Notices
from alzportal.pipeline import Pipeline
from alzportal.posture import Posture
from alzportal.prices import Prices, Unsupported
from alzportal.records import Records
from alzportal.request_kinds import KINDS
from alzportal.requests import Requests

LIMIT = 40_000
"""1 回の結果の文字数の上限。"""
DOC_CHARS = 6_000
"""read_doc が 1 回に返す文書の文字数。長い文書は、目次を返し、節ごとに読ませる。"""
DOC_HITS = 5
"""search_docs が返す文書の数。"""
HEADING = re.compile(r"(#{1,6}) +(.+)")
LOG_ROWS = 200
TIMESPAN = re.compile(r"P(?:(\d+)D|T(\d+)H)")
MAX_LOG_DAYS = 31
SUBNET_NAME = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")
PLACEHOLDER = re.compile(
    r"(?i)(tbd|tba|todo|n/?a|stub|placeholder|dummy|sample|test|x{3,}|未定|仮|要確認|確認中"
    r"|未確認|不明|.)"
)
"""仮の値。推奨の構成に、これだけの項目があれば、出し直させる（評価で、仮の値で出してから出し直した）。"""
GUARDRAILS_DOC = "GUIDE-002"
MANAGEMENT_GROUPS = {
    "corp": "ハブにつなぐ社内向け。インターネットには直接出入りしない。PaaS の公開アクセス、"
    "パブリック IP、VPN と ExpressRoute のゲートウェイは、ガードレールが拒否する",
    "online": "ハブにつながない。インターネットに公開するもの",
    "sandbox": "試し用。VNet は払い出さない",
}
COMPONENTS = (
    "firewall",
    "bastion",
    "dns_private_resolver",
    "vpn_gateway",
    "expressroute_gateway",
    "ddos_protection",
    "sentinel",
    "guardrails_enforced",
)
ADMIN_ONLY = {
    "query_logs",
    "pipeline_runs",
    "platform_events",
    "platform_settings",
    "platform_security",
}
NOT_VISIBLE = (
    "見られるサブスクリプションの中に、見つかりません（my_subscriptions で確かめてください）。"
    "ほかのチームのものは読めません"
)
NO_POSTURE = {"score": None, "high": 0, "noncompliant": 0, "advisor": 0}
LEDGERS = ("subscriptions", "dns", "firewall", "exemptions", "access")
HISTORY = 5
"""台帳のサブスクリプションごとに返す、承認された申請の数（新しい分）。"""


@dataclass(frozen=True)
class Asker:
    """だれが、どのサブスクリプションについて聞いているか。"""

    principal: Principal
    subscription: Subscription | None
    propose: Callable[[dict[str, Any]], str]
    """推奨の構成を、相談の記録に残す。残した推奨の構成の ID を返す。"""


class _Refused(Exception):
    """この人には返せない（見られない、まだない）。理由を、エージェントに返す。"""


class Tools:
    def __init__(
        self,
        repo: RepoPaths,
        platform: Platform,
        *,
        arm: ArmClient,
        library: Library,
        directory: Directory,
        requests: Requests,
        posture: Posture,
        costs: Costs,
        notices: Notices,
        addresses: Addresses,
        github: GitHubApp,
        pipeline: Pipeline,
        records: Records,
        ledger: Ledger,
        prices: Prices,
    ) -> None:
        self._platform = platform
        self._arm = arm
        self._library = library
        self._directory = directory
        self._requests = requests
        self._posture = posture
        self._costs = costs
        self._notices = notices
        self._addresses = addresses
        self._github = github
        self._pipeline = pipeline
        self._records = records
        self._ledger = ledger
        self._prices = prices
        profile = config.read_yaml(repo.config / "profiles" / f"{platform.profile}.yaml")
        self._profile_description = str(profile.get("description", ""))
        self._workspace_id = naming.platform_resources(platform)["log_analytics_workspace_id"]

    def functions(self) -> dict[str, dict[str, Any]]:
        """関数の定義（Foundry に渡す形）。名前から定義への対応。"""
        regions = list(self._platform.regions)
        subscription = {
            "subscription": {
                "type": "string",
                "description": "サブスクリプションの表示名、払い出しの名前か ID。"
                "空なら、相談の画面で選んだサブスクリプション",
            }
        }
        month = {"month": {"type": "string", "description": "今月か前月（YYYY-MM）。空なら今月"}}
        return {
            name: {
                "type": "function",
                "name": name,
                "description": description,
                "parameters": _object(properties),
                "strict": True,
            }
            for name, description, properties in (
                (
                    "platform_overview",
                    "この基盤の構成と決まり。管理グループ（払い出し先）、リージョンとアドレス、"
                    "VNet の大きさ、置いている部品、ガードレール、申請の種類、費用の配賦。",
                    {},
                ),
                (
                    "search_docs",
                    "ポータルの文書（この基盤の利用者ガイド、設計書、決定の記録）を探す。題名と抜粋を返す。"
                    "語を空白で区切ると、多くの語を含む文書から返す。"
                    "Azure のサービスの文書は、ここにはない（microsoft_docs_search で探す）。",
                    {
                        "query": {
                            "type": "string",
                            "description": "探す語。短い語を空白で区切って、1 回にまとめる",
                        }
                    },
                ),
                (
                    "read_doc",
                    "ポータルの文書を 1 つ読む。長い文書は、冒頭と目次（sections）を返すので、"
                    "要る節を section に入れて読む。",
                    {
                        "id": {"type": "string", "description": "文書の ID（GUIDE-001 など）"},
                        "section": {
                            "type": "string",
                            "description": "読む節の見出し（sections のどれか）。空なら冒頭から",
                        },
                    },
                ),
                (
                    "my_requests",
                    "質問した人の申請と問い合わせ（基盤管理者には全員の分）。新しい順に 20 件。",
                    {},
                ),
                (
                    "request_detail",
                    "申請か問い合わせ 1 件の中身。変える内容、進み具合（検査と適用）、"
                    "承認と差し戻し、問い合わせの答え。",
                    {"id": {"type": "string", "description": "申請の番号（my_requests の id）"}},
                ),
                (
                    "my_subscriptions",
                    "質問した人が見られるサブスクリプション。権限（reader、contributor、owner、admin）、"
                    "申請できるか、今月の費用と予算、セキュアスコア（%）、重大度「高」の推奨事項、"
                    "ポリシーの非準拠、Advisor の推奨事項の数。",
                    {},
                ),
                (
                    "subscription_posture",
                    "サブスクリプションの、セキュアスコアとその推移、推奨事項、ポリシーの非準拠と"
                    "適用除外、Advisor の推奨事項、今月の費用。",
                    subscription,
                ),
                (
                    "subscription_costs",
                    "サブスクリプションの費用。日ごと、サービス、リソースグループ、リソースごとの内訳、"
                    "前月との比較、月末の見込み、予算、基盤の費用の配賦。",
                    {**subscription, **month},
                ),
                (
                    "landing_zone_definition",
                    "払い出しの定義（main にある、いまの内容）。表示名、所有者、管理グループ、"
                    "予算、権限、ネットワーク、ポリシーの適用除外、Defender for Cloud のプラン。"
                    "その払い出しの所有者と共同作成者、基盤管理者だけが読める。",
                    subscription,
                ),
                (
                    "ledger",
                    "台帳。subscriptions はサブスクリプション（所有者、コストセンター、"
                    "管理グループ、状態、VNet とアドレス、最近の申請）。dns は Private DNS ゾーン"
                    "（カスタムのもの、サービスが作ったもの、共有のもの。リンク先）と、"
                    "カスタムのゾーンの名前の決まり。firewall は Azure Firewall のルール"
                    "（共通ルールと払い出しのルール。送信元、宛先、ポート、状態。ファイアウォールが"
                    "あるか）。exemptions はポリシーの適用除外"
                    "（払い出しのものと基盤全体のもの。範囲、理由、期限、状態）。"
                    "access は Azure のロールの割り当て（相手、ロール、スコープ、付けたもの: "
                    "払い出しの定義、基盤の IaC、Azure のサービス、IaC の外。状態）。"
                    "質問した人が見られる分だけ。",
                    {
                        "view": {
                            "type": "string",
                            "enum": list(LEDGERS),
                            "description": "どの台帳か",
                        }
                    },
                ),
                (
                    "notices",
                    "お知らせ。見られるサブスクリプションの、リスクの高い推奨事項と非準拠（定期通知が集めたもの）。",
                    {},
                ),
                (
                    "ip_addresses",
                    "IP アドレスのプール（AVNM の IPAM）の使用量と空き、割り当て（基盤のものと、"
                    "見られるサブスクリプションのもの）、予約。",
                    {},
                ),
                (
                    "cost_allocation",
                    "基盤の費用（ハブ、ログ基盤など）と、払い出したサブスクリプションへの配賦"
                    "（見られるものの分）。",
                    month,
                ),
                (
                    "retail_prices",
                    "Azure の従量課金の小売価格（基盤の請求の通貨、税抜き）。推奨の構成の月額を"
                    "概算するときに使う。時間単位のものは、月 730 時間の額（monthly）も返す。"
                    "無料のプランは 0 円。",
                    {
                        "service": {
                            "type": "string",
                            "description": "サービスの名前（Azure App Service、Azure Database "
                            "for PostgreSQL、Storage、Key Vault、Azure Container Apps など）",
                        },
                        "sku": {
                            "type": "string",
                            "description": "SKU の名前の一部（P0v3、B1ms など）。空なら全部",
                        },
                        "region": {
                            "type": "string",
                            "enum": regions,
                            "description": "リージョン",
                        },
                    },
                ),
                (
                    "submit_proposal",
                    "推奨の構成を出す。ポータルが保存して画面に出し、払い出しの申請の下書きにする。",
                    _proposal(regions),
                ),
                (
                    "platform_settings",
                    "基盤の設定（main にある config/settings.yaml）。リージョンとアドレス空間、"
                    "カスタムの Private DNS ゾーンの名前の末尾、予算、通知先、定期通知、"
                    "エージェントの上限、共通タグ、プロファイルと部品の切り替え、アドレスの予約、"
                    "基盤全体の適用除外。メールを送る窓口があるか。",
                    {},
                ),
                (
                    "platform_security",
                    "基盤全体の推奨事項（満たしていないサブスクリプションの多い順）と、"
                    "基盤全体の適用除外。",
                    {},
                ),
                (
                    "query_logs",
                    "運用ログのワークスペース（Log Analytics）を KQL で検索する。最大 200 行。",
                    {
                        "query": {"type": "string", "description": "KQL"},
                        "timespan": {
                            "type": "string",
                            "description": "期間（ISO 8601）。P1D、P7D、PT6H など。31 日まで",
                        },
                    },
                ),
                (
                    "pipeline_runs",
                    "基盤のパイプラインの、最近の実行（デプロイ、削除、差分の確認など）と、"
                    "スタックごとのいまの状態（失敗、設定と実環境の差分、デプロイ中、削除中）。",
                    {},
                ),
                (
                    "platform_events",
                    "ポータルから基盤管理者が起動したこと（基盤のデプロイと削除、定期通知）の記録。",
                    {},
                ),
            )
        }

    def run(self, asker: Asker, name: str, arguments: dict[str, Any]) -> str:
        handlers: dict[str, Callable[..., Any]] = {
            "platform_overview": self._platform_overview,
            "search_docs": self._search_docs,
            "read_doc": self._read_doc,
            "my_requests": self._my_requests,
            "request_detail": self._request_detail,
            "my_subscriptions": self._my_subscriptions,
            "subscription_posture": self._subscription_posture,
            "subscription_costs": self._subscription_costs,
            "landing_zone_definition": self._landing_zone_definition,
            "ledger": self._read_ledger,
            "notices": self._notices_of,
            "ip_addresses": self._ip_addresses,
            "cost_allocation": self._cost_allocation,
            "retail_prices": self._retail_prices,
            "submit_proposal": self._submit_proposal,
            "platform_settings": self._platform_settings,
            "platform_security": self._platform_security,
            "query_logs": self._query_logs,
            "pipeline_runs": self._pipeline_runs,
            "platform_events": self._platform_events,
        }
        if name not in handlers:
            return _error(f"ないツールです: {name}")
        if name in ADMIN_ONLY and not asker.principal.admin:
            return _error("基盤管理者だけが使えるツールです")
        try:
            # ツールの結果はモデルへの文。画面の言語によらず、指示文と同じ日本語にする（ADR-0048）。
            with i18n.using("ja"):
                return _dumped(handlers[name](asker, **arguments))
        except _Refused as refused:
            return _error(str(refused))
        except ArmError:
            return _error("Azure から読み取れませんでした")
        except GitHubError:
            return _error("GitHub から読み取れませんでした")

    # --- 全員 ---------------------------------------------------------------

    def _platform_overview(self, asker: Asker) -> dict[str, Any]:
        platform = self._platform
        toggles = platform.toggles
        # 決まりの要点は、日本語の正本から読む（見出しで節を探すので、画面の言語の版によらない）。
        guide = self._library.get(GUARDRAILS_DOC, "ja")
        return {
            "name": platform.root_display_name,
            "profile": {"name": platform.profile, "description": self._profile_description},
            "deployed": self._directory.deployed(),
            "regions": [
                {"name": region.name, "role": region.role, "address_space": region.address_space}
                for region in platform.regions.values()
            ],
            "management_groups": [
                {
                    "name": name,
                    "id": naming.child_management_group_id(platform.root_id, name),
                    "description": description,
                }
                for name, description in MANAGEMENT_GROUPS.items()
            ],
            "network": {
                "vnet_prefix_lengths": "20〜28（払い出した後は、申請で広げられるが、狭められない）",
                "subnet_prefix_lengths": "21〜29",
                "addresses": (
                    "基盤のアドレスのプール（AVNM の IPAM）から、空いている範囲を割り当てる"
                    "（サブスクリプションの払い出しや、VNet の払い出しの申請で）"
                ),
                "corp_internet_egress": (
                    "ハブの Azure Firewall を通る"
                    if toggles.get("firewall")
                    else "ない（ファイアウォールを置いていない構成）"
                ),
            },
            "components": {key: toggles.get(key) for key in COMPONENTS},
            "guardrails": {
                "document": GUARDRAILS_DOC,
                "summary": _section(guide.body, "主な決まり") if guide else "",
            },
            "requests": [
                {"key": kind.key, "title": kind.title, "summary": kind.summary}
                for kind in KINDS
                if not kind.admin
            ]
            + [{"key": "inquiry", "title": "問い合わせ", "summary": "基盤管理者に聞く"}],
            "cost_allocation": (
                "基盤の費用（ハブ、ログ基盤など）を、払い出したサブスクリプションの費用に比例して"
                "配賦する（ADR-0015）。払い出しの費用とは別に掛かる"
            ),
        }

    def _search_docs(self, asker: Asker, query: str) -> list[dict[str, Any]]:
        return [
            {key: hit[key] for key in ("id", "title", "snippet")}
            for hit in self._library.search(query)[:DOC_HITS]
        ]

    def _read_doc(self, asker: Asker, **arguments: str) -> dict[str, Any]:
        entry = self._library.get(arguments["id"].strip().upper())
        if entry is None:
            return {"error": "文書が見つかりません。search_docs で探してください"}
        outline = _outline(entry.body)
        section = arguments.get("section", "").strip().lstrip("#").strip()
        text = _part(entry.body, outline, section) if section else entry.body
        if text is None:
            return {
                "error": "その節は見つかりません。sections の見出しを入れてください",
                "sections": [title for _, _, title in outline],
            }
        found: dict[str, Any] = {"id": entry.id, "title": entry.title, "markdown": text[:DOC_CHARS]}
        if len(text) > DOC_CHARS:
            # 続きは、節ごとに読ませる。回ごとに、それまでの会話をすべて送り直すので、
            # 長い結果は高くつく。
            found["truncated"] = True
            found["sections"] = [title for _, _, title in outline]
        return found

    def _my_requests(self, asker: Asker) -> list[dict[str, Any]]:
        admin = asker.principal.admin
        return [
            {
                "id": item.id,
                "kind": item.title,
                "landing_zone": item.landing_zone,
                "display_name": item.display_name,
                "at": item.at,
                "state": item.state,
                **({"who": item.who} if admin else {}),
                "note": item.note,
            }
            for item in self._requests.all(asker.principal)[:20]
        ]

    def _request_detail(self, asker: Asker, **arguments: str) -> dict[str, Any]:
        # 申請の画面と同じ。見られない申請は、ないのと同じ（申請した人の ID は返さない）。
        found = self._requests.get(asker.principal, arguments["id"].strip().lstrip("#"))
        if found is None:
            raise _Refused("申請が見つかりません。見られるのは、自分の申請だけです")
        item = asdict(found)
        mine = item.pop("who_id") == asker.principal.object_id
        return {**item, "mine": mine}

    def _my_subscriptions(self, asker: Asker) -> list[dict[str, Any]]:
        # ホームと同じ（/api/subscriptions と /api/insights）。
        # 基盤がない間は、費用と準拠を出さない。
        visible = self._directory.visible_to(asker.principal)
        deployed = self._directory.deployed()
        posture = self._posture.summary() if deployed else {}
        return [
            {
                **_named(item),
                "can_request": item.can_request,
                **(
                    {"cost": self._costs.summary(item), **posture.get(item.id, NO_POSTURE)}
                    if deployed
                    else {}
                ),
            }
            for item in visible
        ]

    def _subscription_posture(self, asker: Asker, subscription: str) -> dict[str, Any]:
        # サブスクリプションの画面の、セキュリティ、準拠、推奨事項と同じもの。
        found = self._insight(asker, subscription)
        security = self._posture.security(found.id)
        compliance = self._posture.compliance(found)
        advisor = self._posture.advisor(found.id)
        score = security.get("score") or {}
        return {
            "subscription": _named(found),
            "secure_score_percent": score.get("percentage"),
            # スコアの推移は、定期通知の実行が残したもの（Azure は、過去のスコアを返さない）。
            "score_history": self._notices.history(found.id),
            "recommendations": [
                {
                    "title": item["title"],
                    "severity": item["severity"],
                    "control": item["control"],
                    "score_gain": item["gain"],
                    "resources": len(item["resources"]),
                    "remediation": " ".join(item["remediation"])[:600],
                }
                for item in security["recommendations"][:15]
            ],
            "noncompliant": [
                {
                    "assignment": group["title"],
                    "exemption_assignment": group["exemptable"],
                    "policies": [
                        {key: item[key] for key in ("title", "effect", "total")}
                        for item in group["items"][:5]
                    ],
                }
                for group in compliance["groups"][:10]
            ],
            "exemptions": [
                {key: item.get(key, "") for key in ("name", "category", "reason", "expires")}
                for item in compliance["exemptions"]
            ],
            "advisor": [
                {
                    "category": item["category"],
                    "impact": item["impact"],
                    "problem": item["problem"],
                    "solution": item["solution"],
                    "resources": len(item["resources"]),
                }
                for item in advisor["recommendations"][:10]
            ],
            "cost": self._costs.summary(found),
        }

    def _subscription_costs(self, asker: Asker, subscription: str, month: str) -> dict[str, Any]:
        found = self._insight(asker, subscription)
        return {"subscription": _named(found), **self._costs.view(found, month.strip())}

    def _landing_zone_definition(self, asker: Asker, subscription: str) -> dict[str, Any]:
        # 申請のフォームと同じ権限（申請を出せる人だけが、いまの定義を読める）。
        found = self._visible(asker, subscription)
        if not found.landing_zone:
            raise _Refused("払い出したサブスクリプションではないので、払い出しの定義はありません")
        if not found.can_request:
            raise _Refused(
                "払い出しの定義を読めるのは、その払い出しの所有者と共同作成者、基盤管理者だけです"
            )
        self._installed()
        definition = self._requests.current("subscription", found.landing_zone)
        if definition is None:
            raise _Refused("払い出しの定義が、main に見つかりません")
        return {
            "subscription": _named(found),
            "file": f"config/landing-zones/{found.landing_zone}.yaml",
            "definition": definition,
        }

    def _read_ledger(self, asker: Asker, view: str) -> Any:
        # 台帳の画面と同じ（/api/ledger/<view>）。基盤がない間も、定義から読めるものを返す。
        if view == "dns":
            # ゾーンは 70 を超える（共有のものだけで）。リンクは VNet の名前だけにして、短くする。
            found = self._ledger.dns(asker.principal)
            return {**found, "zones": [_zone(row) for row in found["zones"]]}
        if view == "firewall":
            return self._ledger.firewall(asker.principal)
        if view == "exemptions":
            return self._ledger.exemptions(asker.principal)
        if view == "access":
            # 基盤管理者には、基盤のもの（ポリシーの ID など）が 200 を超える。1 行を短くする。
            found = self._ledger.access(asker.principal)
            return {**found, "assignments": [_assignment(row) for row in found["assignments"]]}
        if view != "subscriptions":
            raise _Refused(f"ない台帳です: {view}（{'、'.join(LEDGERS)} のどれか）")
        rows = self._ledger.subscriptions(asker.principal)
        # 変更の履歴は、承認の古い順。長くなるので、新しい分だけにする。
        return [
            {**row, "requests": row["requests"][-HISTORY:], "requests_total": len(row["requests"])}
            for row in rows
        ]

    def _notices_of(self, asker: Asker) -> dict[str, Any]:
        self._deployed()
        return self._notices.for_principal(asker.principal)

    def _ip_addresses(self, asker: Asker) -> dict[str, Any]:
        self._deployed()
        return self._addresses.view(asker.principal)

    def _cost_allocation(self, asker: Asker, month: str) -> dict[str, Any]:
        self._deployed()
        return self._costs.allocation(asker.principal, month.strip())

    def _retail_prices(self, asker: Asker, service: str, sku: str, region: str) -> dict[str, Any]:
        if not service.strip():
            raise _Refused("service に、サービスの名前を入れてください")
        try:
            found = self._prices.retail(service, sku, region)
        except Unsupported as unsupported:
            raise _Refused(str(unsupported)) from unsupported
        except httpx.HTTPError as failed:
            raise _Refused("Azure の小売価格を読み取れませんでした") from failed
        if not found["rows"]:
            return {
                **found,
                "hint": "見つかりません。サービスの名前は、Azure の価格表の名前で"
                "（Azure App Service など）。SKU は短く（P0v3 など）",
            }
        return found

    def _submit_proposal(self, asker: Asker, **proposal: Any) -> dict[str, Any]:
        problems = proposal_problems(proposal)
        if problems:
            return {"saved": False, "problems": problems}
        # 月額は、サービスごとの概算の合計。モデルに合計を書かせると、予算の上限や一部の額を書く
        # （評価で確かめた）。
        monthly = sum(service["monthly_yen"] for service in proposal["services"])
        saved = asker.propose({**proposal, "monthly_yen": monthly})
        return {"saved": True, "id": saved, "monthly_yen": monthly}

    # --- 基盤管理者 ---------------------------------------------------------

    def _platform_settings(self, asker: Asker) -> dict[str, Any]:
        # 「基盤の設定」と「基盤の構成」の申請のフォームと同じ、main にある、いまの内容。
        self._installed()
        return {
            "file": "config/settings.yaml",
            "settings": self._requests.current("settings"),
            "notifications": self._notices.settings(),
        }

    def _platform_security(self, asker: Asker) -> dict[str, Any]:
        self._deployed()
        return self._posture.platform_security(self._directory.all())

    def _query_logs(self, asker: Asker, query: str, timespan: str) -> dict[str, Any]:
        span = TIMESPAN.fullmatch(timespan.strip())
        days = int(span.group(1)) if span and span.group(1) else 0
        if not span or days > MAX_LOG_DAYS:
            return {"error": "timespan は P<日数>D か PT<時間>H で、31 日までにしてください"}
        try:
            rows = self._arm.logs(self._workspace_id, query, timespan.strip())
        except ArmError as error:
            # 検索の書き方の誤りは、直せるように、Azure の説明を返す。
            return {"error": f"検索できませんでした: {error.code} {error.message}"[:2000]}
        return {"rows": rows[:LOG_ROWS], "total": len(rows)}

    def _pipeline_runs(self, asker: Asker) -> dict[str, Any]:
        """実行の一覧と、構成図と同じ、スタックごとのいまの状態（何も起きていないものは出さない）。"""
        self._installed()
        activity, _ = self._pipeline.activity()
        stacks = [
            {"stack": stack, "item": item, "state": found.state, "run": found.run.id}
            for (stack, item), found in sorted(activity.items())
        ]
        return {"runs": [asdict(run) for run in self._pipeline.runs()], "stacks": stacks}

    def _platform_events(self, asker: Asker) -> list[dict[str, Any]]:
        return [asdict(event) for event in self._records.events(50)]

    # --- 確かめること -------------------------------------------------------

    def _visible(self, asker: Asker, wanted: str) -> Subscription:
        """名前か ID で探す、質問した人が見られるサブスクリプション。空なら、選んだもの。"""
        wanted = wanted.strip().lower()
        if not wanted:
            if asker.subscription is None:
                raise _Refused(
                    "サブスクリプションを選んでいません。subscription に、表示名、"
                    "払い出しの名前か ID を入れてください"
                )
            return asker.subscription
        for item in self._directory.visible_to(asker.principal):
            if wanted in (item.id, item.landing_zone, item.name.lower(), item.display_name.lower()):
                return item
        raise _Refused(NOT_VISIBLE)

    def _insight(self, asker: Asker, wanted: str) -> Subscription:
        """費用と準拠を読むサブスクリプション。画面と同じく、基盤がない間は読まない（FR-PRT-11）。"""
        found = self._visible(asker, wanted)
        self._deployed()
        return found

    def _deployed(self) -> None:
        if not self._directory.deployed():
            raise _Refused("基盤がデプロイされていません")

    def _installed(self) -> None:
        if self._github.status().state != INSTALLED:
            raise _Refused("初期設定（GitHub App）が済んでいません")


def _named(subscription: Subscription) -> dict[str, str]:
    return {
        key: getattr(subscription, key)
        for key in ("id", "display_name", "landing_zone", "management_group", "kind", "level")
    }


def proposal_problems(proposal: dict[str, Any]) -> list[str]:
    """推奨の構成の、直すところ。形は、関数の定義（strict）が守らせる。ここでは中身を確かめる。"""
    problems = []
    if not 1 <= len(proposal["display_name"].strip()) <= 60:
        problems.append("display_name は 1〜60 文字にしてください")
    texts = {
        "display_name": proposal["display_name"],
        "summary": proposal["summary"],
        "management_group_reason": proposal["management_group_reason"],
    }
    texts |= {f"services[{i}].sku": item["sku"] for i, item in enumerate(proposal["services"])}
    placeholders = [key for key, text in texts.items() if PLACEHOLDER.fullmatch(text.strip())]
    if placeholders:
        problems.append(
            f"{'、'.join(placeholders)} が仮の値です。調べて決めてから出してください"
            "（SKU と月額は retail_prices で調べる）"
        )
    if not proposal["services"]:
        problems.append("services に、使う Azure のサービスと SKU を入れてください")
    size, subnets = proposal["vnet_size"], proposal["subnets"]
    if proposal["management_group"] == "sandbox" and (size is not None or subnets):
        problems.append("sandbox には VNet を払い出せません。vnet_size は null、subnets は空に")
    if size is None and subnets:
        problems.append("VNet がないのに、サブネットがあります")
    names = [subnet["name"] for subnet in subnets]
    for name in names:
        if not SUBNET_NAME.fullmatch(name):
            problems.append(f"サブネットの名前 {name} は、英小文字、数字、ハイフンで 2〜32 文字に")
    if len(set(names)) != len(names):
        problems.append("サブネットの名前が重なっています")
    if size is not None and subnets:
        if any(subnet["size"] <= size for subnet in subnets):
            problems.append("サブネットは、VNet より小さく（プレフィックス長を大きく）してください")
        elif sum(2 ** (32 - subnet["size"]) for subnet in subnets) > 2 ** (32 - size):
            problems.append("サブネットの合計が、VNet に収まりません")
    return problems


def draft(proposal: dict[str, Any]) -> dict[str, Any]:
    """推奨の構成から作る、払い出しの申請の下書き（払い出しの定義の項目）。

    予算は、月額の見込みの 2 割増しを、千円単位に切り上げる。予算は知らせる目安で、費用を止めない。
    """
    value: dict[str, Any] = {
        "display_name": proposal["display_name"].strip()[:60],
        "management_group": proposal["management_group"],
        "workload": proposal["workload"],
        "budget": max(1000, math.ceil(proposal["monthly_yen"] * 1.2 / 1000) * 1000),
    }
    if proposal["vnet_size"] is not None:
        network: dict[str, Any] = {"size": proposal["vnet_size"]}
        if proposal["subnets"]:
            network["subnets"] = [
                {"name": subnet["name"], "size": subnet["size"]} for subnet in proposal["subnets"]
            ]
        value["networks"] = {proposal["region"]: network}
    return value


def _proposal(regions: list[str]) -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "display_name": {**text, "description": "払い出しの表示名の案（60 文字まで）"},
        "summary": {**text, "description": "何を作るか（1〜2 文）"},
        "management_group": {
            "type": "string",
            "enum": list(MANAGEMENT_GROUPS),
            "description": "払い出し先",
        },
        "management_group_reason": {**text, "description": "その払い出し先にした理由"},
        "workload": {
            "type": "string",
            "enum": ["Production", "DevTest"],
            "description": "本番（Production）か、開発と検証（DevTest）か",
        },
        "region": {"type": "string", "enum": regions, "description": "VNet を置くリージョン"},
        "vnet_size": {
            "type": ["integer", "null"],
            "minimum": 20,
            "maximum": 28,
            "description": "VNet のプレフィックス長。sandbox と、VNet が要らないときは null",
        },
        "subnets": {
            "type": "array",
            "description": "基盤に作らせるサブネット。空なら、利用者が作る",
            "items": _object(
                {
                    "name": {**text, "description": "英小文字、数字、ハイフン（snet-app など）"},
                    "size": {"type": "integer", "minimum": 21, "maximum": 29},
                    "purpose": {**text, "description": "何を置くか"},
                }
            ),
        },
        "services": {
            "type": "array",
            "description": "使う Azure のサービス",
            "items": _object(
                {
                    "name": {**text, "description": "サービスの名前"},
                    "sku": {**text, "description": "SKU や価格レベル"},
                    "reason": {**text, "description": "選んだ理由"},
                    "monthly_yen": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "このサービスの月額の概算（円、税抜き）。retail_prices の"
                        "小売価格から（時間単位のものは monthly）。無料の枠に収まるなら 0",
                    },
                }
            ),
        },
        "rules": {
            "type": "array",
            "items": text,
            "description": "守る必要のある基盤の決まり。適用除外が要りそうなものも",
        },
        "references": {
            "type": "array",
            "description": "根拠の文書",
            "items": _object(
                {
                    "title": text,
                    "url": {
                        **text,
                        "description": "Microsoft の文書の URL か、ポータルの文書の ID",
                    },
                }
            ),
        },
        "open_questions": {
            "type": "array",
            "items": text,
            "description": "決まっていないこと、確かめること",
        },
    }


def _assignment(row: dict[str, Any]) -> dict[str, Any]:
    """権限の台帳の 1 行を、エージェント向けに短くする（名前と、判断に要るものだけ）。"""
    principal = row["principal"]
    who = (principal.get("team") and f"team:{principal['team']}") or (
        principal.get("application") and f"app:{principal['application']}"
    )
    return {
        "who": who or principal.get("display_name") or principal["id"],
        "type": principal.get("service_type") or principal["type"],
        **({"sign_in": principal["detail"]} if principal.get("detail") else {}),
        "role": row["role"],
        "landing_zone": row["landing_zone"],
        "scope": f"{row['scope_kind']}:{row['scope_name']}",
        "origin": row["origin"],
        "status": row["status"],
    }


def _zone(row: dict[str, Any]) -> dict[str, Any]:
    """DNS の台帳の 1 行を、エージェント向けに短くする（ID と、空の項目を省く）。"""
    owner = {"landing_zone": row["landing_zone"], "display_name": row["display_name"]}
    return {
        "name": row["name"],
        "category": row["category"],
        "status": row["status"],
        **(owner if row["landing_zone"] else {}),
        "can_request": row["can_request"],
        "records": row["records"],
        "linked_networks": [link["network"] for link in row["links"]],
        **({"other_links": row["other_links"]} if row["other_links"] else {}),
        **({"missing_hubs": row["missing_hubs"]} if row["missing_hubs"] else {}),
    }


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    # strict では、すべての項目を必須にし、ほかの項目を許さない。
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _outline(markdown: str) -> list[tuple[int, int, str]]:
    """見出しの位置、深さ、題。コードブロックの中の # は、見出しではない。"""
    found: list[tuple[int, int, str]] = []
    fenced, offset = False, 0
    for line in markdown.splitlines(keepends=True):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (match := HEADING.fullmatch(line.rstrip())):
            found.append((offset, len(match.group(1)), match.group(2).strip()))
        offset += len(line)
    return found


def _part(markdown: str, outline: list[tuple[int, int, str]], section: str) -> str | None:
    """見出しの節（見出しから、同じか浅い次の見出しまで）。題が同じものを先に、含むものを次に探す。"""
    wanted = section.lower()
    for matches in (lambda title: title == wanted, lambda title: wanted in title):
        for index, (start, depth, title) in enumerate(outline):
            if matches(title.lower()):
                ends = [position for position, deeper, _ in outline[index + 1 :] if deeper <= depth]
                return markdown[start : ends[0] if ends else len(markdown)]
    return None


def _section(markdown: str, heading: str) -> str:
    """見出しの節の本文（次の見出しまで）。"""
    match = re.search(rf"^#+ {re.escape(heading)}\n(.*?)(?=^#+ |\Z)", markdown, re.M | re.S)
    return match.group(1).strip() if match else ""


def _dumped(result: Any) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) <= LIMIT:
        return text
    return json.dumps({"truncated": True, "text": text[:LIMIT]}, ensure_ascii=False)


def _error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)
