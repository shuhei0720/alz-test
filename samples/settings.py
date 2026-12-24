"""見本のデプロイに要る値を、GitHub Actions の環境変数の形（名前=値）で出す。

    uv run python samples/settings.py <払い出しの名前>

値は、基盤の設定と払い出しの定義から、基盤と同じ命名規則で決める（alzkit.naming）。
見本は、払い出しの最初のリージョンの VNet の、snet-app と snet-data を使う。
サインインするアプリは、samples/<払い出しの名前>/app.yaml に書く。
"""

from __future__ import annotations

import sys
from pathlib import Path

from alzkit import config, naming

REPO = Path(__file__).resolve().parents[1]


def main(name: str) -> None:
    platform = config.load(REPO / "config")
    definition = config.read_landing_zones(REPO / "config")[name]
    subscription_id = definition["subscription_id"]
    region, network = next(
        iter(naming.landing_zone(platform, name, definition, subscription_id)["networks"].items())
    )
    short = platform.regions[region].short_name
    subnets = f"{network['virtual_network_id']}/subnets"
    app = config.read_yaml(REPO / "samples" / name / "app.yaml")
    values = {
        "CLIENT_ID": app["client_id"],
        "TENANT_ID": platform.tenant_id,
        "SUBSCRIPTION_ID": subscription_id,
        "LOCATION": region,
        "RESOURCE_GROUP": f"rg-{name}-sample-{short}",
        "APP_SUBNET_ID": f"{subnets}/snet-app",
        "DATA_SUBNET_ID": f"{subnets}/snet-data",
    }
    for key, value in values.items():
        print(f"{key}={value}")


if __name__ == "__main__":
    main(sys.argv[1])
