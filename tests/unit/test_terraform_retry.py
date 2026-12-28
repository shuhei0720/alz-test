"""azapi と msgraph の再試行の設定の確認。

どちらのプロバイダーも、retry.error_message_regex を、作成・更新・読み取り・削除の
すべての要求に使う。

- 手で消されたものの読み取りを、待ち続けない。ないものを読んだときに返るエラーコードを、そのまま
  再試行の対象にすると、手で消されたリソースを、plan が時間切れ（5 分）まで待って失敗し、
  作り直せない（2026-12-22 に実環境で確かめた。手で消したログの書き出し先のリソースグループで、
  ストレージアカウントの読み取りが ResourceGroupNotFound を待ち続けた）。そのコードは、
  書き込みのときだけ待つ前置き（module.config.retry.on_write）を付ける。
- 通信のエラー（接続のリセットなど）は、いつもやり直す。azapi は、retry を書いたリソースでは、
  error_message_regex に合うエラーと、混雑の応答しかやり直さない。retry を書かなければやり直す
  通信のエラーも、書くとやり直さなくなる（2026-12-23 に実環境で、plan の読み取りが接続のリセット
  1 回で失敗した。azapi 2.14.0 で、接続をリセットする偽のサーバーに向けて確かめた）。
  error_message_regex には、必ず module.config.retry.transport を入れる。
  通信のエラーの文面は、2 種類ある。応答が返る前に切れると、`Get "https://…": ` で始まる。
  応答の本文の途中で切れると、Go の通信のエラーの文面が、そのまま出る。
"""

from __future__ import annotations

import re

import pytest

from alzkit import config
from alzkit.paths import RepoPaths

# ないものを読んだ（GET）ときに、Azure が返すコード（2026-12-22 に実環境で確かめた）。
# Private DNS ゾーンの ResourceNotFound は入れない。ゾーンの作成の完了を待つ途中の読み取りで返り、
# 待たないと、ゾーンはあるのに state に入らない（stacks/connectivity/dns.tf）。
RETURNED_BY_READS = (
    "ResourceGroupNotFound",
    "PolicyDefinitionNotFound",
    "PolicySetDefinitionNotFound",
)

# azapi が正規表現を当てる、エラーの文面（Azure SDK for Go の ResponseError）。
ERROR = """{method} https://management.azure.com/subscriptions/0000/resourceGroups/rg-x/providers/Microsoft.Storage/storageAccounts/stx
--------------------------------------------------------------------------------
RESPONSE 404: 404 Not Found
ERROR CODE: ResourceGroupNotFound
--------------------------------------------------------------------------------
{{
  "error": {{
    "code": "ResourceGroupNotFound",
    "message": "Resource group 'rg-x' could not be found."
  }}
}}
--------------------------------------------------------------------------------
"""


GROUP_URL = (
    "https://management.azure.com/subscriptions/0000/resourceGroups/rg-x?api-version=2021-04-01"
)
# 通信のエラーの文面。前半は、応答が返る前に切れたとき（Go の net/http の url.Error）。
# 1 つ目は、2026-12-23 の失敗の文面。後半は、応答の本文の途中で切れたとき（はじめの 2 つは、
# azapi 2.14.0 を、本文の途中で切る偽のサーバーに向けて、出ることを確かめた文面）。
TRANSPORT_ERRORS = (
    'Get "https://management.azure.com/providers/Microsoft.Management/managementGroups/alz/providers/'
    'Microsoft.Authorization/policyDefinitions/Deploy-DDoSProtection?api-version=2026-07-01": '
    "read tcp 10.0.140.147:49522->4.150.240.10:443: read: connection reset by peer",
    f'Put "{GROUP_URL}": EOF',
    f'Delete "{GROUP_URL}": write tcp 10.0.0.4:40000->4.150.240.10:443: write: broken pipe',
    f'Post "{GROUP_URL}": net/http: TLS handshake timeout',
    f'Patch "{GROUP_URL}": dial tcp 4.150.240.10:443: i/o timeout',
    f'Head "{GROUP_URL}": http2: server sent GOAWAY and closed the connection',
    "read tcp 127.0.0.1:51514->127.0.0.1:18446: read: connection reset by peer",
    "unexpected EOF",
    "write tcp 10.0.0.4:40000->4.150.240.10:443: write: broken pipe",
    "http2: client connection lost",
    "stream error: stream ID 7; INTERNAL_ERROR; received from peer",
)

