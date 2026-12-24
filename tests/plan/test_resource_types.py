from __future__ import annotations

import pytest

from alzkit import config, plan


@pytest.mark.req("FR-IAM-04", "NFR-SEC-04")
def test_stack_touches_only_the_resource_types_it_declares(
    changes: list[plan.Change], stack: str | None, stacks: dict[str, config.Stack]
) -> None:
    """スタックが、config/stacks.yaml に宣言した種類のリソースだけを作成・変更・削除すること。

    強い権限の ID で apply するスタックに、関係のないリソースを紛れ込ませないため。
    """
    if stack is None:
        pytest.skip("--stack の指定があるときだけ検査する")
    assert stack in stacks, f"config/stacks.yaml に {stack} がありません"
    found = plan.outside_declared_types(
        changes, stacks[stack].resource_types, stacks[stack].resource_providers
    )

    assert not found, (
        f"{stack} が宣言していない種類のリソースを変更しようとしています。"
        "意図した変更なら config/stacks.yaml の resource_types"
        "（リソースプロバイダーの登録は resource_providers）に足してください:\n"
        + "\n".join(
            f"  {change.address} ({change.arm_type or change.terraform_type})"
            f" {list(change.actions)}"
            for change in found
        )
    )
