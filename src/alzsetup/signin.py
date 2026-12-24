"""サインイン。出したコードを、本人が Microsoft の画面に入れる（デバイス コード フロー）。

アプリの登録は作らない。Azure CLI と同じ、Microsoft の公開クライアントでサインインする
（azure-identity の既定）。トークンは、このプロセスのメモリーにだけ置く。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from azure.core.credentials import AccessToken
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import AuthenticationRequiredError, DeviceCodeCredential

from alzkit.arm import ArmClient, ArmError
from alzkit.graph import GraphClient, GraphError

log = logging.getLogger("alzsetup")

ARM_SCOPE = "https://management.azure.com/.default"
TENANT_API = "2022-12-01"
# テナントを決めずにサインインする。職場のアカウントは、自分のテナントに入る。
ANY_TENANT = "organizations"


class SignInError(Exception):
    """サインインが切れた。本人が、もう一度コードを入れるまで、進められない。"""


@dataclass(frozen=True)
class Prompt:
    """本人に見せるもの。`url` を開いて、`code` を入れてもらう。"""

    url: str
    code: str
    expires: datetime


@dataclass(frozen=True)
class Person:
    """サインインした人。"""

    object_id: str
    name: str
    account: str


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str


class SignIn:
    """1 人分のサインイン。`get_token` で、決まったテナントの Azure と Graph のトークンを返す。"""

    def __init__(
        self,
        tenant: str = ANY_TENANT,
        *,
        credential: Callable[..., Any] = DeviceCodeCredential,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """`tenant` は、はじめに試すテナントの ID かドメイン。"""
        self._first = tenant
        self._new_credential = credential
        self._transport = transport
        self._credential: Any = None
        self._turn = 0
        """何回目のサインインか。始め直したら、前のコードの結果は使わない。"""
        self._expected: str | None = None
        """途中でサインインが切れたとき、続きをしてよい人。"""
        self.prompt: Prompt | None = None
        self.person: Person | None = None
        self.tenant: Tenant | None = None
        self.choices: list[Tenant] = []
        """テナントが 2 つ以上あるとき、選んでもらうもの。"""
        self.problem = ""
        """進めない理由。`tenant`（テナントが見つからない）か、`person`（別の人が入った）。"""

    def start(self, tenant: str = "") -> None:
        """コードを受け取り、本人が入れるのを、裏で待つ。"""
        self._expected = None
        self._begin(tenant or self._first)

    def choose(self, tenant_id: str) -> bool:
        """候補から、テナントを選ぶ。候補にないものなら、False。"""
        found = next((item for item in self.choices if item.id == tenant_id), None)
        if found:
            self._enter(self._turn, found, again=True)
        return found is not None

    def get_token(self, *scopes: str, **_: Any) -> AccessToken:
        assert self.tenant and self._credential, "サインインの前"
        try:
            token: AccessToken = self._credential.get_token(*scopes, tenant_id=self.tenant.id)
            return token
        except AuthenticationRequiredError as error:
            if self.person:
                self._expected = self.person.object_id
                self._begin(self.tenant.id)
            raise SignInError from error

    def _begin(self, tenant: str) -> None:
        self._turn += 1
        self.prompt = self.person = self.tenant = None
        self.choices, self.problem = [], ""
        threading.Thread(target=self._wait, args=(self._turn, tenant), daemon=True).start()

    def _wait(self, turn: int, tenant: str) -> None:
        """本人が入れるまで待つ。コードの期限（15 分）が切れたら、新しいコードを出す。"""
        while turn == self._turn:
            shown = False

            def show(url: str, code: str, expires: datetime, turn: int = turn) -> None:
                nonlocal shown
                shown = True
                if turn == self._turn:
                    self.prompt = Prompt(url, code, expires)

            credential = self._new_credential(
                tenant_id=tenant,
                prompt_callback=show,
                disable_automatic_authentication=True,
                additionally_allowed_tenants=["*"],
            )
            try:
                record = credential.authenticate(scopes=[ARM_SCOPE])
            except ClientAuthenticationError:
                if shown:
                    continue
                self._stop(turn, "tenant")
                return
            if turn == self._turn:
                self.prompt, self._credential = None, credential
                self._find_tenant(turn, record.tenant_id, given=tenant != ANY_TENANT)
            return

    def _find_tenant(self, turn: int, entered: str, *, given: bool) -> None:
        """入ったテナントを確かめる。指定がなく、使えるテナントが 2 つ以上あれば、選んでもらう。"""
        self.tenant = Tenant(entered, "")
        try:
            with ArmClient(self, transport=self._transport) as arm:
                tenants = [
                    Tenant(item["tenantId"], item.get("displayName", ""))
                    for item in arm.list("/tenants", TENANT_API)
                ]
        except (ArmError, SignInError, ClientAuthenticationError, httpx.HTTPError):
            tenants = []
        mine = next((item for item in tenants if item.id == entered), self.tenant)
        self.tenant = None
        if given or not tenants:
            self._enter(turn, mine, again=False)
        elif len(tenants) == 1:
            self._enter(turn, tenants[0], again=tenants[0].id != entered)
        elif turn == self._turn:
            self.choices = tenants

    def _enter(self, turn: int, tenant: Tenant, *, again: bool) -> None:
        """テナントに入る。同じサインインでは入れないとき、`again` なら、もう一度コードを出す。"""
        if turn != self._turn:
            return
        self.tenant = tenant
        try:
            self._credential.get_token(ARM_SCOPE, tenant_id=tenant.id)
            with GraphClient(self, transport=self._transport) as graph:
                me = graph.get("/me", **{"$select": "id,displayName,userPrincipalName,mail"})
        except (GraphError, SignInError, ClientAuthenticationError, httpx.HTTPError) as error:
            log.warning("テナントに入れない: %s", type(error).__name__)
            if again and isinstance(error, SignInError | AuthenticationRequiredError):
                self._begin(tenant.id)
            else:
                self._stop(turn, "tenant")
            return
        if self._expected and me["id"] != self._expected:
            self._stop(turn, "person")
            return
        # 招待されたアカウントのユーザー名は、別のテナントの名前なので、メールアドレスを使う。
        name = me["userPrincipalName"]
        account = me.get("mail") or name if "#EXT#" in name else name
        self.choices = []
        self.person = Person(me["id"], me.get("displayName") or "", account)

    def _stop(self, turn: int, problem: str) -> None:
        if turn == self._turn:
            self.prompt = self.tenant = None
            self.choices, self.problem = [], problem
