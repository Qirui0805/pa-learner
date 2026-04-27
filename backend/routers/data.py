from __future__ import annotations
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
import aiosqlite
from pathlib import Path

from ..database import get_db
from ..models import SymbolMeta, OHLCVBar, ImportAKShareRequest, ImportBinanceRequest, ImportYahooRequest
from ..services import importer
from ..services.ohlcv_utils import filter_regular_session, filter_time_range, filter_time_window

router = APIRouter(prefix="/data", tags=["data"])

DATA_DIR = Path(__file__).parent.parent.parent / "data"


@router.get("/symbols", response_model=list[SymbolMeta])
async def list_symbols(db: aiosqlite.Connection = Depends(get_db)):
    async with db.execute("SELECT * FROM symbols ORDER BY created_at DESC") as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


@router.delete("/symbols/{symbol_id}")
async def delete_symbol(symbol_id: int, db: aiosqlite.Connection = Depends(get_db)):
    async with db.execute("SELECT file_path FROM symbols WHERE id=?", (symbol_id,)) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Symbol not found")
    file_path = DATA_DIR / row["file_path"]
    if file_path.exists():
        file_path.unlink()
    await db.execute("DELETE FROM symbols WHERE id=?", (symbol_id,))
    await db.commit()
    return {"ok": True}


@router.post("/import/csv", response_model=SymbolMeta)
async def import_csv(
    file: UploadFile = File(...),
    symbol: str = Form(...),
    exchange: str = Form("CUSTOM"),
    asset_type: str = Form("custom"),
    interval: str = Form("1d"),
    name: str = Form(None),
    db: aiosqlite.Connection = Depends(get_db),
):
    file_bytes = await file.read()
    try:
        meta = await importer.import_csv(
            file_bytes, file.filename or "upload.csv",
            symbol, exchange, asset_type, interval, name, db
        )
    except Exception as e:
        raise HTTPException(400, str(e))
    return meta


@router.post("/import/akshare", response_model=SymbolMeta)
async def import_akshare(req: ImportAKShareRequest, db: aiosqlite.Connection = Depends(get_db)):
    try:
        meta = await importer.import_akshare(
            req.symbol, req.name, req.start, req.end, req.interval, db
        )
    except Exception as e:
        raise HTTPException(400, str(e))
    return meta


@router.post("/import/binance", response_model=SymbolMeta)
async def import_binance(req: ImportBinanceRequest, db: aiosqlite.Connection = Depends(get_db)):
    try:
        meta = await importer.import_binance(req.symbol, req.interval, req.start, req.end, db)
    except Exception as e:
        raise HTTPException(400, str(e))
    return meta


@router.post("/import/yahoo", response_model=SymbolMeta)
async def import_yahoo(req: ImportYahooRequest, db: aiosqlite.Connection = Depends(get_db)):
    try:
        meta = await importer.import_yahoo(
            req.symbol, req.interval, req.start, req.end, req.name, db
        )
    except Exception as e:
        raise HTTPException(400, str(e))
    return meta


@router.get("/ohlcv/{symbol_id}", response_model=list[OHLCVBar])
async def get_ohlcv(
    symbol_id: int,
    start: Optional[int] = None,
    end: Optional[int] = None,
    regular_session: bool = False,
    time_window_start: Optional[str] = None,
    time_window_end: Optional[str] = None,
    time_window_timezone: Optional[str] = None,
    db: aiosqlite.Connection = Depends(get_db),
):
    async with db.execute(
        "SELECT file_path, asset_type, interval FROM symbols WHERE id=?",
        (symbol_id,),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Symbol not found")
    try:
        df = importer.load_ohlcv(row["file_path"])
    except Exception as e:
        raise HTTPException(500, str(e))
    df = filter_regular_session(df, row["asset_type"], row["interval"], regular_session)
    df = filter_time_window(
        df,
        row["interval"],
        start_time=time_window_start,
        end_time=time_window_end,
    )
    df = filter_time_range(df, start, end)
    return df.to_dict(orient="records")
