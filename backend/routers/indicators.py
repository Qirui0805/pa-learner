from fastapi import APIRouter, Depends, HTTPException, Query
import aiosqlite
from typing import Optional

from ..database import get_db
from ..services.calculator import calculate

router = APIRouter(prefix="/indicators", tags=["indicators"])

VALID_INDICATORS = {"ma", "ema", "boll", "macd", "rsi", "kdj", "atr", "vwap", "obv"}


@router.get("/{symbol_id}/{indicator}")
async def get_indicator(
    symbol_id: int,
    indicator: str,
    timeframe: Optional[str] = Query(None),
    start: Optional[int] = Query(None),
    end: Optional[int] = Query(None),
    regular_session: bool = Query(False),
    time_window_start: Optional[str] = Query(None),
    time_window_end: Optional[str] = Query(None),
    time_window_timezone: Optional[str] = Query(None),
    period: int = Query(None),
    fast: int = Query(None),
    slow: int = Query(None),
    signal: int = Query(None),
    std_dev: float = Query(None),
    db: aiosqlite.Connection = Depends(get_db),
):
    if indicator.lower() not in VALID_INDICATORS:
        raise HTTPException(400, f"Unknown indicator: {indicator}")

    async with db.execute(
        "SELECT file_path, asset_type, interval FROM symbols WHERE id=?",
        (symbol_id,),
    ) as cur:
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Symbol not found")

    params = {}
    if period is not None:
        params["period"] = period
    if fast is not None:
        params["fast"] = fast
    if slow is not None:
        params["slow"] = slow
    if signal is not None:
        params["signal"] = signal
    if std_dev is not None:
        params["std_dev"] = std_dev

    try:
        result = calculate(
            row["file_path"],
            indicator,
            params,
            timeframe=timeframe,
            start=start,
            end=end,
            regular_session=regular_session,
            time_window_start=time_window_start,
            time_window_end=time_window_end,
            time_window_timezone=time_window_timezone,
            asset_type=row["asset_type"],
            interval=row["interval"],
        )
    except Exception as e:
        raise HTTPException(500, str(e))
    return result
