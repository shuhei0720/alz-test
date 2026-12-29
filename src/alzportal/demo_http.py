"""見本の Azure、Entra ID、GitHub、Foundry の応答を作る。"""

from __future__ import annotations

from typing import Any

import httpx


def json_response(body: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)
