"""Serve the single-page dashboard shell."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)

_INDEX_FILE = Path(__file__).resolve().parent.parent / "templates" / "index.html"


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(
        _INDEX_FILE,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )
