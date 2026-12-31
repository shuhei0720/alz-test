"""パイプライン（GitHub Actions）が使う小さな道具。

ワークフローに設定値や命名規則を重ねて書かずに済むよう、config/ から値を作って渡す。
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from alzkit import config, naming
from alzkit.api_versions import (
    IDENTITY_API,
    MANAGEMENT_GROUP_API,
    RESOURCE_GROUP_API,
    ROLE_ASSIGNMENT_API,
)
from alzkit.arm import ArmClient, ArmError, TokenCredential, send
from alzkit.config import Platform, Stack

STATE_KEY = "terraform.tfstate"
STATE_SUFFIX = ".tfstate"
STORAGE_SCOPE = "https://storage.azure.com/.default"
STORAGE_API_VERSION = "2023-11-03"


class SeedMissing(Exception):
    def __init__(self) -> None:
        super().__init__(
            "config/seed.yaml がありません。先に種まき（uv run alzkit seed apply）を実行し、"
            "できたファイルをコミットしてください"
        )


def ready(platform: Platform, config_dir: Path, repository_id: str) -> bool:
    """このリポジトリで、初期設定が済んでいるか。済むまで、パイプラインは Azure につながない。

    ひな形（または、ほかの人のリポジトリ）から作った直後は、元のリポジトリの設定が入っている。
    設定に書いてあるリポジトリが、動いているリポジトリと違えば、まだとみなす。
    """
    if str(platform.github.repository_id) != repository_id:
        return False
    return config.load_plan_client_id(config_dir) is not None


def environment(platform: Platform, client_id: str) -> dict[str, str]:
    """Terraform と実環境テストが Azure にサインインするための環境変数。

    シークレットは含まない。サインインには、GitHub がジョブに発行する OIDC トークンを使う。
    """
    return {
        "ARM_TENANT_ID": platform.tenant_id,
        "ARM_SUBSCRIPTION_ID": platform.control_plane_subscription_id,
        "ARM_CLIENT_ID": client_id,
        "ARM_USE_OIDC": "true",
        # state の読み書きも Entra ID で認証する（ストレージのアクセスキーは無効にしてある）。
        "ARM_USE_AZUREAD": "true",
        # 実環境テスト（alzkit.credential）が読む。
        "AZURE_TENANT_ID": platform.tenant_id,
        "AZURE_CLIENT_ID": client_id,
        # データの一式（Microsoft Fabric）を作るプロバイダー。OIDC のトークンは、自分で取りに行く。
        "FABRIC_TENANT_ID": platform.tenant_id,
        "FABRIC_CLIENT_ID": client_id,
        "FABRIC_USE_OIDC": "true",
        # Databricks の一式を作るプロバイダー。GitHub のトークンを、Entra ID のものに替える。
        "DATABRICKS_AUTH_TYPE": "github-oidc-azure",
    }


def plan_client_id(config_dir: Path) -> str:
    client_id = config.load_plan_client_id(config_dir)
    if client_id is None:
        raise SeedMissing
    return client_id


def lookup_client_id(platform: Platform, arm: ArmClient, identity: str) -> str:
    """CI 用の ID のクライアント ID を Azure から読む。名前は命名規則から決まる。

    ID がまだなければ、空文字。スタックを足す PR では、そのスタックの ID がまだない
    （マージの後に、bootstrap スタックが作る）。plan は、この ID を使わないので進める。
    """
    resource = arm.get_or_none(naming.cicd_identity_id(platform, identity), IDENTITY_API)
    return resource["properties"]["clientId"] if resource else ""


def state_key(instance: str | None = None) -> str:
    """state のファイル名。払い出しのスタックは、払い出しごとに分ける。"""
    return f"{instance}{STATE_SUFFIX}" if instance else STATE_KEY


def backend_config(platform: Platform, stack: str, instance: str | None = None) -> str:
    """`terraform init -backend-config=<ファイル>` に渡す、state の置き場所。"""
    control = naming.control_plane(platform)
    settings = {
        "storage_account_name": control.state_storage_account_name,
        "container_name": naming.state_container(stack),
        "key": state_key(instance),
    }
    return "".join(f'{key} = "{value}"\n' for key, value in settings.items())


def _storage(
    platform: Platform,
    credential: TokenCredential,
    method: str,
    path: str,
    transport: httpx.BaseTransport | None,
) -> httpx.Response | None:
    """state 用のストレージを読む。なければ None。混雑の応答と通信の切断は、待ってやり直す。"""
    control = naming.control_plane(platform)
    url = f"https://{control.state_storage_account_name}.blob.core.windows.net/{path}"
    headers = {
        "Authorization": f"Bearer {credential.get_token(STORAGE_SCOPE).token}",
        "x-ms-version": STORAGE_API_VERSION,
    }
    with httpx.Client(transport=transport, timeout=30) as http:
        response = send(http, method, url, headers=lambda: headers, resend=True)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response


def state_exists(
    platform: Platform,
    credential: TokenCredential,
    stack: str,
    instance: str | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """スタックの state が、もう置かれているか。

    state がないとき、`terraform init` は空の state を書き込もうとする。読み取り専用の ID では
    失敗するので、plan のジョブは先にこれで確かめ、なければ空の状態から plan を作る。
    """
    path = f"{naming.state_container(stack)}/{state_key(instance)}"
    return _storage(platform, credential, "HEAD", path, transport) is not None


def deployed(
    platform: Platform,
    credential: TokenCredential,
    stack: str,
    instance: str | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """スタックがデプロイ済みか（state にリソースがあるか）。削除の後は、空の state が残る。"""
    path = f"{naming.state_container(stack)}/{state_key(instance)}"
    response = _storage(platform, credential, "GET", path, transport)
    return response is not None and bool(response.json().get("resources"))


LANDING_ZONES_STACK = "landing-zones"


def platform_marker(stacks: Sequence[Stack]) -> str:
    """基盤がデプロイ済みかを見るスタック。払い出しの直前にデプロイし、基盤の削除で消えるもの。

    基盤を削除しても残すスタックは飛ばす。残っていても、基盤があるとは限らない。
    デプロイでは後ろ、削除では前にあるので、途中で止まった基盤は、どちらも「まだ」と見える。
    最初にデプロイするスタックで見ると、削除が途中で止まった基盤（最初のスタックは、最後に消える）を
    デプロイ済みと見て、マージや毎日の実行が、消したものを作り直してしまう。
    """
    names = [stack.name for stack in stacks]
    before = stacks[: names.index(LANDING_ZONES_STACK)]
    return [stack for stack in before if stack.removable][-1].name


def platform_deployed(
    platform: Platform,
    credential: TokenCredential,
    stacks: Sequence[Stack],
    *,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """基盤がデプロイ済みか。払い出しの直前にデプロイするスタック（platform_marker）で見る。

    基盤のデプロイの途中と、削除でポリシーを消した後は、デプロイ済みと見ない。
    基盤のパイプライン（マージと毎日の実行）も、払い出しのパイプラインも、これで決める。
    """
    return deployed(platform, credential, platform_marker(stacks), transport=transport)


def landing_zones(
    platform: Platform,
    credential: TokenCredential,
    defined: Iterable[str],
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[str]:
    """パイプラインが扱う払い出しの名前。

    定義（config/landing-zones/）があるものに、定義は消えたが作ったものが残っているものを足す。
    後者は、apply で作ったものを消す。
    """
    names = set(defined)
    listing = _storage(
        platform,
        credential,
        "GET",
        f"{naming.state_container(LANDING_ZONES_STACK)}?restype=container&comp=list",
        transport,
    )
    stored = re.findall(
        rf"<Name>([^<]+){re.escape(STATE_SUFFIX)}</Name>", listing.text if listing else ""
    )
    for name in sorted(set(stored) - names):
        if deployed(platform, credential, LANDING_ZONES_STACK, name, transport=transport):
            names.add(name)
    return sorted(names)


def _changed(root: Path, base: str, directory: str) -> set[str]:
    """`base` から今のコミットまでに、`directory` の中で、足した、変えた、消した定義の名前。"""
    listing = subprocess.run(
        # 名前を変えた定義は、消した定義と足した定義の両方として数える。
        ["git", "diff", "--name-only", "--no-renames", base, "HEAD", "--", directory],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {Path(line).stem for line in listing.splitlines() if line.endswith(".yaml")}


AGENT_PATHS = ("src/alzportal/agents", "config/agents.yaml", "tests/agents")
"""変わると、ポータルを配る前にエージェントを評価するもの（指示文、ツール、モデル、評価の質問）。"""


def agents_changed(root: Path, base: str) -> bool:
    """`base` から今のコミットまでに、エージェントの振る舞いを変えうるものが変わったか。

    評価は本物のモデルに聞くので、費用がかかる。ほかの変更（文書や画面）では評価せず、
    週 1 回の評価に任せる。
    """
    listing = subprocess.run(
        ["git", "diff", "--name-only", base, "HEAD", "--", *AGENT_PATHS],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return bool(listing.strip())


def changed_landing_zones(root: Path, base: str) -> set[str]:
    """`base` から今のコミットまでに、定義を足した、変えた、消した払い出しの名前。

    払い出しのパイプラインは、申請で変わった払い出しだけを扱う。ほかの払い出しには触れない。
    """
    return _changed(root, base, "config/landing-zones")


def changed_teams(root: Path, base: str) -> set[str]:
    """`base` から今のコミットまでに、定義を足した、変えた、消したチームの名前。"""
    return _changed(root, base, "config/teams")


def runs_teams(changed_landing_zones: set[str], changed_teams: set[str]) -> bool:
    """払い出しのパイプラインが、チームのスタック（entra）を動かすか。

    チームの定義が変わったときだけ。どの定義も変わっていない実行（ワークフローだけの変更）は、
    払い出しと同じく、すべてを扱う。
    """
    return bool(changed_teams) or not changed_landing_zones


def select_landing_zones(names: Iterable[str], changed: set[str]) -> list[str]:
    """払い出しのパイプラインが扱う払い出し。`names` は、定義か、作ったものがあるもの。

    定義が変わったものだけにする。1 つも変わっていない実行（ワークフローだけの変更）は、
    すべてを扱う。
    """
    return sorted(name for name in names if not changed or name in changed)


def with_purchases(definitions: Mapping[str, Mapping[str, Any]], names: Iterable[str]) -> list[str]:
    """`names` のうち、定義に予約の購入があるもの。購入のスタックは、これだけを扱う。

    購入の項目は消せないので（plan の検査が断る）、購入のある払い出しから購入が消えることはない。
    定義を消した払い出しと、取り消した払い出しは、扱わない（買ったものは、そのまま残る）。
    """
    return sorted(name for name in names if definitions.get(name, {}).get("purchases"))


class Refused(Exception):
    """パイプラインが、その操作を受け付けない。"""


MAIN_REF = "refs/heads/main"


def landing_zone_mode(
    platform: Platform,
    *,
    event: str,
    ref: str,
    action: str,
    confirm: str,
    deployed: Callable[[], bool],
) -> str:
    """基盤のパイプラインが、今回の実行で何をするか（plan、apply、destroy）。

    - PR: plan
    - main へのマージと、毎日の定期実行: 基盤がデプロイ済みなら apply、なければ plan。
      デプロイ済みの基盤には、新しく足したスタックも、ここでデプロイされる。
      デプロイや削除が途中で止まった基盤は、デプロイ済みと見ない（platform_deployed）。
      続きを作るか、残りを消すかは、人が、もう一度デプロイか削除を起動して決める
    - 手動: plan、deploy（apply）、destroy

    どれも、すべてのスタックが対象。apply と削除は main からだけ。
    削除は、最上位の管理グループ ID の入力が合っているときだけ。
    `deployed` は、基盤がデプロイ済みかを Azure に問い合わせる。要るときだけ呼ぶ。
    """
    if event in ("push", "schedule"):
        mode = "apply" if deployed() else "plan"
    elif event == "workflow_dispatch" and action == "deploy":
        mode = "apply"
    elif event == "workflow_dispatch" and action == "destroy":
        mode = "destroy"
    else:
        mode = "plan"

    if mode != "plan" and ref != MAIN_REF:
        raise Refused(f"デプロイと削除は main からだけ実行できます（今のブランチ: {ref}）")
    if mode == "destroy" and confirm.strip() != platform.root_id:
        raise Refused(
            "基盤を削除するには、confirm に最上位の管理グループ ID"
            "（config/platform.yaml の root_id）を入力してください"
        )
    return mode


def control_plane_mode(*, event: str, ref: str, mode: str) -> str:
    """常設部分のスタックが、今回の実行で何をするか（plan か apply）。

    常設部分は、基盤をデプロイしていなくても、main へのマージと定期実行で適用する。
    基盤のスタックより先に適用するので、足した ID や権限を、同じ実行の後ろのスタックが使える。
    削除はしない（削除のときは、ジョブそのものが動かない）。
    """
    applies = ref == MAIN_REF and (event in ("push", "schedule") or mode == "apply")
    return "apply" if applies else "plan"


def vending_mode(*, event: str, ref: str, deployed: Callable[[], bool]) -> str:
    """払い出しのパイプラインが、今回の実行で何をするか（plan か apply）。

    - PR: plan
    - main へのマージ: 基盤がデプロイ済みなら apply、なければ plan。
      デプロイしていない間の申請は、基盤をデプロイしたときに、基盤のパイプラインがまとめて適用する

    `deployed` は、基盤のスタックがすべてデプロイ済みかを Azure に問い合わせる。要るときだけ呼ぶ。
    """
    return "apply" if event == "push" and ref == MAIN_REF and deployed() else "plan"


# --- 新しく作るサブスクリプション -----------------------------------------------
#
# 作った直後のサブスクリプションは、作った ID の権限（所有者）と、管理グループの階層との同期が、
# まだ行き渡っていない。その間に、作ったのと同じ Terraform の実行で中に触ると、断られ（403）、
# その実行は、30 分やり直しても断られたままだった。失敗したジョブをやり直すと（新しいサインイン）、
# すぐ通った（2026-12-25、実環境で確認）。
# そこで、払い出しのパイプラインは、作るところまでを先に適用し、ここで待ってから、残りを plan して
# 適用する（.github/workflows/terraform.yaml）。残りの Terraform は、待った後のサインインで動く。

SUBSCRIPTION_ALIAS_API = "2021-10-01"
"""サブスクリプションの別名。Terraform（stacks/landing-zones）が作るときと同じ版。"""
HIERARCHY_POLL = 15.0
HIERARCHY_POLLS = 20
"""作ったサブスクリプションが、管理グループの階層に出るのを待つ間隔（秒）と回数。5 分。"""
ALIAS_POLLS = 8
"""作った直後の別名を読み直す回数。間隔は階層と同じで、2 分。"""
SETTLE = 120.0
"""階層に出てから、初めてサブスクリプションの中を読むまでに置く秒数。"""
OWNER_WAITS = (30.0, 60.0, 120.0, 240.0, *(360.0,) * 14)
"""所有者の権限が効いたかを確かめ直すまでの秒数。合わせて 91 分半。

