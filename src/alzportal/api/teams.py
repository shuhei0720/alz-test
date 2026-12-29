"""チームと、チームが使える AI・データ・Databricks。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException

from alzkit.config import TEAM_NAME
from alzportal import ai, data, databricks
from alzportal.api.common import Served, Services, Signed
from alzportal.auth import OBJECT_ID, Principal
from alzportal.i18n import t

router = APIRouter()


def team_name(name: str) -> str:
    if not re.fullmatch(TEAM_NAME, name):
        raise HTTPException(
            status_code=404, detail=t("チームが見つかりません", "The team was not found")
        )
    return name


def object_id(value: str) -> str:
    if not OBJECT_ID.fullmatch(value):
        raise HTTPException(
            status_code=422, detail=t("人の指定が正しくありません", "The person is not valid")
        )
    return value


def places(
    services: Services, principal: Principal, name: str, find: Callable[..., list[Any]]
) -> list[dict[str, Any]]:
    """チームが使える一式の置き場所。チームを見られる人にだけ返す。"""
    services.teams.get(principal, team_name(name))
    teams, landing_zones = services.teams.definitions(), services.directory.definitions()
    return [asdict(place) for place in find(name, teams, landing_zones, services.directory.graph)]


@router.get("/api/teams")
def list_teams(services: Served, principal: Signed) -> list[dict[str, Any]]:
    """見えるチーム。基盤管理者はすべて、ほかの人は管理者かメンバーのもの（FR-PRT-29）。"""
    return [asdict(team) for team in services.teams.visible_to(principal)]


@router.get("/api/teams/{name}")
def get_team(services: Served, principal: Signed, name: str) -> dict[str, Any]:
    return asdict(services.teams.get(principal, team_name(name)))


@router.get("/api/teams/{name}/ai")
def team_ai(services: Served, principal: Signed, name: str) -> list[dict[str, Any]]:
    """このチームが使える AI と、その接続先（FR-VND-12）。"""
    return places(services, principal, name, ai.places)


@router.get("/api/teams/{name}/data")
def team_data(services: Served, principal: Signed, name: str) -> list[dict[str, Any]]:
    """このチームが使えるデータの一式と、そのワークスペース（FR-VND-15）。"""
    return places(services, principal, name, data.places)


@router.get("/api/teams/{name}/databricks")
def team_databricks(services: Served, principal: Signed, name: str) -> list[dict[str, Any]]:
    """このチームが使える Databricks と、その入口（FR-VND-16）。"""
    return places(services, principal, name, databricks.places)


@router.get("/api/teams/{name}/candidates")
def team_candidates(
    services: Served, principal: Signed, name: str, q: str = ""
) -> list[dict[str, Any]]:
    """メンバーに足せる人を探す。チームの管理者と基盤管理者だけ。"""
    found = services.teams.candidates(principal, team_name(name), q[:64])
    return [asdict(person) for person in found]


@router.post("/api/teams/{name}/members")
def add_team_member(
    services: Served, principal: Signed, name: str, body: dict[str, Any]
) -> dict[str, Any]:
    """メンバーを足す。申請はいらない（FR-IAM-07）。"""
    person = object_id(str(body.get("id", "")))
    return asdict(services.teams.add(principal, team_name(name), person))


@router.delete("/api/teams/{name}/members/{person}")
def remove_team_member(
    services: Served, principal: Signed, name: str, person: str
) -> dict[str, Any]:
    """メンバーを外す。申請はいらない（FR-IAM-07）。"""
    return asdict(services.teams.remove(principal, team_name(name), object_id(person)))
