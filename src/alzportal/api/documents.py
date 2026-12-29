"""文書。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from alzportal.api.common import Served, Signed
from alzportal.i18n import t

router = APIRouter()


@router.get("/api/docs")
def documents(services: Served, principal: Signed) -> list[dict[str, Any]]:
    return services.library.index()


@router.get("/api/docs/search")
def search_documents(services: Served, principal: Signed, q: str = "") -> list[dict[str, Any]]:
    return services.library.search(q)


@router.get("/api/docs/{document_id}")
def document(services: Served, principal: Signed, document_id: str) -> dict[str, Any]:
    entry = services.library.get(document_id)
    if entry is None:
        detail = t("文書が見つかりません", "The document was not found")
        raise HTTPException(status_code=404, detail=detail)
    return {**entry.summary(), "markdown": entry.body}