断られた読み取りを短い間隔で繰り返さないように、間隔を広げていく。
実環境では、断られ続けた実行が止まってから 5 分半あとの、新しいサインインが通った
（作ってから 35 分後）。別の回は、作ってから 3 分以内に効いた。長いほうの倍を超えて待つ。
適用のジョブの時間の上限（.github/workflows/terraform.yaml）には、残りの適用の分を残す。"""
READY_CHECKS = 3
READY_GAP = 10.0
"""権限が効いたと見るまでに、続けて通す回数と、その間隔（秒）。毎回、サインインし直す。"""


class SubscriptionNotReady(Exception):
    """新しく作ったサブスクリプションを、まだ使えない。"""


# サブスクリプションの作成を、Azure が断ったとき。2 つ目は、続けて頼みすぎたとき
# （azapi は、時間が切れるまで黙ってやり直すので、文面には時間切れとだけ出る）。
_SUBSCRIPTION_REFUSED = re.compile(
    r"PurchaseNeedsReview"
    r"|Microsoft\.Subscription/aliases/.*(?:TooManyRequests|context deadline exceeded)"
)


def refused_subscription(stderr: str) -> str | None:
    """サブスクリプションの新規作成を断られていれば、理由と、次にすることを返す。

    Azure の文面は「アカウントの対象ではない」としか言わず、することが分からない。
    """
    if not _SUBSCRIPTION_REFUSED.search(" ".join(stderr.replace("│", " ").split())):
        return None
    return (
        "Azure が、サブスクリプションの新規作成を断りました（請求先の審査か、短い間の作りすぎ）。"
        "この基盤の設定の誤りではなく、続けてやり直しても通りません。"
        "急ぐときは、先に用意したサブスクリプションを使います。この払い出しを変える申請を出して、"
        "「既存のサブスクリプション」に ID を入れてください。"
        "新しく作るときは、https://aka.ms/AccountReview から Azure のサポートに相談し、"
        "通るようになってから、失敗したところをやり直してください。"
    )


def new_subscription_step(
    platform: Platform, definitions: Mapping[str, Mapping[str, Any]], arm: ArmClient, name: str
) -> str:
    """この払い出しの適用の前に、することを返す。

    - `none`: 何もしない（定義がないか、既存のサブスクリプションを使う）
    - `create`: 先に、サブスクリプションを作るところまでを適用する
    - `created`: もう作ってある。使えることだけを確かめる

    別名を読めるのは、作った ID だけ。ほかの ID が作った別名は、読めない（401）。
    そのときは `create` を返し、Azure が断る理由を、Terraform の適用に言わせる。
    """
    definition = definitions.get(name)
    if definition is None or definition.get("subscription_id"):
        return "none"
    return "create" if _alias(platform, arm, name) is None else "created"


def wait_for_new_subscription(
    platform: Platform,
    connect: Callable[[], ArmClient],
    name: str,
    *,
    settle: bool,
    sleep: Callable[[float], None] = time.sleep,
    report: Callable[[str], None] = print,
) -> str:
    """新しく作ったサブスクリプションで、作った ID の所有者の権限が効くまで待つ。ID を返す。

    `connect` は、呼ぶたびに、サインインし直したクライアントを返す
    （確かめるたびに、新しいトークンを使う）。
    `settle` は、この実行で作ったとき。管理グループの階層に出るのを待ち、少し置いてから、
    初めてサブスクリプションの中を読む。前の実行で作ったものは、すぐ確かめる。
    """
    with connect() as arm:
        subscription_id = _alias(platform, arm, name)
        # 作った直後は、書いたものが、まだ読めないことがある。
        for _ in range(ALIAS_POLLS if settle else 0):
            if subscription_id is not None:
                break
            sleep(HIERARCHY_POLL)
            subscription_id = _alias(platform, arm, name)
        if subscription_id is None:
            raise SubscriptionNotReady(
                "作ったはずのサブスクリプションの別名を、読めません。"
                "別名を読めるのは、作った ID だけです。"
                "基盤を初期設定からやり直した後なら、払い出しの定義に subscription_id を書いて、"
                "既存のサブスクリプションとして使ってください。"
            )
        if settle:
            _wait_for_hierarchy(platform, arm, subscription_id, sleep, report)
    if settle:
        report(f"{SETTLE:.0f} 秒おいてから、作った ID の権限を確かめる")
        sleep(SETTLE)
    # 前の実行で作ったものは、長くは待たない（権限が外されているなら、待っても効かない）。
    waits = OWNER_WAITS if settle else OWNER_WAITS[:3]
    for wait in (*waits, None):
        if _ready(connect, subscription_id, sleep):
            report("作った ID の所有者の権限が、効いている")
            return subscription_id
        if wait is not None:
            report(f"所有者の権限が、まだ効いていない。{wait:.0f} 秒待って、確かめ直す")
            sleep(wait)
    raise SubscriptionNotReady(
        "払い出し用の ID の、このサブスクリプションでの権限（所有者）が、効いていません。"
        "作った直後なら、しばらくして、失敗したジョブをやり直してください"
        "（作ったサブスクリプションは、そのまま使われます）。"
        "前に作ったものなら、所有者のロールが外されていないかを確かめてください。"
    )


def _alias(platform: Platform, arm: ArmClient, name: str) -> str | None:
    """別名が指すサブスクリプションの ID。別名がないか、読めなければ None。"""
    alias = naming.landing_zone_subscription_name(platform, name)
    path = f"/providers/Microsoft.Subscription/aliases/{alias}"
    try:
        found = arm.get(path, SUBSCRIPTION_ALIAS_API)
    except ArmError as error:
        if error.status_code in (401, 403, 404):
            return None
        raise
    return str(found["properties"]["subscriptionId"]).lower()


def _wait_for_hierarchy(
    platform: Platform,
    arm: ArmClient,
    subscription_id: str,
    sleep: Callable[[float], None],
    report: Callable[[str], None],
) -> None:
    """作ったサブスクリプションが、最上位の管理グループの直下に出るまで待つ。出なくても、先へ進む。

    新しいサブスクリプションは、テナントの既定の管理グループ（種まきが、最上位にする）に置かれる。
    管理グループの側から読む。サブスクリプションの中には、まだ触らない。
    下の一覧（descendants）は使わない。払い出し用の ID のロールでは、何も返らなかった
    （2026-12-25、実環境で確認）。
    """
    top = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
    path = f"{top}/subscriptions/{subscription_id}"
    for attempt in range(HIERARCHY_POLLS):
        try:
            arm.get(path, MANAGEMENT_GROUP_API)
        except ArmError as error:
            # 404 は、まだ出ていない。403 と 409 は、同期の途中に返ることがある。
            if error.status_code not in (403, 404, 409):
                raise
        else:
            report("作ったサブスクリプションが、管理グループの階層に出た")
            return
        if attempt == 0:
            report("作ったサブスクリプションが、管理グループの階層に出るのを待つ")
        sleep(HIERARCHY_POLL)
    report("管理グループの階層に、まだ出ていない。先へ進んで、権限を確かめる")


def _ready(
    connect: Callable[[], ArmClient], subscription_id: str, sleep: Callable[[float], None]
) -> bool:
    """所有者の権限が、続けて効いているか。1 回通っただけでは、効いたと見ない。"""
    for check in range(READY_CHECKS):
        if check:
            sleep(READY_GAP)
        with connect() as arm:
            if not _is_owner(arm, subscription_id):
                return False
    return True


def _is_owner(arm: ArmClient, subscription_id: str) -> bool:
    """このサインインが、サブスクリプションの所有者として通るか。断られたら、まだ。

    権限の一覧は、ロールの割り当ての台帳を読むだけで、作った瞬間から所有者と出る
    （2026-12-25 の割り当ては、作成と同じ秒にできていた。それでも、中への操作は断られた）。
    そこで、中を実際に読んで確かめる。払い出し用の ID は、管理グループからは、
    サブスクリプションの中を読むロールを受け継がない。読めれば、所有者の割り当てで通っている。
    """
    scope = f"/subscriptions/{subscription_id}"
    try:
        permissions = arm.list(
            f"{scope}/providers/Microsoft.Authorization/permissions", ROLE_ASSIGNMENT_API
        )
        if not any("*" in item["actions"] and not item["notActions"] for item in permissions):
            return False
        list(arm.list(f"{scope}/resourcegroups", RESOURCE_GROUP_API))
    except ArmError as error:
        if error.status_code in (401, 403, 404):
            return False
        raise
    return True
