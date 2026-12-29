"""見本の設定。払い出しの定義、基盤の設定、種まきの結果と、それを置いたリポジトリ。"""

from __future__ import annotations

import shutil
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import yaml

from alzkit import config, exemptions
from alzkit.config import Platform
from alzkit.paths import RepoPaths
from alzportal.demo_insights import CUSTOM_RBAC
from alzportal.demo_teams import TEAMS


def _landing_zones() -> dict[str, dict[str, Any]]:
    """払い出しの定義（config/landing-zones/ に当たるもの）。

    見本の GitHub の `main` に、はじめからある。利用者の申請の中身なので、訳さない。
    """
    return {
        "sales-portal": {
            "display_name": "営業ポータル",
            "owner": "sato@example.com",
            "management_group": "corp",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000001",
            "budget": 30000,
            "access": [
                {
                    "principal_id": "11111111-1111-4111-8111-111111111111",
                    "principal_type": "User",
                    "role": "owner",
                },
                # チームのアプリ（GitHub Actions から動く）に、共同作成者のロールが付く。
                {"application": "sales-portal/web", "role": "contributor"},
                # チーム（demo_teams.TEAMS）のメンバーに、共同作成者のロールが付く。
                {"team": "sales-portal", "role": "contributor"},
            ],
            "private_dns_zones": ["sales-portal.internal"],
            # ファイアウォールの穴あけ。ファイアウォールのある構成（production）で効く。
            "firewall_rules": [
                {
                    "name": "payment-api",
                    "description": "決済サービスの API を呼ぶ",
                    "type": "application",
                    "fqdns": ["api.payment.example.com"],
                },
                {
                    "name": "partner-sftp",
                    "description": "取引先の SFTP サーバーへ、受注のデータを送る",
                    "type": "network",
                    "protocols": ["TCP"],
                    "addresses": ["203.0.113.10"],
                    "ports": ["22"],
                },
            ],
            "networks": {
                "japaneast": {
                    "size": 24,
                    "subnets": [
                        {"name": "snet-app", "size": 26},
                        {"name": "snet-data", "size": 27},
                    ],
                }
            },
            "exemptions": [
                {
                    "name": "disks-without-customer-key",
                    "assignment": "landingzones/Enforce-Encrypt-CMK0",
                    "policies": ["Deny-OsAndDataDisk-Cmk"],
                    "category": "waiver",
                    "reason": (
                        "検証用で、守るべきデータを置かない。Azure が管理する鍵で暗号化する。"
                    ),
                    # 期限は、いつ動かしても、半年先。
                    "expires": (exemptions.today() + timedelta(days=180)).isoformat(),
                },
                # 期限のないもの。外す申請をするまで効く。
                {
                    "name": "gateway-subnet-without-nsg",
                    "assignment": "landingzones/Deny-Subnet-Without-Nsg",
                    "resource_group": "rg-sales-network",
                    "category": "mitigated",
                    "reason": (
                        "ゲートウェイ用のサブネットには NSG を付けられない。"
                        "通信はファイアウォールで絞っている。"
                    ),
                },
                # MCSB のポリシー（セキュリティの画面から申請したもの）。
                # v1 と v2 の割り当てに、まとめて掛かる。
                {
                    "name": "custom-roles",
                    "mcsb": [CUSTOM_RBAC],
                    "category": "waiver",
                    "reason": (
                        "アプリの配布だけを許す、狭いカスタムロールを使う。中身は基盤管理者が確かめた。"
                    ),
                },
            ],
            # 買った予約。申請では、変えることも消すこともできない。
            "purchases": [
                {
                    "name": "web-vms",
                    "resource_type": "VirtualMachines",
                    "sku": "Standard_D2s_v5",
                    "location": "japaneast",
                    "quantity": 2,
                    "term": "P1Y",
                    "billing": "monthly",
                    "reason": (
                        "Web サーバー 2 台を、1 年は止めずに動かす。従量課金より 4 割ほど安い。"
                    ),
                }
            ],
        },
        "data-lab": {
            "display_name": "データ分析基盤",
            "owner": "sato@example.com",
            "management_group": "corp",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000002",
            "budget": 80000,
            "access": [
                {
                    "principal_id": "11111111-1111-4111-8111-111111111111",
                    "principal_type": "User",
                    "role": "reader",
                }
            ],
            "networks": {
                "japanwest": {"size": 24, "subnets": [{"name": "snet-batch", "size": 25}]}
            },
        },
        "recruit-site": {
            "display_name": "採用サイト",
            "owner": "suzuki@example.com",
            "management_group": "online",
            "subscription_id": "aaaaaaaa-0000-4000-8000-000000000003",
            "budget": 15000,
            "access": [
                {
                    "principal_id": "22222222-2222-4222-8222-222222222222",
                    "principal_type": "User",
                    "role": "contributor",
                }
            ],
            # online のスポークは、ハブにつながない。
            "networks": {"japaneast": {"size": 26, "subnets": [{"name": "snet-web", "size": 27}]}},
            # 期限の近いもの（お知らせに出る）。期限は、いつ動かしても 20 日先。
            "exemptions": [
                {
                    "name": "campaign-site-without-cmk",
                    "assignment": "landingzones/Enforce-Encrypt-CMK0",
                    "category": "waiver",
                    "reason": "採用キャンペーンの間だけ置く、静的なサイト。期限で終える。",
                    "expires": (exemptions.today() + timedelta(days=20)).isoformat(),
                }
            ],
        },
    }