# 再試行を書けるもの。Graph のプロバイダー（msgraph）も入れる。応答の前に切れたときは、retry を
# 書いても自分でやり直すが、本文の途中で切れたときは、azapi と同じで、書いたエラーしかやり直さない
# （0.6.0 のソースで確認）。
RETRY_BLOCK = re.compile(r'^(?:resource|data) "((?:azapi|msgraph)_[a-z_]+)"')
TOP_LEVEL = re.compile(r"^[a-z]")
TRANSPORT = "module.config.retry.transport"
# モジュールの中で共通の設定（local.retry）から作るものは、もとの local.retry が確かめられる。
DERIVED = "local.retry.error_message_regex"
# スタックから受け取るモジュール。渡す側（スタック）が、共通の設定から作る。
PASSED = "var.retry_errors"


def _local(repo: RepoPaths, name: str) -> str:
    """共通の定義（modules/config/outputs.tf）の、文字列の値。HCL のエスケープを外して返す。"""
    text = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")
    found = re.search(rf'^\s*{name}\s*=\s*"((?:[^"\\]|\\.)*)"$', text, re.MULTILINE)
    assert found is not None, f"modules/config/outputs.tf に {name} がない"
    return found.group(1).replace('\\"', '"')


def _on_write(repo: RepoPaths) -> str:
    return _local(repo, "retry_on_write")


def _patterns(repo: RepoPaths, name: str) -> list[str]:
    """共通の定義の、パターンのリスト（1 行に 1 つ）。HCL のエスケープを外して返す。"""
    text = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")
    found = re.search(rf"^\s*{name}\s*=\s*\[\n(.*?)^\s*\]$", text, re.MULTILINE | re.DOTALL)
    assert found is not None, f"modules/config/outputs.tf に {name} がない"
    patterns = re.findall(r'^\s*"((?:[^"\\]|\\.)*)",$', found.group(1), re.MULTILINE)
    assert len(patterns) == len(found.group(1).splitlines()), "読めない行がある"
    return [pattern.replace('\\"', '"') for pattern in patterns]


def _transport(repo: RepoPaths) -> list[str]:
    """共通の定義の、通信のエラーのパターン。"""
    return _patterns(repo, "retry_transport")


def _statement(lines: list[str], start: int) -> str:
    """`start` 行目から、かっこが閉じるまでを 1 つの文として返す。"""
    depth = 0
    for end in range(start, len(lines)):
        code = lines[end].split("#", 1)[0]
        depth += sum(code.count(opening) for opening in "([{")
        depth -= sum(code.count(closing) for closing in ")]}")
        if depth <= 0:
            return "\n".join(lines[start : end + 1])
    return "\n".join(lines[start:])


@pytest.mark.parametrize(
    ("method", "retried"),
    [("PUT", True), ("POST", True), ("PATCH", True), ("GET", False), ("DELETE", False)],
)
def test_not_found_is_retried_only_on_writes(repo: RepoPaths, method: str, retried: bool) -> None:
    pattern = re.compile(_on_write(repo) + "ResourceGroupNotFound")

    assert bool(pattern.search(ERROR.format(method=method))) is retried


