"""初期設定の単体テストの共通部品。Azure にも GitHub にもつながない。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from alzkit.config import GitHubRepository
from alzkit.paths import RepoPaths
from alzsetup.settings import Answers
from tests.setup_world import TENANT as TENANT

NEW = GitHubRepository(
    owner="fabrikam", owner_id=4242, repository="landing-zones", repository_id=987654
)
"""ひな形から作った、新しいリポジトリ。"""


class Token:
    token = "token"
    expires_on = 2**62


class Credential:
    def get_token(self, *_: str, **__: Any) -> Token:
        return Token()


@pytest.fixture
def credential() -> Credential:
    return Credential()


@pytest.fixture
def source(repo: RepoPaths) -> RepoPaths:
    """ひな形の中身。"""
    return repo


@pytest.fixture
def answers() -> Callable[..., Answers]:
    def build(**changes: Any) -> Answers:
        values: dict[str, Any] = {
            "root_id": "alz",
            "root_display_name": "Fabrikam",
            "subscriptions": {
                role: f"{digit * 8}-0000-4000-8000-000000000000"
                for digit, role in enumerate(
                    ("control_plane", "management", "connectivity", "security"), 1
                )
                for digit in (str(digit),)
            },
            "regions": [{"name": "japaneast", "address_space": "10.10.0.0/16"}],
            "contacts": ["ops@fabrikam-sample.com"],
            "budgets": {
                "control_plane": 5000,
                "management": 3000,
                "connectivity": 5000,
                "security": 1000,
            },
        }
        return Answers(**(values | changes))

    return build
