from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..database import DATA_DIR

router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("/{asset_path:path}")
async def get_asset_file(asset_path: str):
    candidate = (DATA_DIR / asset_path).resolve()
    data_root = DATA_DIR.resolve()

    try:
        candidate.relative_to(data_root)
    except ValueError as exc:
        raise HTTPException(400, "Invalid asset path") from exc

    if not candidate.exists() or not candidate.is_file():
        raise HTTPException(404, "Asset not found")

    return FileResponse(Path(candidate))