def test_codes_returned_by_reads_are_always_behind_the_write_prefix(repo: RepoPaths) -> None:
    literal = re.compile(r'"([^"]*?)(' + "|".join(RETURNED_BY_READS) + r')"')
    bare: list[str] = []
    prefixed = 0
    for directory in (repo.root / "stacks", repo.root / "modules"):
        for path in sorted(directory.rglob("*.tf")):
            if ".terraform" in path.parts:
                continue
            lines = path.read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines, start=1):
                if line.lstrip().startswith("#"):
                    continue
                for found in literal.finditer(line):
                    if found.group(1).endswith(("retry_on_write}", "retry.on_write}")):
                        prefixed += 1
                    else:
                        bare.append(f"{repo.relative(path)}:{number}: {found.group(2)}")

    assert bare == []
    # 探し方が合っていることの確認（共通の定義と、ポリシーの定義の 2 つ、接続の 1 つ）。
    assert prefixed >= len(RETURNED_BY_READS)


@pytest.mark.parametrize("error", TRANSPORT_ERRORS)
def test_transport_errors_are_retried(repo: RepoPaths, error: str) -> None:
    assert any(re.search(pattern, error) for pattern in _transport(repo))


@pytest.mark.parametrize(
    "code",
    [
        "FirewallPolicyUpdateNotAllowedWhenUpdatingOrDeleting",
        "FirewallPolicyRuleCollectionGroupUpdateNotAllowedWhenUpdatingOrDeleting",
        # 消すとき（2026-12-28 に、払い出しを 3 つ同時に消して、1 つが失敗した）。親のポリシーが
        # 変わる途中と、ルールのまとまり自身が変わる途中で、コードが違う。
        "FirewallPolicyRuleCollectionGroupDeleteNotAllowed",
        "FirewallPolicyRuleCollectionGroupDeleteNotAllowedWhenUpdatingOrDeleting",
        "AnotherOperationInProgress",
    ],
)
def test_firewall_changes_wait_for_each_other(repo: RepoPaths, code: str) -> None:
    """ファイアウォールのポリシーは、同時に 1 つしか変えられない。変えるときも消すときも待つ。"""
    error = ERROR.format(method="DELETE").replace("ResourceGroupNotFound", code)

    text = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")
    found = re.search(r"^\s*policy_busy\s*=\s*\[(.*)\]$", text, re.MULTILINE)
    assert found is not None

    assert any(re.search(pattern, error) for pattern in re.findall(r'"([^"]+)"', found.group(1)))


@pytest.mark.parametrize("method", ["GET", "PUT", "POST", "PATCH", "DELETE", "HEAD"])
def test_responses_are_not_mistaken_for_transport_errors(repo: RepoPaths, method: str) -> None:
    """応答が返ったエラー（ない、権限がない、など）まで待つと、plan が時間切れまで待ってしまう。"""
    error = ERROR.format(method=method)
    assert not any(re.search(pattern, error) for pattern in _transport(repo))


def test_a_response_that_quotes_a_network_error_is_not_a_transport_error(repo: RepoPaths) -> None:
    """本文の途中で切れたときのパターンは、文面の先頭にだけ当たる。応答の中の引用には、当たらない。"""
    quoted = "could not be read: unexpected EOF\nread tcp 10.0.0.4:40000->10.0.0.5:443: read: EOF"
    error = ERROR.format(method="GET").replace("could not be found.", quoted)
    assert quoted in error
    assert not any(re.search(pattern, error) for pattern in _transport(repo))


