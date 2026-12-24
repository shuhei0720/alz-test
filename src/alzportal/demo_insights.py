"""見本のデータのうち、費用、セキュリティ、準拠、推奨事項。Azure の代わりに答える中身。

金額は、日付から決まる（同じ日に聞けば、同じ答え）。文は、Azure が返すものと同じく英語で、
説明には HTML が混じる。推奨事項とポリシーの定義の文は、本物と同じく、頼まれた言語
（Accept-Language）で返す。訳は日本語だけ。
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from alzkit import naming
from alzportal import i18n
from alzportal.i18n import Language, pick

SALES = "aaaaaaaa-0000-4000-8000-000000000001"
DATA_LAB = "aaaaaaaa-0000-4000-8000-000000000002"
RECRUIT = "aaaaaaaa-0000-4000-8000-000000000003"

# 払い出したサブスクリプションのリソース。(リソースグループ、種類と名前、サービス、1 日の費用、タグ)
_RESOURCES: dict[str, list[tuple[str, str, str, float, dict[str, str]]]] = {
    SALES: [
        (
            "rg-sales-app",
            "microsoft.web/sites/app-sales",
            "Azure App Service",
            310,
            {"env": "prod"},
        ),
        (
            "rg-sales-app",
            "microsoft.web/sites/app-sales-stg",
            "Azure App Service",
            95,
            {"env": "staging"},
        ),
        (
            "rg-sales-data",
            "microsoft.sql/servers/sql-sales/databases/sales",
            "SQL Database",
            380,
            {"env": "prod"},
        ),
        ("rg-sales-data", "microsoft.storage/storageaccounts/stsalesdoc", "Storage", 42, {}),
        ("rg-sales-ops", "microsoft.insights/components/appi-sales", "Azure Monitor", 28, {}),
    ],
    DATA_LAB: [
        (
            "rg-lab-compute",
            "microsoft.compute/virtualmachines/vm-batch-01",
            "Virtual Machines",
            1450,
            {"env": "prod", "team": "analytics"},
        ),
        (
            "rg-lab-compute",
            "microsoft.compute/virtualmachines/vm-batch-02",
            "Virtual Machines",
            1280,
            {"env": "prod", "team": "analytics"},
        ),
        (
            "rg-lab-store",
            "microsoft.storage/storageaccounts/stlabraw",
            "Storage",
            260,
            {"team": "analytics"},
        ),
        (
            "rg-lab-store",
            "microsoft.databricks/workspaces/dbw-lab",
            "Azure Databricks",
            190,
            {"team": "analytics"},
        ),
    ],
    RECRUIT: [
        ("rg-recruit-web", "microsoft.web/staticsites/stapp-recruit", "Azure App Service", 0, {}),
        ("rg-recruit-web", "microsoft.cdn/profiles/afd-recruit", "Azure Front Door", 240, {}),
        ("rg-recruit-web", "microsoft.storage/storageaccounts/strecruitimg", "Storage", 18, {}),
    ],
}

# 基盤用と常設部分用のサブスクリプション。役割から、
# (リソースグループ、種類と名前、サービス、1 日の費用)。
_PLATFORM: dict[str, list[tuple[str, str, str, float]]] = {
    "management": [
        (
            "rg-alz-management",
            "microsoft.operationalinsights/workspaces/law-alz",
            "Log Analytics",
            58,
        ),
        ("rg-alz-management", "microsoft.storage/storageaccounts/stalzlogs", "Storage", 9),
    ],
    "connectivity": [
        (
            "rg-alz-network",
            "microsoft.network/networkmanagers/avnm-alz",
            "Virtual Network Manager",
            32,
        ),
        ("rg-alz-dns", "microsoft.network/privatednszones/zones", "Azure DNS", 14),
    ],
    "security": [("", "", "Microsoft Defender for Cloud", 21)],
    "control-plane": [
        ("rg-alz-portal", "microsoft.app/containerapps/ca-alz-portal", "Azure Container Apps", 0),
        ("rg-alz-portal", "microsoft.storage/storageaccounts/stalzportal", "Storage", 4),
        ("rg-alz-portal", "microsoft.keyvault/vaults/kv-alz-portal", "Key Vault", 2),
    ],
}

_SCORES = {SALES: (31.0, 50.0), DATA_LAB: (18.0, 40.0), RECRUIT: (24.0, 30.0)}

# 推奨事項のもとになる、MCSB のポリシーの定義の名前。
SHARED_KEY = "8c6a50c6-9ffd-4ae7-986f-5fa6111f9a54"
LATEST_TLS = "f0e6e85b-9b9f-4a4b-b67b-f730d42f1b0b"
APP_LOGS = "91a78b24-f231-4a8a-8da9-02c35b2b6510"
CUSTOM_RBAC = "a451c1ef-c6ca-483d-87ed-f49761e3ffb5"
SUBNET_NSG = "e71308d3-144b-4262-b144-efdc3cc90517"

# MCSB のイニシアティブの中身。版 => (ポリシーの定義の名前、参照 ID)。
# v1 のものは、すべて v2 にもある。
_BENCHMARK = {
    "v1": [
        (SHARED_KEY, "storageAccountsShouldPreventSharedKeyAccess"),
        (SUBNET_NSG, "subnetsShouldBeAssociatedWithANetworkSecurityGroupMonitoring"),
    ],
    "v2": [
        (SHARED_KEY, "storageShouldPreventSharedKeyAccessMonitoring"),
        (LATEST_TLS, "appServiceLatestTlsMonitoring"),
        (APP_LOGS, "appServiceResourceLogsMonitoring"),
        (CUSTOM_RBAC, "useRbacRulesMonitoring"),
        (SUBNET_NSG, "subnetsAssociatedWithNsgMonitoring"),
    ],
}


def _platform_exemptions() -> list[tuple[str, str, str, list[str]]]:
    """基盤全体の、MCSB の適用除外（policy スタックが、最上位の管理グループに作る）。

    (名前、区分、理由、ポリシーの定義の名前)。名前の後ろに、版（-v1、-v2）が付く。
    理由は、基盤の設定（config/policy.yaml）に書いたもの。データなので、訳さない。
    """
    return [
        (
            "alz-overlap",
            "mitigated",
            "ALZ の割り当てと同じポリシー。違反は、ALZ の割り当ての非準拠として出る。",
            [SUBNET_NSG],
        ),
        (
            "custom-roles",
            "waiver",
            "基盤は、権限を最小にするため、自前のカスタムロール（alz-*）を使う。",
            [CUSTOM_RBAC],
        ),
    ]


_ASSESSMENTS = [
    {
        "key": "1c5de8e1-f68d-6a17-e0d2-ec259c42768c",
        "title": "Storage accounts should prevent shared key access",
        "severity": "high",
        "description": (
            "Audit requirement of Azure Active Directory (Azure AD) to authorize requests for "
            "your storage account. <br><br>By default, requests can be authorized with either "
            "Azure Active Directory credentials, or by using the account access key."
        ),
        "remediation": (
            'To prevent shared key access:<ol type="1"><li>Go to the storage account.</li>'
            "<li>Under <b>Settings</b>, select <b>Configuration</b>.</li>"
            "<li>Set <b>Allow storage account key access</b> to <b>Disabled</b>.</li></ol>"
        ),
        "control": "Manage access and permissions",
        "definition": SHARED_KEY,
        "resources": {
            SALES: ["rg-sales-data/providers/microsoft.storage/storageaccounts/stsalesdoc"],
            DATA_LAB: ["rg-lab-store/providers/microsoft.storage/storageaccounts/stlabraw"],
        },
    },
    {
        "key": "35f45c95-27cf-4e52-891f-8390d1de5828",
        "title": "Machines should have vulnerability findings resolved",
        "severity": "high",
        "description": "Resolve the findings from the vulnerability assessment on your machines.",
        "remediation": 'Review and remediate the findings in the <a href="x">findings list</a>.',
        "control": "Remediate vulnerabilities",
        # ポリシーのもとがない推奨事項。適用除外は、申請できない。
        "definition": "",
        "resources": {
            DATA_LAB: [
                "rg-lab-compute/providers/microsoft.compute/virtualmachines/vm-batch-01",
                "rg-lab-compute/providers/microsoft.compute/virtualmachines/vm-batch-02",
            ]
        },
    },
    {
        "key": "cdc78c07-02b0-4af0-1cb2-cb7c672a8b0a",
        "title": "App Service apps should use the latest TLS version",
        "severity": "medium",
        "description": "Upgrade to the latest TLS version.",
        "remediation": "Set <b>Minimum TLS version</b> to 1.3 under <b>TLS/SSL settings</b>.",
        "control": "Encrypt data in transit",
        "definition": LATEST_TLS,
        "resources": {
            SALES: [
                "rg-sales-app/providers/microsoft.web/sites/app-sales",
                "rg-sales-app/providers/microsoft.web/sites/app-sales-stg",
            ]
        },
    },
    {
        "key": "00c6d40b-e990-6acf-d4f3-471e747a27c4",
        "title": "Diagnostic logs in App Service should be enabled",
        "severity": "low",
        "description": "Audit enabling of diagnostic logs on the app.",
        "remediation": "Enable <b>Diagnostic settings</b> on the app.",
        # 訳のない推奨事項（_assessment_texts に日本語がない）。日本語でも、英語のまま出る。
        "control": "Enable auditing and logging",
        "definition": APP_LOGS,
        "resources": {
            SALES: ["rg-sales-app/providers/microsoft.web/sites/app-sales-stg"],
            RECRUIT: ["rg-recruit-web/providers/microsoft.web/staticsites/stapp-recruit"],
        },
    },
]

# コントロール。(名前、満点)。いまの点は、満たしていない推奨事項があれば 0。
_CONTROLS = [
    ("Manage access and permissions", 4.0),
    ("Remediate vulnerabilities", 6.0),
    ("Encrypt data in transit", 4.0),
    ("Enable auditing and logging", 1.0),
]


def _assessment_texts() -> dict[str, tuple[str, str, str]]:
    """推奨事項の、いまの言語の（名前、説明、対策の手順）。推奨事項の鍵から。

    見本の Azure が、頼まれた言語で答えるのに使う。英語は、もとの文（_ASSESSMENTS）。
    日本語の訳がないものは、日本語では、ない。
    """
    return pick(
        {
            "ja": {
                "1c5de8e1-f68d-6a17-e0d2-ec259c42768c": (
                    "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある",
                    "ストレージ アカウントへの要求を、Azure Active Directory（Azure AD）で"
                    "承認することを監査します。"
                    "<br><br>既定では、Azure AD の資格情報か、アカウントのアクセス キーで"
                    "承認できます。",
                    '共有キーによるアクセスを禁止するには:<ol type="1">'
                    "<li>ストレージ アカウントを開きます。</li>"
                    "<li><b>設定</b> の <b>構成</b> を選びます。</li>"
                    "<li><b>ストレージ アカウント キーへのアクセスを許可する</b> を"
                    " <b>無効</b> にします。</li></ol>",
                ),
                "35f45c95-27cf-4e52-891f-8390d1de5828": (
                    "マシンでは、脆弱性の検出結果を解決する必要がある",
                    "マシンの脆弱性評価で見つかった問題を解決します。",
                    '<a href="x">検出結果の一覧</a> を確かめて、直します。',
                ),
                "cdc78c07-02b0-4af0-1cb2-cb7c672a8b0a": (
                    "App Service アプリでは、最新の TLS バージョンを使う必要がある",
                    "最新の TLS バージョンに上げます。",
                    "<b>TLS/SSL の設定</b> で、<b>最小 TLS バージョン</b> を 1.3 にします。",
                ),
            },
            "en": {
                item["key"]: (item["title"], item["description"], item["remediation"])
                for item in _ASSESSMENTS
            },
        }
    )


# コントロール。(名前、満点)。いまの点は、満たしていない推奨事項があれば 0。
_CONTROLS = [
    ("Manage access and permissions", 4.0),
    ("Remediate vulnerabilities", 6.0),
    ("Encrypt data in transit", 4.0),
    ("Enable auditing and logging", 1.0),
]


def _definition_texts() -> dict[str, tuple[str, str]]:
    """ポリシーの定義の、いまの言語の（名前、説明）。定義の名前（小文字）から。

    見本の Azure が、本物と同じく、頼まれた言語で答えるのに使う。
    """
    return pick(
        {
            "ja": {
                "deny-subnet-without-nsg": (
                    "サブネットには、ネットワーク セキュリティ グループが必要",
                    "ネットワーク セキュリティ グループのないサブネットの作成を拒否します。",
                ),
                "deny-storage-publicaccess": (
                    "ストレージ アカウントでは、パブリック ネットワーク アクセスを無効にする"
                    "必要がある",
                    "パブリック ネットワーク アクセスを無効にすると、ストレージ アカウントが"
                    "インターネットに公開されなくなり、セキュリティが高まります。",
                ),
                "audit-disks-cmk": (
                    "OS とデータのディスクは、カスタマー マネージド キーで暗号化する必要がある",
                    "マネージド ディスクの保存時の暗号化を、カスタマー マネージド キーで"
                    "管理します。",
                ),
                CUSTOM_RBAC: (
                    "カスタム RBAC ロールの使用状況を監査する",
                    "カスタム RBAC ロールの代わりに、所有者、共同作成者、閲覧者などの"
                    "組み込みロールを使います。",
                ),
                SHARED_KEY: (
                    "ストレージ アカウントでは、共有キーによるアクセスを禁止する必要がある",
                    "ストレージ アカウントへの要求を、Azure AD で承認することを監査します。",
                ),
                SUBNET_NSG: (
                    "サブネットは、ネットワーク セキュリティ グループに関連付ける必要がある",
                    "ネットワーク セキュリティ グループで、サブネットへのアクセスを制限します。",
                ),
            },
            "en": {
                "deny-subnet-without-nsg": (
                    "Subnets should have a Network Security Group",
                    "This policy denies the creation of a subnet without a Network Security Group.",
                ),
                "deny-storage-publicaccess": (
                    "Storage accounts should disable public network access",
                    "Disabling public network access improves security by ensuring that the "
                    "storage account isn't exposed on the public internet.",
                ),
                "audit-disks-cmk": (
                    "OS and data disks should be encrypted with a customer-managed key",
                    "Use customer-managed keys to manage the encryption at rest of your "
                    "managed disks.",
                ),
                CUSTOM_RBAC: (
                    "Audit usage of custom RBAC roles",
                    "Audit built-in roles such as 'Owner, Contributor, Reader' instead of "
                    "custom RBAC roles.",
                ),
                SHARED_KEY: (
                    "Storage accounts should prevent shared key access",
                    "Audit requirement of Azure Active Directory (Azure AD) to authorize "
                    "requests for your storage account.",
                ),
                SUBNET_NSG: (
                    "Subnets should be associated with a Network Security Group",
                    "Protect your subnet from potential threats by restricting access to it "
                    "with a Network Security Group (NSG).",
                ),
            },
        }
    )


# 非準拠。(割り当ての管理グループ、割り当ての名前、定義、参照 ID、効果、
# サブスクリプションごとのリソース)
_NONCOMPLIANT = [
    (
        "landingzones",
        "Deny-Subnet-Without-Nsg",
        "deny-subnet-without-nsg",
        "",
        "deny",
        {SALES: ["rg-sales-app/providers/microsoft.network/virtualnetworks/vnet-old/subnets/a"]},
    ),
    (
        "landingzones",
        "Enforce-GR-Storage0",
        "deny-storage-publicaccess",
        "Deny-Storage-Public",
        "deny",
        {
            SALES: ["rg-sales-data/providers/microsoft.storage/storageaccounts/stsalesdoc"],
            RECRUIT: ["rg-recruit-web/providers/microsoft.storage/storageaccounts/strecruitimg"],
        },
    ),
    (
        "landingzones",
        "Enforce-Encrypt-CMK0",
        "audit-disks-cmk",
        "Deny-OsAndDataDisk-Cmk",
        "audit",
        {
            DATA_LAB: [
                "rg-lab-compute/providers/microsoft.compute/disks/vm-batch-01-os",
                "rg-lab-compute/providers/microsoft.compute/disks/vm-batch-02-os",
            ]
        },
    ),
    # MCSB のもの。準拠には出ない（推奨事項として出る）。
    ("", "Deploy-MCSB2-Monitoring", CUSTOM_RBAC, "useRbacRulesMonitoring", "audit", None),
    (
        "",
        "Deploy-ASC-Monitoring",
        SHARED_KEY,
        "storageAccountsShouldPreventSharedKeyAccess",
        "audit",
        {SALES: ["rg-sales-data/providers/microsoft.storage/storageaccounts/stsalesdoc"]},
    ),
]

# MCSB の割り当ての名前。
_BENCHMARK_ASSIGNMENTS = {assignment for assignment, _ in naming.BENCHMARK.values()}

_ASSIGNMENTS = {
    "Deny-Subnet-Without-Nsg": (
        "Subnets should have a Network Security Group",
        "This policy denies the creation of a subnet without a Network Security Group.",
        "Subnets must have a Network Security Group.",
    ),
    "Enforce-GR-Storage0": (
        "Enforce recommended guardrails for Storage Account",
        "This initiative assignment enables recommended guardrails for Storage Account.",
        "Recommended guardrails must be enforced for Storage Account.",
    ),
    "Enforce-Encrypt-CMK0": (
        "Deny or Audit resources without Encryption with a customer-managed key (CMK)",
        "Deny or Audit resources without Encryption with a customer-managed key (CMK).",
        "",
    ),
    "Deploy-MCSB2-Monitoring": (
        "Microsoft Cloud Security Benchmark v2",
        "The Microsoft cloud security benchmark v2 initiative.",
        "",
    ),
    "Deploy-ASC-Monitoring": (
        "Microsoft Cloud Security Benchmark",
        "The Microsoft cloud security benchmark initiative.",
        "",
    ),
}

_ADVISOR = [
    (
        "Cost",
        "High",
        "Right-size or shutdown underutilized virtual machines",
        "Right-size or shutdown underutilized virtual machines",
        {DATA_LAB: ["rg-lab-compute/providers/microsoft.compute/virtualmachines/vm-batch-02"]},
    ),
    (
        "HighAvailability",
        "Medium",
        "Enable Soft Delete to protect your blob data",
        "Enable Soft Delete to protect your blob data",
        {
            SALES: ["rg-sales-data/providers/microsoft.storage/storageaccounts/stsalesdoc"],
            DATA_LAB: ["rg-lab-store/providers/microsoft.storage/storageaccounts/stlabraw"],
            RECRUIT: ["rg-recruit-web/providers/microsoft.storage/storageaccounts/strecruitimg"],
        },
    ),
    (
        "OperationalExcellence",
        "Low",
        "Create an Azure Service Health alert",
        "Create an Azure Service Health alert",
        {RECRUIT: [""]},
    ),
]


class Insights:
    def __init__(self, root: str, platform: dict[str, str]) -> None:
        self._root = root
        """最上位の管理グループの ID。"""
        self._platform = platform
        """基盤用と常設部分用のサブスクリプション。ID から役割。"""

    def cost(self, subscription_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Cost Management の問い合わせへの答え。"""
        first = date.fromisoformat(body["timePeriod"]["from"][:10])
        last = date.fromisoformat(body["timePeriod"]["to"][:10])
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        resources = self._resources(subscription_id)
        if body["dataset"]["granularity"] == "Daily":
            names = ["Cost", "UsageDate", "Currency"]
            rows = [
                [
                    sum(_amount(base, day, last) for _, _, base in resources),
                    int(day.strftime("%Y%m%d")),
                    "JPY",
                ]
                for day in days
                if resources
            ]
        else:
            names = ["Cost", "BillingMonth", "ResourceId", "ServiceName", "Currency"]
            months = sorted({day.strftime("%Y-%m") for day in days})
            rows = [
                [
                    sum(_amount(base, day, last) for day in days if day.strftime("%Y-%m") == month),
                    f"{month}-01T00:00:00",
                    resource_id,
                    service,
                    "JPY",
                ]
                for month in months
                for resource_id, service, base in resources
            ]
        columns = [{"name": name, "type": "String"} for name in names]
        return {"properties": {"columns": columns, "rows": rows, "nextLink": None}}

    def graph(self, mark: str, subscriptions: list[str]) -> list[dict[str, Any]] | None:
        """Resource Graph の問い合わせへの答え。知らない問い合わせなら None。"""
        every = [*_RESOURCES, *self._platform]
        wanted = subscriptions or every
        found = getattr(self, f"_{mark.replace('-', '_')}", None)
        return found(wanted) if found else None

    def definition(self, definition_id: str, language: Language) -> dict[str, Any] | None:
        """ポリシーの定義の名前と説明。本物と同じく、頼まれた言語（`language`）で返す。"""
        with i18n.using(language):
            found = _definition_texts().get(definition_id.rsplit("/", 1)[-1].lower())
        if found is None:
            return None
        return {"properties": {"displayName": found[0], "description": found[1]}}

    def resources(self) -> dict[str, set[str]]:
        """見本に出てくる、利用者のリソース。サブスクリプションの ID から、
        <リソースグループ>/<プロバイダー>/<種類>/<名前>（小文字。子のリソースは親まで）。"""
        found: dict[str, set[str]] = {}
        sources = [item[-1] for item in _NONCOMPLIANT] + [item[-1] for item in _ADVISOR]
        for resources in sources:
            for subscription_id, rests in (resources or {}).items():
                for rest in rests:
                    group, _, provider = rest.lower().partition("/providers/")
                    top = "/".join(provider.split("/")[:3])
                    found.setdefault(subscription_id, set()).add(f"{group}/{top}")
        return found

    def policy_assignment(self, assignment_id: str) -> dict[str, Any] | None:
        """基盤の割り当て（準拠の見本にあるものと、MCSB）。なければ None。

        中のポリシーの参照 ID が見本にあるものは、基盤のイニシアティブを割り当てたものとする。
        """
        wanted = assignment_id.lower()
        for group, assignment, references in self._assigned():
            found = f"{self._scope(group)}/providers/Microsoft.Authorization/policyAssignments/"
            if f"{found}{assignment}".lower() != wanted:
                continue
            if assignment in self._benchmark_initiatives():
                definition = self._benchmark_initiatives()[assignment]
            elif references:
                definition = self._initiative_id(assignment)
            else:
                definition = f"/providers/Microsoft.Authorization/policyDefinitions/{assignment}"
            return {
                "id": f"{found}{assignment}",
                "name": assignment,
                "properties": {"policyDefinitionId": definition},
            }
        return None

    def _assigned(self) -> list[tuple[str, str, list[str]]]:
        """見本の割り当て。管理グループ（最上位は空）、名前、中のポリシーの参照 ID。"""
        found: dict[tuple[str, str], list[str]] = {}
        for group, assignment, _, reference, *_ in _NONCOMPLIANT:
            references = found.setdefault((group, assignment), [])
            if reference and reference not in references:
                references.append(reference)
        for assignment, _ in naming.BENCHMARK.values():
            found.setdefault(("", assignment), [])
        return [(group, name, references) for (group, name), references in found.items()]

    def _benchmark_initiatives(self) -> dict[str, str]:
        return {
            assignment: naming.benchmark_initiative_id(version)
            for version, (assignment, _) in naming.BENCHMARK.items()
        }

    def _initiative_id(self, assignment: str) -> str:
        return (
            f"{self._scope('')}/providers/Microsoft.Authorization/policySetDefinitions/{assignment}"
        )

    def initiative(self, initiative_id: str) -> dict[str, Any] | None:
        """MCSB のイニシアティブと、見本の割り当ての基盤のイニシアティブ。ほかのものは、ない。"""
        for _, assignment, references in self._assigned():
            if references and self._initiative_id(assignment).lower() == initiative_id.lower():
                policies = [
                    {
                        "policyDefinitionId": f"/providers/Microsoft.Authorization/"
                        f"policyDefinitions/{reference}",
                        "policyDefinitionReferenceId": reference,
                    }
                    for reference in references
                ]
                return {"properties": {"policyDefinitions": policies}}
        guid = initiative_id.rsplit("/", 1)[-1].lower()
        for version, (_, initiative) in naming.BENCHMARK.items():
            if initiative == guid:
                policies = [
                    {
                        "policyDefinitionId": (
                            f"/providers/Microsoft.Authorization/policyDefinitions/{definition}"
                        ),
                        "policyDefinitionReferenceId": reference,
                    }
                    for definition, reference in _BENCHMARK[version]
                ]
                return {"properties": {"policyDefinitions": policies}}
        return None

    def assessment(self, key: str, language: Language) -> dict[str, Any] | None:
        """推奨事項の名前・説明・対策の手順。頼まれた言語（`language`）の訳のないものは、ない。"""
        with i18n.using(language):
            found = _assessment_texts().get(key)
        if found is None:
            return None
        title, description, remediation = found
        return {
            "properties": {
                "displayName": title,
                "description": description,
                "remediationDescription": remediation,
            }
        }

    # --- 費用 -----------------------------------------------------------------

    def _resources(self, subscription_id: str) -> list[tuple[str, str, float]]:
        """このサブスクリプションのリソース。(リソース ID、サービス、1 日の費用)。"""
        role = self._platform.get(subscription_id)
        listed = (
            _PLATFORM[role] if role else [item[:4] for item in _RESOURCES.get(subscription_id, [])]
        )
        return [
            (
                _resource_id(subscription_id, f"{group}/providers/{name}") if name else "",
                service,
                base,
            )
            for group, name, service, base in listed
        ]

    def _tags(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {"id": _resource_id(subscription_id, f"{group}/providers/{name}"), "tags": tags}
            for subscription_id in wanted
            for group, name, _, _, tags in _RESOURCES.get(subscription_id, [])
            if tags
        ]

    # --- セキュリティ ---------------------------------------------------------

    def _scores(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "subscriptionId": subscription_id,
                "current": _SCORES.get(subscription_id, (12.0, 12.0))[0],
                "max": _SCORES.get(subscription_id, (12.0, 12.0))[1],
            }
            for subscription_id in wanted
        ]

    def _unhealthy(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "subscriptionId": subscription_id,
                "severity": severity,
                "total": sum(
                    1
                    for item in _ASSESSMENTS
                    if item["severity"] == severity and subscription_id in item["resources"]
                ),
            }
            for subscription_id in wanted
            for severity in ("high", "medium", "low")
        ]

    def _security(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                **{key: item[key] for key in ("key", "title", "severity")},
                "description": item["description"],
                "remediation": item["remediation"],
                "resource": _resource_id(subscription_id, resource),
                "link": f"portal.azure.com/#blade/Microsoft_Azure_Security/x/{item['key']}",
                "definition": (
                    f"/providers/microsoft.authorization/policydefinitions/{item['definition']}"
                    if item["definition"]
                    else ""
                ),
            }
            for subscription_id in wanted
            for item in _ASSESSMENTS
            for resource in item["resources"].get(subscription_id, [])
        ]

    def _controls(self, wanted: list[str]) -> list[dict[str, Any]]:
        subscription_id = wanted[0]
        return [
            {
                "name": name,
                "current": 0.0 if unhealthy else top,
                "max": top,
                "unhealthy": unhealthy,
                "assessments": [
                    {"id": f"/providers/Microsoft.Security/assessmentMetadata/{item['key']}"}
                    for item in _ASSESSMENTS
                    if item["control"] == name
                ],
            }
            for name, top in _CONTROLS
            for unhealthy in [
                sum(
                    len(item["resources"].get(subscription_id, []))
                    for item in _ASSESSMENTS
                    if item["control"] == name
                )
            ]
        ]

    def _platform_security(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                **{key: item[key] for key in ("key", "title", "severity", "description")},
                "definition": (
                    f"/providers/microsoft.authorization/policydefinitions/{item['definition']}"
                    if item["definition"]
                    else ""
                ),
                "resources": sum(len(item["resources"].get(target, [])) for target in wanted),
                "subscriptions": [target for target in wanted if item["resources"].get(target)],
            }
            for item in _ASSESSMENTS
            if any(item["resources"].get(target) for target in wanted)
        ]

    def _benchmark_exemptions(self, wanted: list[str]) -> list[dict[str, Any]]:
        root = self._scope("").lower()
        return [
            {
                "name": f"{name}-{version}",
                "id": f"{root}/providers/microsoft.authorization/policyexemptions/{name}-{version}",
                "assignment": (
                    f"{root}/providers/microsoft.authorization/policyassignments/"
                    f"{assignment.lower()}"
                ),
                "category": category,
                "description": reason,
                "references": references,
            }
            for name, category, reason, policies in _platform_exemptions()
            for version, (assignment, _) in naming.BENCHMARK.items()
            for references in [[ref for guid, ref in _BENCHMARK[version] if guid in policies]]
            if references
        ]

    def _high(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "subscriptionId": subscription_id,
                "key": item["key"],
                "title": item["title"],
                "total": len(item["resources"][subscription_id]),
            }
            for subscription_id in wanted
            for item in _ASSESSMENTS
            if item["severity"] == "high" and item["resources"].get(subscription_id)
        ]

    # --- 準拠 -----------------------------------------------------------------

    def _scope(self, group: str) -> str:
        name = f"{self._root}-{group}" if group else self._root
        return f"/providers/Microsoft.Management/managementGroups/{name}"

    def _noncompliant(self, wanted: list[str]) -> list[dict[str, Any]]:
        """準拠の画面の非準拠。本物の問い合わせと同じく、MCSB のものを除く。"""
        return [
            row for row in self._states(wanted) if row["assignment"] not in _BENCHMARK_ASSIGNMENTS
        ]

    def _states(self, wanted: list[str]) -> list[dict[str, Any]]:
        """非準拠のすべて（MCSB のものを含む）。"""
        rows = []
        for group, assignment, definition, reference, effect, resources in _NONCOMPLIANT:
            for subscription_id in wanted:
                # リソースを書いていないものは、どこでも、サブスクリプション自体が非準拠。
                found = (
                    [f"/subscriptions/{subscription_id}"]
                    if resources is None
                    else [
                        _resource_id(subscription_id, r) for r in resources.get(subscription_id, [])
                    ]
                )
                if found:
                    rows.append(
                        {
                            "subscriptionId": subscription_id,
                            "assignment": assignment,
                            "scope": self._scope(group),
                            "definition": (
                                f"/providers/microsoft.authorization/policydefinitions/{definition}"
                            ),
                            "reference": reference,
                            "effect": effect,
                            "resources": found,
                            "total": len(found),
                        }
                    )
        return rows

    def _noncompliant_count(self, wanted: list[str]) -> list[dict[str, Any]]:
        rows = self._noncompliant(wanted)
        return [
            {
                "subscriptionId": subscription_id,
                "total": sum(1 for row in rows if row["subscriptionId"] == subscription_id),
            }
            for subscription_id in wanted
        ]

    def _assignment_count(self, wanted: list[str]) -> list[dict[str, Any]]:
        found: dict[tuple[str, str, str], set[str]] = {}
        for row in self._states(wanted):
            key = (row["subscriptionId"], row["scope"], row["assignment"])
            found.setdefault(key, set()).update(row["resources"])
        return [
            {"subscriptionId": sub, "scope": scope, "assignment": name, "total": len(resources)}
            for (sub, scope, name), resources in found.items()
        ]

    def _assignments(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "id": (
                    f"{self._scope(group)}/providers/Microsoft.Authorization/policyAssignments/"
                    f"{assignment}"
                ).lower(),
                "title": _ASSIGNMENTS[assignment][0],
                "description": _ASSIGNMENTS[assignment][1],
                "messages": (
                    [{"message": _ASSIGNMENTS[assignment][2]}]
                    if _ASSIGNMENTS[assignment][2]
                    else None
                ),
            }
            for group, assignment, *_ in _NONCOMPLIANT
        ]

    # --- Advisor --------------------------------------------------------------

    def _advisor(self, wanted: list[str]) -> list[dict[str, Any]]:
        return [
            {
                "subscriptionId": subscription_id,
                "category": category,
                "impact": impact.lower(),
                "problem": problem,
                "solution": solution,
                "resource": _resource_id(subscription_id, resource) if resource else "",
                "learn": "",
            }
            for category, impact, problem, solution, resources in _ADVISOR
            for subscription_id in wanted
            for resource in resources.get(subscription_id, [])
        ]

    def _advisor_count(self, wanted: list[str]) -> list[dict[str, Any]]:
        rows = self._advisor(wanted)
        return [
            {
                "subscriptionId": subscription_id,
                "total": sum(1 for row in rows if row["subscriptionId"] == subscription_id),
            }
            for subscription_id in wanted
        ]


def score_history(today: date) -> list[tuple[str, str, int]]:
    """これまでの定期通知が残した、セキュアスコア（%）。(サブスクリプション ID、日付、スコア)。

    週 1 回、8 週分。少しずつ上がってきて、今日の値（_SCORES）につながる。
    """
    found = []
    for subscription_id, (current, top) in _SCORES.items():
        now = round(current / top * 100)
        for weeks in range(8, 0, -1):
            day = today - timedelta(weeks=weeks)
            found.append((subscription_id, day.isoformat(), max(now - weeks * 3 + weeks % 2, 0)))
    return found


PREVIOUS_NOTICE = (SALES, _ASSESSMENTS[0]["key"])
"""前回の定期通知に、すでに出ていた項目。今回の通知で「新しい」に数えない。"""


def _resource_id(subscription_id: str, rest: str) -> str:
    return f"/subscriptions/{subscription_id}/resourcegroups/{rest}"


def _amount(base: float, day: date, last: date) -> float:
    """その日の費用。日によって、少し上下する。最後の日（今日）は、まだ途中。"""
    wave = 1 + 0.12 * math.sin(day.toordinal())
    return round(base * wave * (0.4 if day == last else 1.0), 2)
