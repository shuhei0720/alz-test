"""サインイン。コードを出し、本人が入れるのを待つ。決まったテナントのトークンだけを返すこと。"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from azure.core.credentials import AccessToken
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import AuthenticationRequiredError

from alzsetup.signin import ANY_TENANT, SignIn, SignInError
from tests.setup_world import OTHER_TENANT, PERSON, TENANT

pytestmark = pytest.mark.req("FR-SET-02")


class Entra:
    """Entra ID。`answers` は、コードを出すたびの結果（入ったテナントか、失敗）。"""

    def __init__(self) -> None:
        self.answers: list[str | Exception] = [TENANT]
        self.asked: list[str] = []
        """コードを出すときに、指定したテナント。"""
        self.tokens: list[str] = []
        """トークンを頼まれたテナント。"""
        self.shut: set[str] = set()
        """そのテナントに向けてサインインしないと、入れないテナント。"""
        self.closed: set[str] = set()
        """トークンを取れないテナント（個人の Microsoft アカウントが、はじめに入る所）。"""
        self.tenants = [TENANT]
        self.me: dict[str, Any] = dict(PERSON)

    def credential(self, *, tenant_id: str, prompt_callback: Callable[..., None], **_: Any) -> Any:
        self.asked.append(tenant_id)

        def authenticate(**_: Any) -> Any:
            number = len(self.asked)
            if not self.answers:
                time.sleep(60)
            answer = self.answers.pop(0)
            if isinstance(answer, LookupError):
                raise ClientAuthenticationError("テナントがない")
            prompt_callback("https://login", f"CODE{number}", datetime.now(UTC) + timedelta(0, 900))
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(tenant_id=answer)

        made_for = tenant_id

        def get_token(*scopes: str, tenant_id: str = "") -> AccessToken:
            self.tokens.append(tenant_id)
            if tenant_id in self.closed:
                raise ClientAuthenticationError("このテナントのトークンは、取れない")
            if tenant_id in self.shut and tenant_id != made_for:
                raise AuthenticationRequiredError(scopes)
            return AccessToken(tenant_id, 2**62)

        return SimpleNamespace(authenticate=authenticate, get_token=get_token)

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tenants":
            rows = [{"tenantId": item, "displayName": item[:4]} for item in self.tenants]
            return httpx.Response(200, json={"value": rows})
        return httpx.Response(200, json=self.me)


@pytest.fixture
def entra() -> Entra:
    return Entra()


@pytest.fixture
def sign_in(entra: Entra) -> SignIn:
    return SignIn(credential=entra.credential, transport=httpx.MockTransport(entra.answer))


def _until(check: Callable[[], object]) -> None:
    for _ in range(300):
        if check():
            return
        time.sleep(0.01)
    raise AssertionError


def test_person_enters_the_only_tenant(sign_in: SignIn, entra: Entra) -> None:
    sign_in.start()
    _until(lambda: sign_in.person)

    assert sign_in.person and sign_in.tenant
    assert sign_in.person.account == PERSON["userPrincipalName"]
    assert sign_in.person.contact == PERSON["userPrincipalName"]
    assert sign_in.tenant.id == TENANT
    assert sign_in.prompt is None
    assert entra.asked == [ANY_TENANT]
    # トークンは、いつもこのテナントのもの。
    assert sign_in.get_token("x").token == TENANT


def test_expired_code_is_replaced(sign_in: SignIn, entra: Entra) -> None:
    """コードは 15 分で切れる。待っていれば、新しいコードが出る。"""
    entra.answers = [ClientAuthenticationError("期限切れ")]
    sign_in.start()
    _until(lambda: len(entra.asked) == 2)
    assert sign_in.person is None and not sign_in.problem


def test_person_chooses_among_tenants(sign_in: SignIn, entra: Entra) -> None:
    entra.tenants = [TENANT, OTHER_TENANT]
    sign_in.start()
    _until(lambda: sign_in.choices)
    assert sign_in.person is None

    assert not sign_in.choose("ほかの ID")
    assert sign_in.choose(OTHER_TENANT)
    assert sign_in.tenant and sign_in.tenant.id == OTHER_TENANT
    assert sign_in.person and not sign_in.choices


def test_tenant_that_needs_its_own_sign_in_shows_another_code(
    sign_in: SignIn, entra: Entra
) -> None:
    """多要素認証などで、そのままでは入れないテナント。そのテナントのコードを出す。"""
    entra.tenants, entra.shut = [OTHER_TENANT], {OTHER_TENANT}
    entra.answers = [TENANT]
    sign_in.start()
    _until(lambda: len(entra.asked) == 2)
    assert entra.asked == [ANY_TENANT, OTHER_TENANT]
    # 画面が、2 回目のコードであることを、説明できる。
    assert sign_in.second and sign_in.second.id == OTHER_TENANT


def test_second_sign_in_enters_the_tenant(sign_in: SignIn, entra: Entra) -> None:
    entra.tenants, entra.shut = [OTHER_TENANT], {OTHER_TENANT}
    entra.answers = [TENANT, OTHER_TENANT]
    sign_in.start()
    _until(lambda: sign_in.person)
    assert entra.asked == [ANY_TENANT, OTHER_TENANT]
    assert sign_in.tenant and sign_in.tenant.id == OTHER_TENANT
    assert sign_in.second is None


def test_personal_account_reads_its_tenants_with_the_sign_in_as_it_is(
    sign_in: SignIn, entra: Entra
) -> None:
    """個人の Microsoft アカウントは、はじめに入る所のトークンを取れない。

    入れるテナントは、サインインしたままのトークン（テナントを決めない）で読む。
    """
    entra.answers, entra.closed = ["個人のアカウントの入口"], {"個人のアカウントの入口"}
    entra.shut = {TENANT}
    sign_in.start()
    _until(lambda: len(entra.asked) == 2)
    assert entra.asked == [ANY_TENANT, TENANT]
    assert entra.tokens[0] == ""
    assert sign_in.second and sign_in.second.id == TENANT and not sign_in.problem


def test_tenant_that_cannot_be_decided_is_told_apart(sign_in: SignIn, entra: Entra) -> None:
    """入れるテナントを読めず、はじめに入った所も使えない。テナントを書いてもらう。"""
    entra.answers, entra.closed = ["個人のアカウントの入口"], {"個人のアカウントの入口"}
    entra.tenants = []
    sign_in.start()
    _until(lambda: sign_in.problem)
    assert sign_in.problem == "unknown"
    assert sign_in.person is None and sign_in.prompt is None

    entra.answers = [TENANT]
    sign_in.start("contoso.onmicrosoft.com")
    _until(lambda: sign_in.person)
    assert sign_in.tenant and sign_in.tenant.id == TENANT


def test_given_tenant_is_used_as_it_is(sign_in: SignIn, entra: Entra) -> None:
    """テナントを指定したら、ほかのテナントに入れるアカウントでも、選び直させない。"""
    entra.tenants = [OTHER_TENANT, TENANT]
    sign_in.start("contoso.onmicrosoft.com")
    _until(lambda: sign_in.person)
    assert entra.asked == ["contoso.onmicrosoft.com"]
    assert sign_in.tenant and sign_in.tenant.id == TENANT


def test_unknown_tenant_is_reported(sign_in: SignIn, entra: Entra) -> None:
    entra.answers = [LookupError()]
    sign_in.start("nowhere.example")
    _until(lambda: sign_in.problem)
    assert sign_in.problem == "tenant"


def test_expired_sign_in_is_continued_only_by_the_same_person(
    sign_in: SignIn, entra: Entra
) -> None:
    sign_in.start()
    _until(lambda: sign_in.person)
    entra.shut, entra.me = {TENANT}, PERSON | {"id": "別の人"}
    with pytest.raises(SignInError):
        sign_in.get_token("x")
    assert sign_in.person is None

    entra.shut, entra.answers = set(), [TENANT]
    sign_in._begin(TENANT)
    _until(lambda: sign_in.problem)
    assert sign_in.problem == "person"
    assert sign_in.person is None


def test_invited_account_is_shown_by_its_own_address(sign_in: SignIn, entra: Entra) -> None:
    """招待されたアカウントのユーザー名には、別のテナントの名前が入る。"""
    entra.me = PERSON | {
        "userPrincipalName": "admin_contoso.example#EXT#@fabrikam.onmicrosoft.com",
        "mail": "admin@contoso.example",
    }
    sign_in.start()
    _until(lambda: sign_in.person)
    assert sign_in.person and sign_in.person.account == "admin@contoso.example"
    assert sign_in.person.contact == "admin@contoso.example"


def test_personal_account_is_shown_by_its_address_but_not_offered_as_a_contact(
    sign_in: SignIn, entra: Entra
) -> None:
    """個人の Microsoft アカウントは、テナントにメールがない。ユーザー名には、届かない。

    画面には、申し込みのときのアドレスを出す。通知先（設定のファイルに書く）には、勧めない。
    """
    entra.me = PERSON | {
        "userPrincipalName": "someone_outlook.example#EXT#@contoso.onmicrosoft.com",
        "mail": None,
        "otherMails": ["someone@outlook.example"],
    }
    sign_in.start()
    _until(lambda: sign_in.person)
    assert sign_in.person and sign_in.person.account == "someone@outlook.example"
    assert sign_in.person.contact == ""