def test_every_retry_includes_transport_errors(repo: RepoPaths) -> None:
    missing: list[str] = []
    included = 0
    for directory in (repo.root / "stacks", repo.root / "modules"):
        for path in sorted(directory.rglob("*.tf")):
            if ".terraform" in path.parts or path.parent.name == "config":
                continue
            lines = path.read_text(encoding="utf-8").splitlines()
            checked = True
            for index, line in enumerate(lines):
                if TOP_LEVEL.match(line):
                    # locals に置いた共通の設定も確かめる（リソースが使う）。
                    checked = bool(RETRY_BLOCK.match(line)) or line.startswith("locals")
                if not checked or line.lstrip().startswith("#"):
                    continue
                if not re.search(r"\berror_message_regex\s*=", line):
                    continue
                statement = _statement(lines, index)
                if any(text in statement for text in (TRANSPORT, DERIVED, PASSED)):
                    included += 1
                else:
                    missing.append(f"{repo.relative(path)}:{index + 1}")

    assert missing == []
    # 探し方が合っていることの確認（2026-12-23 の時点で 81 か所。azapi が 75、msgraph が 6）。
    assert included >= 80


# 登録を頼んだ直後に、実物の Azure が返した応答（2026-12-24、一度も登録していない
# サブスクリプションで採った）。1 つ目は、登録を頼む前。2 つ目はネットワーク（NSG）、
# 3 つ目は Private DNS ゾーン。
# 2 つ目と 3 つ目を待たないと、新しいサブスクリプションへの最初のデプロイが、そこで失敗する。
RIGHT_AFTER_REGISTRATION = (
    (
        "409 Conflict",
        "MissingSubscriptionRegistration",
        "The subscription is not registered to use namespace 'Microsoft.Network'. "
        "See https://aka.ms/rps-not-found for how to register subscriptions.",
    ),
    ("409 Conflict", "SubscriptionNotRegistered", "Subscription 0000 is not registered with NRP."),
    (
        "400 Bad Request",
        "BadRequest",
        "The subscription state 'Unregistered' is invalid. It must be a value within 'Registered'.",
    ),
    (
        "409 Conflict",
        "SubscriptionStateForbidden",
        "Operation is forbidden for subscription in Unregistered state.",
    ),
)
RESPONSE = """PUT https://management.azure.com{network}/networkSecurityGroups/nsg-x
--------------------------------------------------------------------------------
RESPONSE {status}
ERROR CODE: {code}
--------------------------------------------------------------------------------
{{
  "error": {{
    "code": "{code}",
    "message": "{message}"
  }}
}}
--------------------------------------------------------------------------------
"""


def _waits_for_registration(repo: RepoPaths, status: str, code: str, message: str) -> bool:
    status = f"{status.split()[0]}: {status}"
    text = RESPONSE.format(network=NETWORK, status=status, code=code, message=message)
    return any(re.search(pattern, text) for pattern in _patterns(repo, "retry_registering"))


@pytest.mark.parametrize(("status", "code", "message"), RIGHT_AFTER_REGISTRATION)
def test_errors_right_after_a_registration_are_waited_for(
    repo: RepoPaths, status: str, code: str, message: str
) -> None:
    assert _waits_for_registration(repo, status, code, message)


def test_other_bad_requests_are_not_waited_for(repo: RepoPaths) -> None:
    """400 というだけでは待たない。設定の誤りを、時間切れまで隠さない。"""
    assert not _waits_for_registration(
        repo, "400 Bad Request", "BadRequest", "The value of parameter addressPrefix is invalid."
    )


def test_a_stopped_subscription_is_not_waited_for(repo: RepoPaths) -> None:
    """止められたサブスクリプションは、待っても直らない。時間切れまで隠さない。"""
    assert not _waits_for_registration(
        repo,
        "409 Conflict",
        "SubscriptionStateForbidden",
        "Operation is forbidden for subscription in Disabled state.",
    )


def test_not_ready_includes_the_errors_right_after_a_registration(repo: RepoPaths) -> None:
    text = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")

    assert re.search(r"^\s*not_ready\s*=\s*concat\(local\.retry_registering, ", text, re.MULTILINE)


