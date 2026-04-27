from __future__ import annotations

from typing import Optional

import pandas as pd

NY_TIMEZONE = "America/New_York"


def normalize_timeframe(timeframe: str) -> str:
    raw = timeframe.strip()
    if raw.isdigit():
        return raw
    if raw.endswith("M") and raw[:-1].isdigit():
        return f"{raw[:-1]}mo"

    lower = raw.lower()
    aliases = {
        "daily": "1d",
        "weekly": "1w",
        "monthly": "1mo",
        "1wk": "1w",
        "1hr": "1h",
        "1hour": "1h",
        "60m": "1h",
        "1mon": "1mo",
        "1month": "1mo",
    }
    return aliases.get(lower, lower)


def is_intraday_interval(interval: Optional[str]) -> bool:
    if not interval:
        return False

    normalized = normalize_timeframe(interval)
    return normalized.endswith("m") or normalized.endswith("h")


def filter_time_range(
    df: pd.DataFrame,
    start: Optional[int] = None,
    end: Optional[int] = None,
) -> pd.DataFrame:
    filtered = df
    if start is not None:
        filtered = filtered[filtered["time"] >= start]
    if end is not None:
        filtered = filtered[filtered["time"] <= end]
    return filtered


def filter_regular_session(
    df: pd.DataFrame,
    asset_type: Optional[str],
    interval: Optional[str],
    enabled: bool,
) -> pd.DataFrame:
    if not enabled or asset_type != "stock_us" or not is_intraday_interval(interval):
        return df

    datetimes = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert(NY_TIMEZONE)
    weekday_mask = datetimes.dt.dayofweek < 5
    minutes = datetimes.dt.hour * 60 + datetimes.dt.minute
    session_mask = (minutes >= 9 * 60 + 30) & (minutes < 16 * 60)
    return df[weekday_mask & session_mask]


def _parse_clock_time(value: Optional[str]) -> Optional[int]:
    if not value:
        return None

    stripped = value.strip()
    parts = stripped.split(":")
    if len(parts) != 2:
        return None

    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return None

    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None

    return hour * 60 + minute


def filter_time_window(
    df: pd.DataFrame,
    interval: Optional[str],
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
) -> pd.DataFrame:
    if not is_intraday_interval(interval):
        return df

    start_minutes = _parse_clock_time(start_time)
    end_minutes = _parse_clock_time(end_time)
    if start_minutes is None or end_minutes is None or start_minutes == end_minutes:
        return df

    # Use the stored bar timestamps directly without any timezone conversion.
    datetimes = pd.to_datetime(df["time"], unit="s", utc=True)
    minutes = datetimes.dt.hour * 60 + datetimes.dt.minute

    if start_minutes < end_minutes:
        mask = (minutes >= start_minutes) & (minutes < end_minutes)
    else:
        # Support overnight windows like 22:00 -> 02:00.
        mask = (minutes >= start_minutes) | (minutes < end_minutes)

    return df[mask]


def resample_ohlcv(df: pd.DataFrame, timeframe: Optional[str]) -> pd.DataFrame:
    if not timeframe:
        return df

    normalized = normalize_timeframe(timeframe)
    match = pd.Series([normalized]).str.extract(r"^(\d+)(m|h|d|w|mo)$").iloc[0]
    if match.isna().any():
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    value = int(match[0])
    unit = match[1]
    if unit == "m":
        rule = f"{value}min"
    elif unit == "h":
        rule = f"{value}h"
    elif unit == "d":
        rule = f"{value}D"
    elif unit == "w":
        rule = f"{value}W-MON"
    else:
        rule = f"{value}MS"

    frame = df.copy()
    frame["datetime"] = pd.to_datetime(frame["time"], unit="s", utc=True)
    frame = frame.set_index("datetime")

    aggregated = frame.resample(rule, label="left", closed="left").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna(subset=["open", "high", "low", "close"])

    aggregated["time"] = aggregated.index.astype("int64") // 10**9
    return aggregated.reset_index(drop=True)[["time", "open", "high", "low", "close", "volume"]]
