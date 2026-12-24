from __future__ import annotations

import datetime

import pytest

from alzkit import plan


@pytest.mark.req("NFR-OPS-03")
def test_protected_resources_are_not_destroyed(
    changes: list[plan.Change],
    allowlist: list[plan.Allowance],
    destroying: bool,
    removing: bool,
    instance: str | None,
    toggles: dict,
) -> None:
    """作り直すと影響が大きいリソースが、許可なく削除・作り直しにならないこと。"""
    if destroying:
        pytest.skip("基盤の削除では、すべてを削除する")
    if removing:
        pytest.skip("定義で、払い出しの取り消し（removed: true）を指定している")
    found = plan.unexpected_destroys(changes, allowlist, datetime.date.today(), instance, toggles)

    assert not found, (
        "許可のない削除・作り直しがあります。払い出しを取り消すなら、定義のファイルを消さずに "
        "removed: true を書いてください。そのほかの意図した変更は、"
        "config/destroy-allowlist.yaml に期限つきで追加してください:\n"
        + "\n".join(
            f"  {change.address} ({change.arm_type}) {list(change.actions)}" for change in found
        )
    )


# リージョンごとに作る、ネットワークの管理（AVNM）の部品。
REGIONAL_NETWORK_MANAGER_TYPES = frozenset(
    {
        "Microsoft.Network/networkManagers/connectivityConfigurations",
        "Microsoft.Network/networkManagers/networkGroups",
    }
)


@pytest.mark.req("NFR-OPS-03")
def test_regions_are_removed_only_by_destroying_the_platform(
    changes: list[plan.Change], destroying: bool
) -> None:
    """リージョンを外す（AVNM の、そのリージョンの構成とネットワークグループを消す）のは、
    基盤の削除だけであること。

    構成は、反映（コミット）しているリージョンがある間は消せない。外したリージョンの反映を
    外し、ほかのリージョンの反映をやり直してから消す順番を、1 回の apply では守れない。
    削除の許可（config/destroy-allowlist.yaml）でも通さない。基盤を削除してからデプロイし直す
    （反映は、削除の最初に、すべてのリージョンで外す）。
    """
    if destroying:
        pytest.skip("基盤の削除では、すべてを削除する")
    found = [
        change.address
        for change in changes
        if "delete" in change.actions and change.arm_type in REGIONAL_NETWORK_MANAGER_TYPES
    ]

    assert not found, (
        "リージョンの AVNM の構成かネットワークグループを消そうとしています。リージョンを外すには、"
        "基盤を削除してから、デプロイし直してください:\n" + "\n".join(f"  {item}" for item in found)
    )