# 登録したばかりのリソースプロバイダーは、行き渡るまで、作成が断られる（上のエラー。
# module.config.retry.not_ready）。スタックが自分で登録する名前空間の、リソースグループの
# 直下に作るリソースは、それを待つ。待たないと、登録のないサブスクリプション（新しいテナントなど）
# への最初のデプロイが、そこで失敗する。同じ名前空間の、待つリソースを参照していて、必ずその後に
# 作るものと、サブスクリプションの登録によらないものだけ、理由を書いて除く。
WAITS_FOR_REGISTRATION = re.compile(r"retry_not_ready|retry\.not_ready|retry_errors")
GROUP_SCOPE = "管理グループが範囲で、サブスクリプションを通らない"
CREATED_LATER = {
    ("connectivity", "firewall"): "ファイアウォールのポリシーと、ハブのサブネットを参照する",
    ("connectivity", "gateway"): "ハブのサブネットを参照する",
    ("connectivity", "resolver"): "ハブの VNet を参照する",
    ("connectivity", "forwarding_ruleset"): "DNS Private Resolver の出口を参照する",
    ("connectivity", "bastion"): "ハブのサブネットを参照する",
    ("landing-zones", "ip_group"): "接続用サブスクリプションに作る（接続のスタックが登録済み）",
    ("management", "management_group_logs"): GROUP_SCOPE,
    ("management", "management_group_sentinel_logs"): GROUP_SCOPE,
}


def test_first_resources_of_a_registered_provider_wait_for_the_registration(
    repo: RepoPaths,
) -> None:
    unguarded: list[str] = []
    guarded = 0
    for stack in config.load_stacks(repo.config):
        for path in sorted((repo.root / "stacks" / stack.name).glob("*.tf")):
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                found = re.match(r'^resource "azapi_resource" "([a-z0-9_]+)"', line)
                if found is None:
                    continue
                block = _statement(lines, index)
                kind = re.search(r'^  type\s+=\s+"([^"@]+)@', block, re.MULTILINE)
                # リソースグループの直下に作る種類（名前空間/種類）だけを見る。
                if kind is None or kind.group(1).count("/") != 1:
                    continue
                if kind.group(1).split("/")[0] not in stack.resource_providers:
                    continue
                if WAITS_FOR_REGISTRATION.search(block):
                    guarded += 1
                elif (stack.name, found.group(1)) not in CREATED_LATER:
                    unguarded.append(f"{repo.relative(path)}:{index + 1}")

    assert unguarded == []
    # 探し方が合っていることの確認（2026-12-24 の時点で、待つものが 21）。
    assert guarded >= 20


def test_retry_errors_passed_to_the_ai_service_include_transport_errors(repo: RepoPaths) -> None:
    """渡す側（スタック）が、共通の設定を含めること。modules/ai-service は、受け取るだけ。"""
    text = (repo.root / "stacks" / "landing-zones" / "services.tf").read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(r"^\s+retry_errors\s*=", line))
    assert TRANSPORT in _statement(lines, start)


def test_shared_retry_in_a_module_includes_transport_errors(repo: RepoPaths) -> None:
    """`local.retry.error_message_regex` から作る設定は、もとの local.retry に入っていること。"""
    for module in ("policy", "management-groups"):
        text = (repo.root / "modules" / module / "main.tf").read_text(encoding="utf-8")
        lines = text.splitlines()
        start = next(i for i, line in enumerate(lines) if re.match(r"^  retry = \{$", line))
        assert TRANSPORT in _statement(lines, start + 1), module


