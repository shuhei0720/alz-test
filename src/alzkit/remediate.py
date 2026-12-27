"""ポリシーの修復。

自動修復型のポリシー（DeployIfNotExists、Modify）は、割り当てた後に作られたリソースしか直さない。
割り当てより前からあるもの（サブスクリプションそのものを含む）は、修復タスクを作って直す。

1. 基盤の階層の下にあるサブスクリプションで、ポリシーの評価をやり直す
2. 自動修復型のポリシーに非準拠のリソースを、サブスクリプションと割り当てごとに数える
3. その組ごとに修復タスクを作り、終わるまで待つ

AMBA の割り当ての修復は、AMBA のアラートの置き場所（リソースグループ）を Terraform が
作ったサブスクリプションでだけ行う。まだないサブスクリプション（AMBA を有効にした直後の、
払い出したサブスクリプション）では、次の実行に回す。AMBA のポリシーは、置き場所がなければ、
同じ名前で作る。そうなると、あとで払い出しのスタックが置き場所を作るときに「既にある」で
失敗する（このスタックは、払い出しのスタックより先に動く）。

数えるのは、1 の評価が書いた記録だけ。割り当てを外したり、効果を無効に変えたりしても、
前の記録は 1 日ほど残る。その記録に修復タスクを作ると、失敗する。

同じリソースを書き換える修復タスクは、同時に動かさない（`rounds`）。直せなかったものは、
1 本ずつ、もう一度だけ直す。それでも直らなければ、基盤のサブスクリプションのものは失敗、
払い出したサブスクリプションのものは警告にする。利用者のリソースの作り方が理由で直せないこと
（ほかのポリシーが断る、ロックがある、など）があり、それで基盤の実行全体を止めないため。
非準拠のままのものは、ポータルのポリシーの画面に出る。
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime

from alzkit import naming
from alzkit.api_versions import MANAGEMENT_GROUP_API, RESOURCE_GROUP_API
from alzkit.arm import ArmWriter
from alzkit.config import Platform

STATES_API = "2019-10-01"
REMEDIATION_API = "2021-10-01"
GROUP_TYPE = "microsoft.management/managementgroups"
INSIGHTS = "providers/Microsoft.PolicyInsights"
NON_COMPLIANT = (
    "complianceState eq 'NonCompliant' and "
    "(policyDefinitionAction eq 'deployifnotexists' or policyDefinitionAction eq 'modify')"
)
COLUMNS = "policyAssignmentId, policyDefinitionId, policyDefinitionReferenceId, timestamp"
SUCCEEDED = {"succeeded", "complete"}
FINISHED = SUCCEEDED | {"failed", "canceled"}


@dataclass(frozen=True)
class Target:
    """修復タスク 1 つの対象。"""

    subscription_id: str
    assignment_id: str
    reference_id: str
    """イニシアティブの中のポリシー。単独のポリシーの割り当てなら空。"""
    resources: int
    definition_id: str
    """修復を行うポリシーの定義。同じ定義の修復は、同じリソースを書き換える。"""

    @property
    def label(self) -> str:
        name = self.assignment_id.rsplit("/", 1)[-1]
        return f"{self.subscription_id} {name} {self.reference_id}".rstrip()


@dataclass(frozen=True)
class Result:
    target: Target
    state: str
    failed: int = 0
    """直せなかったリソースの数。修復タスクは、一部のリソースで失敗しても「成功」で終わる。"""

    @property
    def succeeded(self) -> bool:
        return self.state.lower() in SUCCEEDED and not self.failed


def subscriptions(arm: ArmWriter, platform: Platform) -> list[str]:
    """基盤の階層（本番）の下にあるサブスクリプション。"""
    top = naming.management_group_resource_id(naming.management_group_ids(platform)["root"])
    return sorted(
        item["name"]
        for item in arm.list(f"{top}/descendants", MANAGEMENT_GROUP_API)
        if item["type"].lower() != GROUP_TYPE
    )


def evaluate(arm: ArmWriter, subscription_ids: list[str]) -> None:
    """ポリシーの評価をやり直し、終わるまで待つ。数分かかるので、まとめて頼んでから待つ。"""

    def run(subscription_id: str) -> None:
        # 通信が切れたら、送り直す。評価が動いている間にもう一度頼んでも、新しい評価は始まらず、
        # 動いている評価の状態が返る（Microsoft の文書）。
        arm.post(
            f"/subscriptions/{subscription_id}/{INSIGHTS}/policyStates/latest/triggerEvaluation",
            STATES_API,
            resend=True,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(run, subscription_ids))


def targets(
    arm: ArmWriter, subscription_ids: list[str], since: datetime | None = None
) -> list[Target]:
    """自動修復型のポリシーに非準拠のリソースがある組。`since` より前の記録は数えない。"""
    # 時刻は ISO 8601 の UTC なので、文字列のまま比べられる。
    oldest = since.strftime("%Y-%m-%dT%H:%M:%S") if since else ""
    found = []
    for subscription_id in subscription_ids:
        rows = arm.query(
            f"/subscriptions/{subscription_id}/{INSIGHTS}/policyStates/latest/queryResults",
            STATES_API,
            **{"$filter": NON_COMPLIANT, "$select": COLUMNS},
        )
        fresh = [row for row in rows if row["timestamp"] >= oldest]
        counts = Counter(
            (row["policyAssignmentId"], row.get("policyDefinitionReferenceId") or "")
            for row in fresh
        )
        definitions = {
            (row["policyAssignmentId"], row.get("policyDefinitionReferenceId") or ""): str(
                row["policyDefinitionId"]
            ).lower()
            for row in fresh
        }
        found += [
            Target(subscription_id, assignment_id, reference_id, resources, definitions[key])
            for key, resources in sorted(counts.items())
            for assignment_id, reference_id in [key]
        ]
    return found


def held_back(
    arm: ArmWriter, platform: Platform, found: list[Target], amba_assignments: Collection[str]
) -> list[Target]:
    """AMBA の割り当ての修復のうち、まだ AMBA の置き場所がないサブスクリプションのもの。

    次の実行に回す。
    """
    names = {name.lower() for name in amba_assignments}
    amba = [target for target in found if target.assignment_id.rsplit("/", 1)[-1].lower() in names]
    missing = {
        subscription_id
        for subscription_id in {target.subscription_id for target in amba}
        if arm.get_or_none(
            naming.subscription_settings(platform, subscription_id)["amba_resource_group_id"],
            RESOURCE_GROUP_API,
        )
        is None
    }
    return [target for target in amba if target.subscription_id in missing]


def rounds(found: list[Target]) -> list[list[Target]]:
    """同じリソースを書き換える修復を、同じ回に入れない分け方。

    同じサブスクリプションで、同じ定義を 2 つの割り当てが使っていると、2 本の修復タスクが
    同じリソースを同時に書き、後から届いた方が断られる（429 か 412）。VNet を DDoS 保護プランに
    関連付ける Modify が、そうなっている（production、2026-12-20。ハブの VNet 2 つを 2 本が
    同時に書き、どちらのタスクも 2 件のうち 1 件を直せなかった）。
    """
    batches: list[list[Target]] = []
    seen: Counter[tuple[str, str]] = Counter()
    for target in found:
        key = (target.subscription_id, target.definition_id)
        if seen[key] == len(batches):
            batches.append([])
        batches[seen[key]].append(target)
        seen[key] += 1
    return batches


def remediate(
    arm: ArmWriter, platform: Platform, found: list[Target], *, again: bool = False
) -> list[Result]:
    """修復タスクを作り、すべて終わるまで待つ。`again` は、同じ実行の中でのやり直し。"""
    # 修復タスクは作り直せないので、実行のたびに（やり直しでも）名前を変える。
    stamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S") + ("-2" if again else "")
    started = []
    for target in found:
        key = f"{target.assignment_id}|{target.reference_id}".lower()
        digest = hashlib.sha256(key.encode()).hexdigest()[:12]
        path = (
            f"/subscriptions/{target.subscription_id}/{INSIGHTS}/remediations/"
            f"{platform.root_id}-{digest}-{stamp}"
        )
        properties = {
            "policyAssignmentId": target.assignment_id,
            "resourceDiscoveryMode": "ExistingNonCompliant",
        }
        if target.reference_id:
            properties["policyDefinitionReferenceId"] = target.reference_id
        arm.put(path, REMEDIATION_API, {"properties": properties})
        started.append((target, path))

    def state(task: dict) -> str:
        return str(task["properties"].get("provisioningState", ""))

    results = []
    for target, path in started:
        task = arm.wait_for(path, REMEDIATION_API, lambda task: state(task).lower() in FINISHED)
        status = task["properties"].get("deploymentStatus") or {}
        results.append(Result(target, state(task), int(status.get("failedDeployments") or 0)))
    return results


@dataclass(frozen=True)
class Outcome:
    results: list[Result]
    held_back: list[Target]
    """次の実行に回した修復（AMBA の置き場所が、まだないサブスクリプション）。"""

    def failures(self, platform: Platform) -> tuple[list[Result], list[Result]]:
        """直せなかった修復。基盤のサブスクリプションのものと、払い出したもの。"""
        own = {subscription_id.lower() for subscription_id in platform.subscriptions.values()}
        failed = [result for result in self.results if not result.succeeded]
        mine = [result for result in failed if result.target.subscription_id.lower() in own]
        return mine, [result for result in failed if result not in mine]


def run(
    arm: ArmWriter,
    platform: Platform,
    *,
    amba_assignments: Collection[str] = (),
    skip_evaluation: bool = False,
) -> Outcome:
    subscription_ids = subscriptions(arm, platform)
    since = None
    if not skip_evaluation:
        since = datetime.now(UTC)
        evaluate(arm, subscription_ids)
    found = targets(arm, subscription_ids, since)
    later = held_back(arm, platform, found, amba_assignments)
    now = [target for target in found if target not in later]
    results = [result for batch in rounds(now) for result in remediate(arm, platform, batch)]
    # ほかの操作との重なりや、流量の制限のような、一時的な失敗に備える。直せなかったものだけを、
    # ほかの修復がすべて終わってから、1 本ずつ、もう一度だけ直す。
    for index, result in enumerate(results):
        if not result.succeeded:
            results[index] = remediate(arm, platform, [result.target], again=True)[0]
    return Outcome(results, later)
