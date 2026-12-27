"""セキュリティ、準拠、推奨事項。Defender for Cloud、Azure Policy、Azure Advisor が見つけたものを、
サブスクリプションごとにまとめる（FR-PRT-16）。

読むのは Azure Resource Graph。Resource Graph の文は英語なので、推奨事項の名前・説明・
対策の手順と、ポリシーの定義の名前は、画面の言語（ADR-0048）で頼んで 1 つずつ読む
（訳がなければ英語。変わらないので、言語ごとに 1 日覚える）。
コントロールの名前は、Azure が英語でしか返さないので、ここに日本語の訳を持つ。

Microsoft Cloud Security Benchmark（MCSB）のポリシーは、Defender for Cloud の推奨事項になるので、
準拠（ポリシーの非準拠）には出さない。推奨事項の適用除外は、MCSB のポリシーとして申請する。
払い出しごとに除外するのは利用者の申請、基盤全体で除外するのは基盤管理者の申請（FR-SEC-08）。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any

from alzkit import exemptions, naming, services
from alzkit.arm import ArmClient
from alzkit.config import Platform
from alzportal import i18n
from alzportal.cache import TtlCache
from alzportal.directory import LandingZones, Subscription
from alzportal.i18n import Language, pick

POLICY_DEFINITION_API = "2025-03-01"
POLICY_SET_DEFINITION_API = "2025-03-01"
ASSESSMENT_METADATA_API = "2025-05-04"
# 共有のクライアント（__main__.py が作る）の、Azure に頼む文の言語。推奨事項とポリシーの
# 定義の文は、Posture が画面の言語のクライアント（ArmClient.speaking）で読むので、これによらない。
LANGUAGE = i18n.AZURE_LANGUAGE[i18n.DEFAULT]

# MCSB のイニシアティブ（小文字）。準拠の問い合わせから外す。
_BENCHMARK_SETS = ", ".join(
    f"'{naming.benchmark_initiative_id(version).lower()}'" for version in naming.BENCHMARK
)

# 問い合わせの先頭の注釈は、見本のデータでの起動が、どの問い合わせかを見分けるのに使う。
SCORES_QUERY = """// alzportal:scores
securityresources
| where type == 'microsoft.security/securescores' and name == 'ascScore'
| project subscriptionId, current = todouble(properties.score.current),
          max = todouble(properties.score.max)"""

UNHEALTHY_QUERY = """// alzportal:unhealthy
securityresources
| where type == 'microsoft.security/assessments' and properties.status.code == 'Unhealthy'
| summarize total = dcount(name) by subscriptionId,
            severity = tolower(tostring(properties.metadata.severity))"""

NONCOMPLIANT_COUNT = f"""// alzportal:noncompliant-count
policyresources
| where type == 'microsoft.policyinsights/policystates'
| where properties.complianceState == 'NonCompliant'
| where tolower(tostring(properties.policySetDefinitionId)) !in ({_BENCHMARK_SETS})
| summarize total = dcount(strcat(tostring(properties.policyAssignmentId), '|',
            tostring(properties.policyDefinitionReferenceId), '|',
            tostring(properties.policyDefinitionId))) by subscriptionId"""

_ADVISOR = """advisorresources
| where type == 'microsoft.advisor/recommendations'
| where properties.category != 'Security'
| where isnull(properties.suppressionIds) or array_length(properties.suppressionIds) == 0"""

ADVISOR_COUNT = f"""// alzportal:advisor-count
{_ADVISOR}
| summarize total = count() by subscriptionId"""

SECURITY_QUERY = """// alzportal:security
securityresources
| where type == 'microsoft.security/assessments' and properties.status.code == 'Unhealthy'
| project key = name, title = tostring(properties.displayName),
          severity = tolower(tostring(properties.metadata.severity)),
          description = tostring(properties.metadata.description),
          remediation = tostring(properties.metadata.remediationDescription),
          resource = tostring(properties.resourceDetails.Id),
          link = tostring(properties.links.azurePortal),
          definition = tolower(tostring(properties.metadata.policyDefinitionId))"""

# 基盤全体の推奨事項（基盤管理者の画面）。
# 推奨事項ごとに、該当するリソースの数と、サブスクリプション。
PLATFORM_SECURITY_QUERY = """// alzportal:platform-security
securityresources
| where type == 'microsoft.security/assessments' and properties.status.code == 'Unhealthy'
| summarize resources = dcount(tostring(properties.resourceDetails.Id)),
            subscriptions = make_set(subscriptionId),
            description = take_any(tostring(properties.metadata.description))
            by key = name, title = tostring(properties.displayName),
               severity = tolower(tostring(properties.metadata.severity)),
               definition = tolower(tostring(properties.metadata.policyDefinitionId))"""

# 基盤全体の、MCSB の適用除外。管理グループに置いたものだけ。
# （サブスクリプションに置いたものは、払い出しの申請で作ったもの）
_BENCHMARK_ASSIGNED = " or ".join(
    f"assignment endswith '/{name.lower()}'" for name, _ in naming.BENCHMARK.values()
)
BENCHMARK_EXEMPTIONS_QUERY = f"""// alzportal:benchmark-exemptions
policyresources
| where type == 'microsoft.authorization/policyexemptions'
| where tolower(id) startswith '/providers/microsoft.management/managementgroups/'
| extend assignment = tolower(tostring(properties.policyAssignmentId))
| where {_BENCHMARK_ASSIGNED}
| project name, id = tolower(id), assignment,
          category = tolower(tostring(properties.exemptionCategory)),
          description = tostring(properties.description),
          references = properties.policyDefinitionReferenceIds"""

CONTROLS_QUERY = """// alzportal:controls
securityresources
| where type == 'microsoft.security/securescores/securescorecontrols'
| project name = tostring(properties.displayName),
          current = todouble(properties.score.current), max = todouble(properties.score.max),
          unhealthy = toint(properties.unhealthyResourceCount),
          assessments = properties.definition.properties.assessmentDefinitions"""

NONCOMPLIANT_QUERY = f"""// alzportal:noncompliant
policyresources
| where type == 'microsoft.policyinsights/policystates'
| where properties.complianceState == 'NonCompliant'
| where tolower(tostring(properties.policySetDefinitionId)) !in ({_BENCHMARK_SETS})
| summarize resources = make_set(tostring(properties.resourceId), 20),
            total = dcount(tostring(properties.resourceId))
            by assignment = tostring(properties.policyAssignmentName),
               scope = tostring(properties.policyAssignmentScope),
               definition = tolower(tostring(properties.policyDefinitionId)),
               reference = tostring(properties.policyDefinitionReferenceId),
               effect = tolower(tostring(properties.policyDefinitionAction))"""

ASSIGNMENTS_QUERY = """// alzportal:assignments
policyresources
| where type == 'microsoft.authorization/policyassignments'
| project id = tolower(id), title = tostring(properties.displayName),
          description = tostring(properties.description),
          messages = properties.nonComplianceMessages"""

ADVISOR_QUERY = f"""// alzportal:advisor
{_ADVISOR}
| project category = tostring(properties.category), impact = tolower(tostring(properties.impact)),
          problem = tostring(properties.shortDescription.problem),
          solution = tostring(properties.shortDescription.solution),
          resource = tostring(properties.resourceMetadata.resourceId),
          learn = tostring(properties.learnMoreLink)"""

# 定期通知の対象（FR-PRT-17）。Defender for Cloud の重大度「高」の推奨事項と、重要と定めた
# ポリシーの非準拠。
HIGH_QUERY = """// alzportal:high
securityresources
| where type == 'microsoft.security/assessments' and properties.status.code == 'Unhealthy'
| where tolower(tostring(properties.metadata.severity)) == 'high'
| summarize total = dcount(tostring(properties.resourceDetails.Id))
            by subscriptionId, key = name, title = tostring(properties.displayName)"""

ASSIGNMENT_COUNT = """// alzportal:assignment-count
policyresources
| where type == 'microsoft.policyinsights/policystates'
| where properties.complianceState == 'NonCompliant'
| summarize total = dcount(tostring(properties.resourceId))
            by subscriptionId, scope = tostring(properties.policyAssignmentScope),
               assignment = tostring(properties.policyAssignmentName)"""

_SEVERITY = {"high": 0, "medium": 1, "low": 2}
# 効果の並べ方。作成や変更を止めるものを先に。
_EFFECT = {"deny": 0, "denyaction": 0, "modify": 1, "deployifnotexists": 1}


class Posture:
    def __init__(
        self,
        platform: Platform,
        arm: ArmClient,
        landing_zones: LandingZones,
        *,
        designed: Collection[str] = (),
        remember: float = 600,
    ) -> None:
        self._arm = arm
        # 推奨事項の名前などを読むクライアント。言語ごとに、同じ接続で頼む言語だけを変える。
        self._speaking: dict[Language, ArmClient] = {
            language: arm.speaking(i18n.AZURE_LANGUAGE[language]) for language in i18n.LANGUAGES
        }
        self._landing_zones = landing_zones
        self._designed = frozenset(designed)
        """基盤の設計で決めた、基盤全体の適用除外の名前（config/policy.yaml）。"""
        self._root = naming.management_group_ids(platform)["root"]
        self._prefix = f"{platform.root_id}-"
        self._remembered = TtlCache(remember)
        self._definitions = TtlCache(24 * 3600)

    def forget(self) -> None:
        self._remembered.clear()

    def summary(self) -> dict[str, dict[str, Any]]:
        """サブスクリプションごとの要約。スコア（%）と、重大度「高」、非準拠、Advisor の件数。"""

        def load() -> dict[str, dict[str, Any]]:
            queries = (SCORES_QUERY, UNHEALTHY_QUERY, NONCOMPLIANT_COUNT, ADVISOR_COUNT)
            with ThreadPoolExecutor(max_workers=len(queries)) as pool:
                scores, unhealthy, noncompliant, advisor = pool.map(self._graph, queries)
            found: dict[str, dict[str, Any]] = defaultdict(
                lambda: {"score": None, "high": 0, "noncompliant": 0, "advisor": 0}
            )
            for row in scores:
                found[row["subscriptionId"]]["score"] = _percentage(row)
            for row in unhealthy:
                if row["severity"] == "high":
                    found[row["subscriptionId"]]["high"] = row["total"]
            for row in noncompliant:
                found[row["subscriptionId"]]["noncompliant"] = row["total"]
            for row in advisor:
                found[row["subscriptionId"]]["advisor"] = row["total"]
            return dict(found)

        return self._remembered.get("summary", load)

    def security(self, subscription_id: str) -> dict[str, Any]:
        """セキュアスコアと、満たしていない推奨事項。重大度の高い順。文は、画面の言語。"""
        language = i18n.current()

        def load() -> dict[str, Any]:
            only = [subscription_id]
            scores = self._arm.graph(SCORES_QUERY, subscriptions=only)
            controls = self._arm.graph(CONTROLS_QUERY, subscriptions=only)
            # 推奨事項が、どのコントロール（点数のまとまり）に数えられるか。
            control_of = {
                str(assessment["id"]).rsplit("/", 1)[-1]: control
                for control in controls
                for assessment in control.get("assessments") or []
            }
            rows = self._arm.graph(SECURITY_QUERY, subscriptions=only)
            texts = self._texts({row["key"] for row in rows}, language)
            benchmark = self._benchmark()
            found: dict[str, dict[str, Any]] = {}
            for row in rows:
                control = control_of.get(row["key"])
                text = texts.get(row["key"], {})
                guid = row["definition"].rsplit("/", 1)[-1]
                item = found.setdefault(
                    row["key"],
                    {
                        "key": row["key"],
                        "title": text.get("title") or row["title"],
                        "severity": row["severity"],
                        "description": plain(text.get("description") or row["description"]),
                        "remediation": plain(text.get("remediation") or row["remediation"]),
                        "link": f"https://{row['link']}" if row["link"] else "",
                        # 適用除外の申請に書く、MCSB のポリシーの名前。MCSB のものでなければ、空。
                        "mcsb": guid if guid in benchmark else "",
                        "control": _control(control["name"]) if control else "",
                        # このコントロールを満たすと増える点数。同じコントロールの推奨事項で、共通。
                        "gain": (control["max"] - control["current"]) if control else 0.0,
                        "resources": [],
                    },
                )
                item["resources"].append(row["resource"])
            return {
                "score": (
                    {**_score(scores[0]), "percentage": _percentage(scores[0])} if scores else None
                ),
                "controls": [
                    {
                        **{key: control[key] for key in ("current", "max", "unhealthy")},
                        "name": _control(control["name"]),
                    }
                    for control in sorted(controls, key=lambda c: c["current"] - c["max"])
                    if control["max"] > 0
                ],
                "recommendations": sorted(
                    found.values(),
                    key=lambda item: (_SEVERITY.get(item["severity"], 3), -item["gain"]),
                ),
            }

        return self._remembered.get(("security", subscription_id, language), load)

    def platform_security(self, subscriptions: Sequence[Subscription]) -> dict[str, Any]:
        """基盤全体の推奨事項と、基盤全体の適用除外（基盤管理者の画面）。

        推奨事項は、満たしていないサブスクリプションの多い順（重大度の高い順の中で）。
        `subscriptions` は、サブスクリプションの呼び名に使う。
        """
        language = i18n.current()

        def load() -> dict[str, Any]:
            with ThreadPoolExecutor(max_workers=2) as pool:
                exempted = pool.submit(self._platform_exemptions, language)
                rows = self._graph(PLATFORM_SECURITY_QUERY)
            texts = self._texts({row["key"] for row in rows}, language)
            benchmark = self._benchmark()
            found = []
            for row in rows:
                text = texts.get(row["key"], {})
                guid = row["definition"].rsplit("/", 1)[-1]
                found.append(
                    {
                        "key": row["key"],
                        "title": text.get("title") or row["title"],
                        "severity": row["severity"],
                        "description": plain(text.get("description") or row["description"]),
                        "mcsb": guid if guid in benchmark else "",
                        "resources": row["resources"],
                        "subscriptions": sorted(row["subscriptions"]),
                    }
                )
            found.sort(
                key=lambda item: (
                    _SEVERITY.get(item["severity"], 3),
                    -len(item["subscriptions"]),
                    -item["resources"],
                )
            )
            return {"recommendations": found, "exemptions": exempted.result()}

        found = self._remembered.get(("platform-security", language), load)
        names = {item.id: item.display_name for item in subscriptions}
        return {
            **found,
            "recommendations": [
                {
                    **item,
                    "subscriptions": [
                        {"id": sid, "name": names.get(sid, sid)} for sid in item["subscriptions"]
                    ],
                }
                for item in found["recommendations"]
            ],
        }

    def compliance(self, subscription: Subscription) -> dict[str, Any]:
        """ポリシーの非準拠と、いま効いている適用除外。ポリシーの定義の名前は、画面の言語。"""
        language = i18n.current()
        definition = services.with_exemptions(
            subscription.landing_zone, self._landing_zones().get(subscription.landing_zone, {})
        )
        # 適用除外は、払い出しの定義に書いたもののうち、期限が来ていないもの。
        active = [dict(item) for item in exemptions.active(definition, exemptions.today())]
        # MCSB のポリシーを書いたものには、ポリシーの名前を添える。
        names = self._names(
            {_definition_id(guid) for item in active for guid in item.get("mcsb", [])}, language
        )
        for item in active:
            if "mcsb" in item:
                item["titles"] = [
                    names[_definition_id(guid)]["title"] or guid for guid in item["mcsb"]
                ]
        return {"groups": self._noncompliant(subscription.id, language), "exemptions": active}

    def _noncompliant(self, subscription_id: str, language: Language) -> list[dict[str, Any]]:
        """割り当てごとにまとめた非準拠。止めるもの（拒否）を先に。"""

        def load() -> list[dict[str, Any]]:
            rows = self._arm.graph(NONCOMPLIANT_QUERY, subscriptions=[subscription_id])
            assignments = self._assignments()
            definitions = self._names({row["definition"] for row in rows}, language)
            groups: dict[str, dict[str, Any]] = {}
            for row in rows:
                assignment_id = (
                    f"{row['scope']}/providers/Microsoft.Authorization/policyAssignments/"
                    f"{row['assignment']}"
                ).lower()
                assigned = assignments.get(assignment_id, {})
                group = groups.setdefault(
                    assignment_id,
                    {
                        "name": row["assignment"],
                        "title": assigned.get("title") or row["assignment"],
                        "description": assigned.get("description", ""),
                        # 適用除外の申請に書く形（<管理グループ>/<割り当ての名前>）。
                        # 基盤が割り当てたものでなければ、空文字（申請では除外できない）。
                        "exemptable": self._exemptable(row["scope"], row["assignment"]),
                        "items": [],
                    },
                )
                definition = definitions.get(row["definition"], {})
                group["items"].append(
                    {
                        "reference": row["reference"],
                        "title": definition.get("title") or row["reference"] or row["assignment"],
                        "description": definition.get("description", ""),
                        "effect": row["effect"],
                        "message": _message(assigned.get("messages"), row["reference"]),
                        "total": row["total"],
                        "resources": sorted(row["resources"]),
                    }
                )
            for group in groups.values():
                group["items"].sort(
                    key=lambda item: (_EFFECT.get(item["effect"], 2), -item["total"])
                )
            return sorted(
                groups.values(),
                key=lambda group: (_EFFECT.get(group["items"][0]["effect"], 2), group["title"]),
            )

        return self._remembered.get(("compliance", subscription_id, language), load)

    def advisor(self, subscription_id: str) -> dict[str, Any]:
        """Azure Advisor の推奨事項。セキュリティの分は、セキュリティの画面に出るので、除く。

        Advisor の文は、Resource Graph が返す英語のまま。種類の名前だけを、画面の言語にする。
        """

        def load() -> list[dict[str, Any]]:
            found: dict[tuple[str, str], dict[str, Any]] = {}
            for row in self._arm.graph(ADVISOR_QUERY, subscriptions=[subscription_id]):
                item = found.setdefault(
                    (row["category"], row["problem"]),
                    {
                        "category": row["category"],
                        "impact": row["impact"],
                        "problem": row["problem"],
                        "solution": row["solution"],
                        "learn": row["learn"],
                        "resources": [],
                    },
                )
                if row["resource"]:
                    item["resources"].append(row["resource"])
            return list(found.values())

        categories = _advisor_categories()
        found = [
            {**item, "category": categories.get(item["category"], item["category"])}
            for item in self._remembered.get(("advisor", subscription_id), load)
        ]
        return {
            "recommendations": sorted(
                found, key=lambda item: (_SEVERITY.get(item["impact"], 3), item["category"])
            )
        }

    def risks(self, policies: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        """サブスクリプションごとの、リスクの高い項目（定期通知の対象）。

        Defender for Cloud の重大度「高」の推奨事項と、`policies`（<管理グループ>/
        <割り当ての名前>）の非準拠。項目は `kind`（security か policy）、`key`、`title`、
        `total`（該当するリソースの数）。

        推奨事項の `title` は、いまの言語。`titles` に、言語ごとの名前も添える（定期通知は
        日本語で動き、お知らせは、読む人の言語で出すため）。ポリシーの割り当ての名前は、
        Azure にある名前のままなので、言語によらない。
        """
        with ThreadPoolExecutor(max_workers=2) as pool:
            high, counts = pool.map(self._graph, (HIGH_QUERY, ASSIGNMENT_COUNT))
        keys = {row["key"] for row in high}
        texts = {language: self._texts(keys, language) for language in i18n.LANGUAGES}
        found: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in high:
            titles = {
                language: texts[language].get(row["key"], {}).get("title") or row["title"]
                for language in i18n.LANGUAGES
            }
            found[row["subscriptionId"]].append(
                {
                    "kind": "security",
                    "key": row["key"],
                    "title": titles[i18n.current()],
                    "titles": titles,
                    "total": row["total"],
                }
            )
        wanted = set(policies)
        assignments = self._assignments() if wanted else {}
        for row in counts:
            name = self._exemptable(row["scope"], row["assignment"])
            if name not in wanted:
                continue
            assignment_id = (
                f"{row['scope']}/providers/Microsoft.Authorization/policyAssignments/"
                f"{row['assignment']}"
            ).lower()
            title = assignments.get(assignment_id, {}).get("title") or row["assignment"]
            found[row["subscriptionId"]].append(
                {"kind": "policy", "key": name, "title": title, "total": row["total"]}
            )
        return dict(found)

    # --- 内部 -----------------------------------------------------------------

    def _graph(self, query: str) -> list[dict[str, Any]]:
        return self._arm.graph(query, management_groups=[self._root])

    def _assignments(self) -> dict[str, dict[str, Any]]:
        def load() -> dict[str, dict[str, Any]]:
            return {row["id"]: row for row in self._graph(ASSIGNMENTS_QUERY)}

        return self._remembered.get("assignments", load)

    def platform_exemptions(self) -> list[dict[str, Any]]:
        """基盤全体の、MCSB の適用除外（管理グループに置いたもの）。台帳と、管理者の画面で使う。

        ポリシーの名前は、画面の言語。
        """
        return self._platform_exemptions(i18n.current())

    def _platform_exemptions(self, language: Language) -> list[dict[str, Any]]:
        return self._remembered.get(
            ("platform-exemptions", language),
            lambda: self._benchmark_exemptions(self._graph(BENCHMARK_EXEMPTIONS_QUERY), language),
        )

    def policy_titles(self, guids: set[str]) -> dict[str, str]:
        """ポリシーの定義の名前（GUID）から、画面の言語の表示名。読めないものは、GUID のまま。"""
        found = self._names({_definition_id(guid) for guid in guids}, i18n.current())
        return {guid: found[_definition_id(guid)]["title"] or guid for guid in guids}

    def _names(self, definition_ids: set[str], language: Language) -> dict[str, dict[str, str]]:
        """ポリシーの定義の、`language` での表示名と説明。"""
        arm = self._speaking[language]

        def read(definition_id: str) -> dict[str, str]:
            def load() -> dict[str, str]:
                found = arm.get_or_none(definition_id, POLICY_DEFINITION_API)
                properties = (found or {}).get("properties", {})
                return {
                    "title": properties.get("displayName", ""),
                    "description": properties.get("description", ""),
                }

            return self._definitions.get((definition_id, language), load)

        wanted = sorted(definition_ids)
        with ThreadPoolExecutor(max_workers=8) as pool:
            return dict(zip(wanted, pool.map(read, wanted), strict=True))

    def _texts(self, keys: set[str], language: Language) -> dict[str, dict[str, str]]:
        """推奨事項の、`language` での名前・説明・対策の手順。訳がないものは、空の文字列。"""
        arm = self._speaking[language]

        def read(key: str) -> dict[str, str]:
            def load() -> dict[str, str]:
                found = arm.get_or_none(
                    f"/providers/Microsoft.Security/assessmentMetadata/{key}",
                    ASSESSMENT_METADATA_API,
                )
                properties = (found or {}).get("properties", {})
                return {
                    "title": properties.get("displayName", ""),
                    "description": properties.get("description", ""),
                    "remediation": properties.get("remediationDescription", ""),
                }

            return self._definitions.get(("assessment", key, language), load)

        wanted = sorted(keys)
        with ThreadPoolExecutor(max_workers=8) as pool:
            return dict(zip(wanted, pool.map(read, wanted), strict=True))

    def benchmark(self) -> frozenset[str]:
        """MCSB（どれかの版）にある、ポリシーの定義の名前（GUID、小文字）。申請の確かめに使う。"""
        return self._benchmark()

    def _benchmark(self) -> frozenset[str]:
        """MCSB（どれかの版）にある、ポリシーの定義の名前（GUID、小文字）。"""
        return frozenset(guid for members in self._members().values() for guid in members.values())

    def _members(self) -> dict[str, dict[str, str]]:
        """MCSB の版ごとの、参照 ID（小文字）=> ポリシーの定義の名前（GUID、小文字）。"""

        def load() -> dict[str, dict[str, str]]:
            found: dict[str, dict[str, str]] = {}
            for version in naming.BENCHMARK:
                initiative = self._arm.get_or_none(
                    naming.benchmark_initiative_id(version), POLICY_SET_DEFINITION_API
                )
                found[version] = {
                    policy["policyDefinitionReferenceId"].lower(): policy["policyDefinitionId"]
                    .rsplit("/", 1)[-1]
                    .lower()
                    for policy in (initiative or {})
                    .get("properties", {})
                    .get("policyDefinitions", [])
                }
            return found

        return self._definitions.get("benchmark", load)

    def _benchmark_exemptions(
        self, rows: Sequence[Mapping[str, Any]], language: Language
    ) -> list[dict[str, Any]]:
        """基盤全体の、MCSB の適用除外。版（-v1、-v2）をまとめて、1 つにする。

        `origin` は、どこで決めたものか。auto（ALZ の割り当てと重なるもの。自動）、
        design（基盤の設計。config/policy.yaml）、added（基盤管理者の申請。config/settings.yaml）。
        """
        members = self._members()
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            version = next(
                (
                    version
                    for version, (assignment, _) in naming.BENCHMARK.items()
                    if row["assignment"].endswith(f"/{assignment.lower()}")
                ),
                None,
            )
            if version is None:
                continue
            name = row["name"].removesuffix(f"-{version}")
            group = row["id"].split("/providers/microsoft.authorization/")[0].rsplit("/", 1)[-1]
            item = found.setdefault(
                (group, name),
                {
                    "name": name,
                    "scope": "root" if group == self._root else group.removeprefix(self._prefix),
                    "category": row["category"],
                    "reason": row["description"],
                    "origin": (
                        "auto"
                        if name == "alz-overlap"
                        else "design"
                        if name in self._designed
                        else "added"
                    ),
                    "versions": [],
                    "policies": set(),
                },
            )
            item["versions"].append(version)
            item["policies"].update(
                members.get(version, {}).get(reference.lower(), reference)
                for reference in row["references"] or []
            )
        titles = self._names(
            {_definition_id(guid) for item in found.values() for guid in item["policies"]},
            language,
        )
        order = {"added": 0, "design": 1, "auto": 2}
        return sorted(
            (
                {
                    **item,
                    "versions": sorted(item["versions"]),
                    "policies": sorted(
                        (
                            {"id": guid, "title": titles[_definition_id(guid)]["title"] or guid}
                            for guid in item["policies"]
                        ),
                        key=lambda policy: policy["title"],
                    ),
                }
                for item in found.values()
            ),
            key=lambda item: (order[item["origin"]], item["scope"] != "root", item["name"]),
        )

    def _exemptable(self, scope: str, assignment: str) -> str:
        group = scope.rsplit("/", 1)[-1]
        if "/managementgroups/" not in scope.lower():
            return ""
        if group == self._root:
            return f"root/{assignment}"
        return (
            f"{group.removeprefix(self._prefix)}/{assignment}"
            if group.startswith(self._prefix)
            else ""
        )


def _control(name: str) -> str:
    """コントロール（セキュアスコアの点数のまとまり）の名前。組み込みのものは、日本語に訳す。

    Azure は英語でしか返さないので、英語ではそのまま。
    """
    controls = pick(
        {
            "ja": {
                "Apply adaptive application control": "適応型アプリケーション制御を適用する",
                "Apply system updates": "システムの更新を適用する",
                "Enable MFA": "多要素認証を有効にする",
                "Enable auditing and logging": "監査とログ記録を有効にする",
                "Enable encryption at rest": "保存時の暗号化を有効にする",
                "Enable endpoint protection": "エンドポイントの保護を有効にする",
                "Enable enhanced security features": "強化されたセキュリティ機能を有効にする",
                "Encrypt data in transit": "転送中のデータを暗号化する",
                "Implement security best practices": "セキュリティのベストプラクティスを実践する",
                "Manage access and permissions": "アクセスと権限を管理する",
                "Protect applications against DDoS attacks": "アプリケーションを DDoS 攻撃から守る",
                "Remediate security configurations": "セキュリティの構成を直す",
                "Remediate vulnerabilities": "脆弱性を直す",
                "Restrict unauthorized network access": (
                    "許可していないネットワークアクセスを制限する"
                ),
                "Secure management ports": "管理用のポートを守る",
            },
            "en": {},
        }
    )
    return controls.get(name, name)


def _advisor_categories() -> dict[str, str]:
    """Azure Advisor の種類（Resource Graph の値）から、画面に出す名前。"""
    return pick(
        {
            "ja": {
                "Cost": "費用",
                "HighAvailability": "信頼性",
                "Performance": "性能",
                "OperationalExcellence": "運用",
            },
            "en": {
                "Cost": "Cost",
                "HighAvailability": "Reliability",
                "Performance": "Performance",
                "OperationalExcellence": "Operational excellence",
            },
        }
    )


def _definition_id(guid: str) -> str:
    return f"/providers/microsoft.authorization/policydefinitions/{guid.lower()}"


def plain(html: str) -> list[str]:
    """Azure の説明文（HTML）を、行の並びにする。箇条書きは、行の頭に「・」を付ける。"""
    reader = _Lines()
    reader.feed(html or "")
    reader.close()
    return reader.lines()


_BREAKS = frozenset({"br", "p", "div", "ol", "ul", "li"})


class _Lines(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._found: list[str] = [""]

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _BREAKS:
            self._found.append("・" if tag == "li" else "")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BREAKS:
            self._found.append("")

    def handle_data(self, data: str) -> None:
        self._found[-1] += data

    def lines(self) -> list[str]:
        cleaned = (" ".join(line.split()) for line in self._found)
        return [line for line in cleaned if line not in ("", "・")]


def _score(row: Mapping[str, Any]) -> dict[str, float]:
    return {"current": row["current"], "max": row["max"]}


def _percentage(row: Mapping[str, Any]) -> int | None:
    """スコア（%）。採点できるものが 1 つもなければ None。"""
    return round(row["current"] / row["max"] * 100) if row["max"] else None


def _message(messages: Any, reference: str) -> str:
    """割り当てに書いてある、非準拠のときのメッセージ。ポリシーごとのものがあれば、それを使う。"""
    found = {
        (message.get("policyDefinitionReferenceId") or ""): message.get("message", "")
        for message in messages or []
    }
    return str(found.get(reference) or found.get("", ""))