# 参照先（サブネットなど）が、ほかの操作の途中のときに、Azure が返すエラー。
# `{state}` は、参照先の状態。文面は、公開されている報告のもの（この環境では再現していない）。
# 文面が違っていれば、やり直さないだけで、直す前と同じ動きになる。
NETWORK = "/subscriptions/0000/resourceGroups/rg-x/providers/Microsoft.Network"
REFERENCED_MESSAGE = (
    "Cannot proceed with operation because resource "
    f"{NETWORK}/virtualNetworks/vnet-x/subnets/GatewaySubnet used by resource "
    f"{NETWORK}/virtualNetworkGateways/vgw-x is not in Succeeded state. "
    "Resource is in {state} state and the last operation that updated/is updating the resource "
    "is PutSubnetOperation."
)
REFERENCED = f"""PUT https://management.azure.com{NETWORK}/virtualNetworkGateways/vgw-x
--------------------------------------------------------------------------------
RESPONSE 400: 400 Bad Request
ERROR CODE: ReferencedResourceNotProvisioned
--------------------------------------------------------------------------------
{{{{
  "error": {{{{
    "code": "ReferencedResourceNotProvisioned",
    "message": "{REFERENCED_MESSAGE}"
  }}}}
}}}}
--------------------------------------------------------------------------------
"""


@pytest.mark.parametrize(("state", "retried"), [("Updating", True), ("Failed", False)])
def test_a_referenced_resource_is_waited_for_only_while_it_is_updating(
    repo: RepoPaths, state: str, retried: bool
) -> None:
    """失敗の状態の参照先は、待っても直らない。待つと、高い部品を作ったまま、時間切れまで止まる。"""
    text = (repo.root / "stacks" / "connectivity" / "hub.tf").read_text(encoding="utf-8")
    found = re.search(r'^\s*"(\(\?s\)ReferencedResourceNotProvisioned[^"]*)",$', text, re.MULTILINE)
    assert found is not None, "stacks/connectivity/hub.tf に、参照先を待つパターンがない"

    assert bool(re.search(found.group(1), REFERENCED.format(state=state))) is retried


def test_nothing_waits_for_a_referenced_resource_in_any_state(repo: RepoPaths) -> None:
    bare: list[str] = []
    for directory in (repo.root / "stacks", repo.root / "modules"):
        for path in sorted(directory.rglob("*.tf")):
            if ".terraform" in path.parts:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if (
                    not line.lstrip().startswith("#")
                    and '"ReferencedResourceNotProvisioned"' in line
                ):
                    bare.append(f"{repo.relative(path)}:{number}")

    assert bare == []


# 2026-12-25 に実環境で返った文面（サブスクリプションの ID と、操作の ID は置き換えた）。
# ワークスペースを作って 24 秒後に、ログの書き出しのルールを作る要求が断られた。
LOGS = "/subscriptions/0000/resourceGroups/rg-x/providers/Microsoft.OperationalInsights"
WORKSPACE = f"{LOGS}/workspaces/law-x"
EXPORT = f"""PUT https://management.azure.com{WORKSPACE}/dataExports/to-log-archive
--------------------------------------------------------------------------------
RESPONSE 400: 400 Bad Request
ERROR CODE: InvalidParameter
--------------------------------------------------------------------------------
{{{{
  "error": {{{{
    "code": "InvalidParameter",
    "message": "{{message}}"
  }}}}
}}}}
--------------------------------------------------------------------------------
"""
EXPORT_NOT_READY = (
    "Operation failed due to insufficient permissions on table(s) AuditLogs,AzureActivity,"
    "SigninLogs. Your effective permissions must provide full access to the corresponding "
    "table(s). "
    "See Log Analytics permissions management https://aka.ms/larbac. Operation Id: '0000'"
)


