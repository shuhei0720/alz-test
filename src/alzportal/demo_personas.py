"""見本の人。画面の帯で切り替える。本物の App Service の認証と同じ形で、サインインした人を渡す。"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from alzportal.auth import Principal, encode_principal
from alzportal.i18n import pick

PERSONA_COOKIE = "demo_user"


@dataclass(frozen=True)
class Persona:
    key: str
    principal: Principal

    @property
    def label(self) -> str:
        """画面の帯に出す、役の名前。"""
        return _persona_labels()[self.key]


def _persona_labels() -> dict[str, str]:
    """見本の人の鍵から、画面の帯に出す役の名前。"""
    return pick(
        {
            "ja": {
                "sato": "利用者（営業ポータルの責任者）",
                "suzuki": "利用者（採用サイトの開発者）",
                "tanaka": "基盤管理者",
                "yamada": "サブスクリプションを持たない人",
            },
            "en": {
                "sato": "User (owner of the sales portal)",
                "suzuki": "User (developer of the recruiting site)",
                "tanaka": "Platform administrator",
                "yamada": "Person without a subscription",
            },
        }
    )


def _personas() -> list[Persona]:
    """見本の人。名前とメールアドレスは、見本のデータ（訳さない）。"""
    return [
        Persona(
            "sato",
            Principal(
                "11111111-1111-4111-8111-111111111111", "佐藤 花子", "sato@example.com", False
            ),
        ),
        Persona(
            "suzuki",
            Principal(
                "22222222-2222-4222-8222-222222222222", "鈴木 一郎", "suzuki@example.com", False
            ),
        ),
        Persona(
            "tanaka",
            Principal(
                "33333333-3333-4333-8333-333333333333", "田中 恵", "tanaka@example.com", True
            ),
        ),
        Persona(
            "yamada",
            Principal(
                "44444444-4444-4444-8444-444444444444", "山田 太郎", "yamada@example.com", False
            ),
        ),
    ]


PERSONAS = _personas()

BY_KEY = {persona.key: persona for persona in PERSONAS}


def persona_of(request: Request) -> Persona:
    return BY_KEY.get(request.cookies.get(PERSONA_COOKIE, ""), PERSONAS[0])


def principal_header(request: Request) -> str:
    return encode_principal(persona_of(request).principal)
