"""ポータルの起動（src/alzportal/__main__.py）。本番の部品の組み立て。"""

from __future__ import annotations

import argparse

import pytest
from fastapi.testclient import TestClient

from alzkit.paths import RepoPaths
from alzportal import __main__ as main
from alzportal.app import create_app

IDENTITY = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg"
    "/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id"
)


@pytest.mark.parametrize("mail", [False, True])
def test_production_parts_fit_together(
    repo: RepoPaths, monkeypatch: pytest.MonkeyPatch, mail: bool
) -> None:
    """見本ではない部品を、マネージド ID で組み立てられること（引数の過不足は、ここで分かる）。

    ほかのテストは、見本のデータの組み立てを使う。Azure には、つながない（組み立てるだけ）。
    """
    monkeypatch.setenv("ALZPORTAL_REPO", str(repo.root))
    monkeypatch.setenv("ALZPORTAL_IDENTITY", IDENTITY)
    if mail:
        monkeypatch.setenv("ALZPORTAL_MAIL_ENDPOINT", "https://mail.example.com")
        monkeypatch.setenv("ALZPORTAL_MAIL_SENDER", "DoNotReply@example.com")

    services = main.build(argparse.Namespace(demo=False, as_user=None, admin=False))

    assert services.demo is None
    client = TestClient(create_app(services))
    # サインインしていない人には、何も見せない（Azure に聞く前に断る）。
    assert client.get("/api/subscriptions").status_code == 401


def test_demo_parts_fit_together(repo: RepoPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    """見本の組み立ても、引数の過不足がないこと。画面のテストを待たずに分かる。"""
    monkeypatch.setenv("ALZPORTAL_REPO", str(repo.root))
    services = main.build(argparse.Namespace(demo=True, as_user=None, admin=True))
    assert services.demo is not None