def _log_export_retry(repo: RepoPaths) -> list[str]:
    """ログの書き出しのルールだけが待つパターン（通信のエラーのほかに、書いてあるもの）。"""
    lines = (
        (repo.root / "stacks" / "management" / "log-export.tf")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    start = lines.index('resource "azapi_resource" "log_export" {')
    statement = _statement(lines, start)
    found = re.search(r"error_message_regex\s*=\s*concat\((.*)\)$", statement, re.MULTILINE)
    assert found is not None, "ログの書き出しのルールに、retry がない"
    assert TRANSPORT in found.group(1)
    return re.findall(r'"((?:[^"\\]|\\.)*)"', found.group(1))


def test_the_log_export_waits_for_access_to_a_new_workspace(repo: RepoPaths) -> None:
    """作ったばかりのワークスペースで断られても、待ってやり直す（待たないと、最初のデプロイが落ちる）。"""
    error = EXPORT.format(message=EXPORT_NOT_READY)

    assert any(re.search(pattern, error) for pattern in _log_export_retry(repo))


def test_the_log_export_does_not_wait_for_other_bad_requests(repo: RepoPaths) -> None:
    """設定の誤り（ないテーブルなど）は、待っても直らない。待つと、時間切れまで止まる。"""
    error = EXPORT.format(message="Table 'NoSuchTable' is not supported for export.")

    assert not any(re.search(pattern, error) for pattern in _log_export_retry(repo))


# 2026-12-25 に実環境で返った文面（サブスクリプションの ID は置き換えた）。
# サブスクリプションを作った 1 秒後に、管理グループに置く要求が断られた。
PLACEMENT = """PUT https://management.azure.com/providers/Microsoft.Management/managementGroups/alz-corp/subscriptions/0000
--------------------------------------------------------------------------------
RESPONSE 409: 409 Conflict
ERROR CODE: Conflict
--------------------------------------------------------------------------------
{{
  "error": {{
    "code": "Conflict",
    "message": "{message}"
  }}
}}
--------------------------------------------------------------------------------
"""
STILL_SYNCHRONIZING = (
    "Subscription 0000 is still being synchronized with Management Groups, "
    "so permissions cannot be verified yet. Please retry later."
)


def _placement_retry(repo: RepoPaths) -> list[str]:
    """管理グループに置く操作だけが待つパターン（階層との同期）。"""
    text = (repo.root / "stacks" / "landing-zones" / "main.tf").read_text(encoding="utf-8")
    lines = text.splitlines()
    statement = _statement(lines, lines.index('resource "azapi_resource" "placement" {'))
    assert re.search(r"error_message_regex.*local\.retry_hierarchy_sync", statement)
    found = re.search(r"^\s*retry_hierarchy_sync\s*=\s*\[(.*)\]$", text, re.MULTILINE)
    assert found is not None, "retry_hierarchy_sync がない"
    return re.findall(r'"((?:[^"\\]|\\.)*)"', found.group(1))


def test_placing_a_new_subscription_waits_for_the_hierarchy(repo: RepoPaths) -> None:
    """作ったばかりのサブスクリプションは、階層との同期が終わるまで、管理グループに置けない。

    待たないと、新しく作る払い出しの最初の適用が落ちる（2026-12-25、実環境で起きた）。
    """
    error = PLACEMENT.format(message=STILL_SYNCHRONIZING)

    assert any(re.search(pattern, error) for pattern in _placement_retry(repo))


def test_placing_does_not_wait_for_other_conflicts(repo: RepoPaths) -> None:
    error = PLACEMENT.format(message="The subscription is in a state that does not allow a move.")

    assert not any(re.search(pattern, error) for pattern in _placement_retry(repo))


# 子を消した直後に親を消すと、Azure が返した応答（2026-12-28、DNS Private Resolver で採った。
# 入口［inboundEndpoints］の削除が終わってから 2 秒後。その 1 分後には、入口はなかった）。
CHILDREN_REMAIN = """DELETE https://management.azure.com/subscriptions/0000/resourceGroups/rg-x/providers/Microsoft.Network/dnsResolvers/dnspr-x
--------------------------------------------------------------------------------
RESPONSE 409: 409 Conflict
ERROR CODE: CannotDeleteResource
--------------------------------------------------------------------------------
{
  "error": {
    "code": "CannotDeleteResource",
    "message": "Cannot delete resource while nested resources exist. (…)"
  }
}
--------------------------------------------------------------------------------
"""


def test_children_deleted_a_moment_ago_are_waited_for(repo: RepoPaths) -> None:
    text = (repo.root / "modules" / "config" / "outputs.tf").read_text(encoding="utf-8")
    found = re.search(r'^\s*children\s*=\s*\["([^"]+)"\]$', text, re.MULTILINE)

    assert found is not None
    assert re.search(found.group(1), CHILDREN_REMAIN)


def test_parents_wait_for_their_children_to_disappear(repo: RepoPaths) -> None:
    """location のある子（ARM が一覧に持つ種類）の親は、「子が残っている」を待ってやり直す。"""
    waits = re.compile(r"\bretry[._]children\b")
    guarded: set[str] = set()
    unguarded: set[str] = set()
    for directory in (*(repo.root / "stacks").iterdir(), *(repo.root / "modules").iterdir()):
        blocks: dict[str, str] = {}
        for path in sorted(directory.glob("*.tf")):
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                if found := re.match(r'^resource "azapi_resource" "([a-z0-9_]+)"', line):
                    blocks[found.group(1)] = _statement(lines, index)
        for child in blocks.values():
            parent = re.search(r"^  parent_id\s+=.*\bazapi_resource\.([a-z0-9_]+)", child, re.M)
            if parent is None or not re.search(r"^  location\s+=", child, re.MULTILINE):
                continue
            block = blocks[parent.group(1)]
            if "Microsoft.Resources/resourceGroups@" in block:
                continue
            name = f"{directory.name}: {parent.group(1)}"
            (guarded if waits.search(block) else unguarded).add(name)

    assert unguarded == set()
    # 探し方が合っていることの確認（2026-12-28 の時点で 6）。
    assert len(guarded) >= 6


# 払い出しどうしで共有しているもの（DNS のゾーン、転送ルールセット、ネットワークグループ）に、
# VNet をつなぐ種類。
SHARED_LINKS = ("/virtualNetworkLinks@", "/staticMembers@")


def test_links_to_shared_network_resources_wait_for_other_changes(repo: RepoPaths) -> None:
    """払い出しは同時に進む。共有のものに VNet をつなぐ操作は、ほかの変更を待ってやり直す。"""
    waiting: set[str] = set()
    failing: set[str] = set()
    for path in sorted((repo.root / "stacks" / "landing-zones").glob("*.tf")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if found := re.match(r'^resource "azapi_resource" "([a-z0-9_]+)"', line):
                block = _statement(lines, index)
                if any(kind in block for kind in SHARED_LINKS):
                    waits = "local.retry_network_busy" in block
                    (waiting if waits else failing).add(found.group(1))

    assert failing == set()
    # 探し方が合っていることの確認。
    assert waiting >= {"dns_link", "custom_dns_link", "forwarding_link", "member"}


# ハブの VNet と、そこに付くもの。1 つを変えている途中は、ほかの変更と削除が断られることがある。
ON_THE_HUB = re.compile(
    r"Microsoft\.Network/(virtualNetworks|networkSecurityGroups|routeTables|publicIPAddresses"
    r"|azureFirewalls|virtualNetworkGateways|bastionHosts|dnsResolvers/[a-z]+Endpoints"
    r"|[A-Za-z]+/virtualNetworkLinks)[/@]"
)


def test_everything_on_the_hub_waits_for_other_changes(repo: RepoPaths) -> None:
    waiting: set[str] = set()
    failing: set[str] = set()
    for path in sorted((repo.root / "stacks" / "connectivity").glob("*.tf")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if found := re.match(r'^resource "azapi_resource" "([a-z0-9_]+)"', line):
                block = _statement(lines, index)
                if ON_THE_HUB.search(block):
                    waits = "local.retry_vnet_busy" in block
                    (waiting if waits else failing).add(found.group(1))

    assert failing == set()
    # 探し方が合っていることの確認。
    assert waiting >= {"hub", "hub_subnet", "hub_nsg", "gateway_routes", "public_ip", "firewall"}