LANDING_ZONES = _landing_zones()

PROFILE = "free"
"""見本のプロファイル。基盤の設定で選んだものによらず、見本は、いつもこの構成で動く。"""

MAIL_ENDPOINT = "https://demo.japan.communication.azure.com"

MAIL_SENDER = "DoNotReply@demo.azurecomm.net"

DEMO_POLICIES = ("landingzones/Enforce-GR-Storage0",)
"""見本で、定期通知が非準拠を知らせるポリシー（重要と定めたもの）。"""


def _platform_file() -> dict[str, Any]:
    """基盤の決まった値（config/platform.yaml に当たるもの）。どこのテナントでもない値。"""
    return {
        "root_id": "alz",
        "root_display_name": "Azure Landing Zones",
        "tenant_id": "bbbbbbbb-0000-4000-8000-000000000000",
        "user_domain": "example.com",
        "new_subscriptions": True,
        "subscriptions": {
            "management": "bbbbbbbb-0000-4000-8000-000000000001",
            "connectivity": "bbbbbbbb-0000-4000-8000-000000000002",
            "security": "bbbbbbbb-0000-4000-8000-000000000003",
        },
        "control_plane": {"subscription_id": "bbbbbbbb-0000-4000-8000-000000000004"},
        "github": {
            "owner": "contoso",
            "owner_id": 1000001,
            "repository": "alz-platform",
            "repository_id": 1000002,
        },
    }


SEED = {
    "plan_client_id": "bbbbbbbb-0000-4000-8000-000000000011",
    "portal_client_id": "bbbbbbbb-0000-4000-8000-000000000012",
    "portal_hostname": "ca-alz-portal.demo.japaneast.azurecontainerapps.io",
    "region": "japaneast",
    "region_short_name": "jpe",
}
"""種まきの結果（config/seed.yaml に当たるもの）。"""


def _settings() -> dict[str, Any]:
    """基盤の設定（config/settings.yaml に当たるもの）。

    見本は、リポジトリの設定を使わない。運用で設定を変えても、見本の画面は変わらない。
    基盤管理者が申請で書く中身なので、訳さない。
    """
    return {
        "regions": {
            "japaneast": {"role": "primary", "short_name": "jpe", "address_space": "10.10.0.0/16"},
            "japanwest": {
                "role": "secondary",
                "short_name": "jpw",
                "address_space": "10.20.0.0/16",
            },
        },
        "reservations": [
            {
                "name": "onprem-osaka",
                "prefix": "10.10.252.0/22",
                "description": "大阪の事業所で使っている範囲",
            }
        ],
        "custom_dns_suffixes": ["internal"],
        "budgets": {
            "management": 3000,
            "connectivity": 5000,
            "security": 1000,
            "control_plane": 5000,
        },
        # 設定の検証（CI と同じ、厳しい検証）は、仮のメールアドレス（.example など）を誤りにする。
        # 検証のもとに置くこのファイルには、検証を通る宛先を書く。画面と申請に出すのは、見本の
        # GitHub（DemoGitHub）が持つ、見本の宛先。
        "contacts": {
            "security": ["security@contoso.com"],
            "platform_alerts": ["platform@contoso.com"],
        },
        "notifications": {"frequency": "weekly", "email": True},
        "agents": {"window_hours": 5, "window_yen": 100, "weekly_yen": 500},
        "purchases": {"currency": "JPY", "limit": 300000},
        "ai_models": {"publishers": ["OpenAI", "Microsoft"]},
        "tags": {"deployed_by": "terraform"},
        "profile": PROFILE,
        "firewall_rules": [
            {
                "name": "azure-monitor",
                "description": "Azure Monitor エージェントが、ログと性能のデータを送る",
                "type": "network",
                "protocols": ["TCP"],
                "addresses": ["AzureMonitor"],
                "ports": ["443"],
            },
            {
                "name": "windows-update",
                "description": "Windows Update と、Microsoft Update からの更新の取得",
                "type": "application",
                "fqdn_tags": ["WindowsUpdate"],
                "protocols": ["Https", "Http"],
            },
            {
                "name": "windows-activation",
                "description": "Windows のライセンス認証（KMS）",
                "type": "network",
                "protocols": ["TCP"],
                "fqdns": ["azkms.core.windows.net", "kms.core.windows.net"],
                "ports": ["1688"],
            },
            {
                "name": "time",
                "description": "時刻の同期（NTP）",
                "type": "network",
                "protocols": ["UDP"],
                "fqdns": ["time.windows.com"],
                "ports": ["123"],
            },
        ],
    }


SETTINGS = _settings()


def sample_repo(repo: RepoPaths, into: Path) -> RepoPaths:
    """見本が使う設定のフォルダを `into` に作り、それを設定として読むリポジトリを返す。

    リポジトリごとに違うファイル（基盤の決まった値、種まきの結果、基盤の設定、払い出しの定義、
    チームの定義）と、ログの書き出し先のロックを、見本のものにする。写したリポジトリでも、
    運用で設定を変えても、見本の画面と、それを確かめるテストは変わらない。
    設計で決めたもの（ポリシー、階層、プロファイルなど）は、リポジトリのまま。
    """
    target = into / "config"
    shutil.copytree(repo.config, target)
    for folder, definitions in (("landing-zones", LANDING_ZONES), (config.TEAMS_DIR, TEAMS)):
        shutil.rmtree(target / folder, ignore_errors=True)
        (target / folder).mkdir()
        for name, definition in definitions.items():
            (target / folder / f"{name}.yaml").write_text(
                yaml.safe_dump(definition, allow_unicode=True, sort_keys=False), encoding="utf-8"
            )
    files = {
        config.PLATFORM_FILE: _platform_file(),
        config.SETTINGS_FILE: SETTINGS,
        config.SEED_FILE: SEED,
        "logging.yaml": {
            **config.read_yaml(target / "logging.yaml"),
            "immutable_export": {"retention_days": 365, "locked": True},
        },
    }
    for name, content in files.items():
        (target / name).write_text(
            yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
    return RepoPaths(repo.root, target)


def demo_platform(platform: Platform) -> Platform:
    """見本の設定。定期通知をメールでも送る（送らずに覚えておく）。"""
    settings = replace(platform.notifications, email=True, policies=list(DEMO_POLICIES))
    return replace(platform, notifications=settings)
