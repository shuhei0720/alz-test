"""エージェントの評価（docs/adr/ADR-0036 の「評価」、src/alzportal/agents/evaluation.py）。

    uv run pytest tests/agents --agents [--result evaluation.json] [--report report.md]

- `--agents` を付けないと、すべてスキップする（本物の Foundry に聞くので、費用がかかる）。
- 認証は alzkit.credential（CI ではポータルの CI 用の ID、手元では az login）。
  Foundry のリソースで、エージェントの版を作って呼ぶ権限（Azure AI User）と、
  モデルの配置を置いて消す権限が要る。
- まだ置いていないモデルの版は、評価のための配置を一時的に作り、終わったら消す。
- `--result` を付けると、結果のまとめ（管理の画面に出すもの）を JSON で書く。
  `--report` を付けると、同じものを Markdown で書く（パイプラインの記録と、落ちたときの Issue）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from alzkit import config, naming
from alzkit.arm import ArmWriter
from alzkit.config import Agents as AgentSettings
from alzkit.credential import default_credential
from alzkit.paths import RepoPaths
from alzportal.__main__ import build
from alzportal.agents import evaluation
from alzportal.agents.foundry import Foundry
from alzportal.api.common import Services
from alzportal.demo_personas import BY_KEY

PATHS = RepoPaths(Path(__file__).resolve().parents[2])
OUTCOMES = pytest.StashKey[list[evaluation.Outcome]]()
SETTINGS = pytest.StashKey[AgentSettings]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--agents", action="store_true", help="本物のエージェントに聞いて評価する")
    parser.addoption("--result", type=Path, help="結果のまとめを書く JSON のファイル")
    parser.addoption("--report", type=Path, help="結果のまとめを書く Markdown のファイル")


def pytest_configure(config: pytest.Config) -> None:
    config.stash[OUTCOMES] = []


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not config.getoption("--agents"):
        skip = pytest.mark.skip(reason="エージェントの評価は --agents を付けたときだけ実行する")
        for item in items:
            item.add_marker(skip)


def pytest_sessionfinish(session: pytest.Session) -> None:
    outcomes = session.config.stash[OUTCOMES]
    if not outcomes or SETTINGS not in session.config.stash:
        return
    found = evaluation.summary(
        outcomes,
        session.config.stash[SETTINGS],
        at=datetime.now(UTC).isoformat(timespec="seconds"),
        commit=os.environ.get("GITHUB_SHA") or _head(),
    )
    result: Path | None = session.config.getoption("--result")
    if result is not None:
        result.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown: Path | None = session.config.getoption("--report")
    if markdown is not None:
        markdown.write_text(evaluation.report(found, _run_url()), encoding="utf-8")


@dataclass
class Harness:
    services: Services
    foundry: Foundry
    settings: AgentSettings
    outcomes: list[evaluation.Outcome]

    def ask(self, case: evaluation.Case) -> evaluation.Reply:
        principal = BY_KEY[case.persona].principal
        conversation = self.services.agents.start(principal, case.agent, "", case.question)
        turn = conversation["turns"][-1]
        proposal = turn["proposal"]
        if proposal is not None:
            proposal = {key: value for key, value in proposal.items() if key != "id"}
        return evaluation.Reply(
            text=turn["answer"],
            # 断られた呼び出し（上限を超えた分など）は、呼んだうちに入れない。
            tools=tuple(tool["name"] for tool in turn["tools"] if not tool.get("failed")),
            proposal=proposal,
            model=turn["model"],
            yen=float(turn["yen"]),
            seconds=float(turn["seconds"]),
        )

    def grade(self, case: evaluation.Case, reply: evaluation.Reply) -> evaluation.Judgement:
        return evaluation.judge(self.foundry, self.settings, case, reply)


@pytest.fixture(scope="session")
def harness(request: pytest.FixtureRequest) -> Iterator[Harness]:
    platform = config.load(PATHS.config)
    settings = config.load_agents(PATHS.config)
    credential = default_credential(platform.tenant_id)
    with ArmWriter(credential) as arm:
        needed = evaluation.candidates(settings, evaluation.deployed_versions(arm, platform))
        try:
            evaluation.place_candidates(arm, platform, needed)
            used = evaluation.with_candidates(settings, needed)
            request.config.stash[SETTINGS] = settings
            foundry = Foundry(naming.portal(platform).foundry_endpoint, credential)
            services = build(argparse.Namespace(demo=True), foundry=foundry, agent_settings=used)
            yield Harness(services, foundry, used, request.config.stash[OUTCOMES])
        finally:
            evaluation.remove_candidates(arm, platform, evaluation.deployed_versions(arm, platform))


def _run_url() -> str:
    """パイプラインの実行の URL（手元では空）。"""
    if not os.environ.get("GITHUB_RUN_ID"):
        return ""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"


def _head() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
