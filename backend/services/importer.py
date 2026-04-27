from __future__ import annotations
import io
from pathlib import Path
from datetime import datetime
from typing import Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import aiosqlite

DATA_DIR = Path(__file__).parent.parent.parent / "data"


def _normalize_df(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize arbitrary DataFrame to canonical [time, open, high, low, close, volume]."""
    col_map = {}
    for col in df.columns:
        lc = col.lower().strip()
        if lc in ("date", "datetime", "timestamp", "time", "日期", "时间"):
            col_map[col] = "time"
        elif lc in ("open", "开盘", "开盘价", "open_price"):
            col_map[col] = "open"
        elif lc in ("high", "最高", "最高价", "high_price"):
            col_map[col] = "high"
        elif lc in ("low", "最低", "最低价", "low_price"):
            col_map[col] = "low"
        elif lc in ("close", "收盘", "收盘价", "close_price"):
            col_map[col] = "close"
        elif lc in ("volume", "成交量", "vol"):
            col_map[col] = "volume"
    df = df.rename(columns=col_map)
    required = ["time", "open", "high", "low", "close", "volume"]
    for c in required:
        if c not in df.columns:
            if c == "volume":
                df["volume"] = 0.0
            else:
                raise ValueError(f"Missing required column: {c}")
    df = df[required].copy()
    # Ensure time is unix timestamp (int64 seconds)
    if not pd.api.types.is_integer_dtype(df["time"]):
        df["time"] = pd.to_datetime(df["time"], utc=True, errors="coerce")
        df["time"] = df["time"].astype("int64") // 10**9
    df = df.dropna(subset=["time", "open", "high", "low", "close"])
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    df = df.sort_values("time").reset_index(drop=True)
    return df


def _save_parquet(df: pd.DataFrame, exchange: str, symbol: str, interval: str) -> str:
    """Save DataFrame to parquet, return relative path."""
    folder = DATA_DIR / exchange.upper()
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{symbol.upper()}_{interval}.parquet"
    full_path = folder / filename
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, full_path, compression="snappy")
    return str(full_path.relative_to(DATA_DIR))


async def _upsert_symbol(db: aiosqlite.Connection, symbol: str, name: Optional[str],
                         exchange: str, asset_type: str, interval: str,
                         df: pd.DataFrame, file_path: str) -> dict:
    row_count = len(df)
    start_date = datetime.utcfromtimestamp(int(df["time"].min())).strftime("%Y-%m-%d")
    end_date = datetime.utcfromtimestamp(int(df["time"].max())).strftime("%Y-%m-%d")
    await db.execute("""
        INSERT INTO symbols (symbol, name, exchange, asset_type, interval, row_count,
                             start_date, end_date, file_path)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(symbol, exchange, interval) DO UPDATE SET
            name=excluded.name, row_count=excluded.row_count,
            start_date=excluded.start_date, end_date=excluded.end_date,
            file_path=excluded.file_path
    """, (symbol.upper(), name, exchange.upper(), asset_type, interval,
          row_count, start_date, end_date, file_path))
    await db.commit()
    async with db.execute(
        "SELECT * FROM symbols WHERE symbol=? AND exchange=? AND interval=?",
        (symbol.upper(), exchange.upper(), interval)
    ) as cur:
        row = await cur.fetchone()
    return dict(row)


async def import_csv(file_bytes: bytes, filename: str, symbol: str,
                     exchange: str, asset_type: str, interval: str,
                     name: Optional[str], db: aiosqlite.Connection) -> dict:
    if filename.endswith(".xlsx") or filename.endswith(".xls"):
        df_raw = pd.read_excel(io.BytesIO(file_bytes))
    else:
        for enc in ("utf-8", "gbk", "utf-8-sig"):
            try:
                df_raw = pd.read_csv(io.StringIO(file_bytes.decode(enc)))
                break
            except (UnicodeDecodeError, Exception):
                continue
        else:
            raise ValueError("Cannot decode CSV file")
    df = _normalize_df(df_raw)
    file_path = _save_parquet(df, exchange, symbol, interval)
    return await _upsert_symbol(db, symbol, name, exchange, asset_type, interval, df, file_path)


async def import_akshare(symbol: str, name: Optional[str], start: str, end: str,
                         interval: str, db: aiosqlite.Connection) -> dict:
    import akshare as ak
    interval_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}
    ak_period = interval_map.get(interval, "daily")
    df_raw = ak.stock_zh_a_hist(
        symbol=symbol, period=ak_period,
        start_date=start.replace("-", ""), end_date=end.replace("-", ""),
        adjust="qfq"
    )
    rename_map = {
        "日期": "time", "开盘": "open", "最高": "high",
        "最低": "low", "收盘": "close", "成交量": "volume"
    }
    df_raw = df_raw.rename(columns=rename_map)
    df = _normalize_df(df_raw)
    if name is None:
        name = symbol
    file_path = _save_parquet(df, "SSE", symbol, interval)
    return await _upsert_symbol(db, symbol, name, "SSE", "stock_cn", interval, df, file_path)


async def import_binance(symbol: str, interval: str, start: str, end: str,
                         db: aiosqlite.Connection) -> dict:
    from binance.client import Client
    client = Client()
    klines = client.get_historical_klines(
        symbol.upper(), interval,
        start_str=start, end_str=end
    )
    df_raw = pd.DataFrame(klines, columns=[
        "time", "open", "high", "low", "close", "volume",
        "close_time", "quote_asset_volume", "num_trades",
        "taker_buy_base", "taker_buy_quote", "ignore"
    ])
    df_raw["time"] = df_raw["time"].astype("int64") // 1000  # ms → s
    df = _normalize_df(df_raw)
    file_path = _save_parquet(df, "BINANCE", symbol, interval)
    return await _upsert_symbol(db, symbol, symbol, "BINANCE", "crypto", interval, df, file_path)


async def import_yahoo(symbol: str, interval: str, start: str, end: str,
                       name: Optional[str], db: aiosqlite.Connection) -> dict:
    import yfinance as yf
    ticker = yf.Ticker(symbol)
    df_raw = ticker.history(start=start, end=end, interval=interval, auto_adjust=True)
    df_raw = df_raw.reset_index()
    df_raw.columns = [c.lower() for c in df_raw.columns]
    rename_map = {"date": "time", "datetime": "time", "stock splits": "splits"}
    df_raw = df_raw.rename(columns=rename_map)
    df = _normalize_df(df_raw)
    if name is None:
        info = ticker.info
        name = info.get("shortName", symbol)
    file_path = _save_parquet(df, "YAHOO", symbol, interval)
    return await _upsert_symbol(db, symbol, name, "YAHOO", "stock_us", interval, df, file_path)


def load_ohlcv(file_path: str) -> pd.DataFrame:
    """Load OHLCV parquet from relative path under DATA_DIR."""
    full = DATA_DIR / file_path
    return pq.read_table(full).to_pandas()
