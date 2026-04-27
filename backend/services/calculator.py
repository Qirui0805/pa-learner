"""Technical indicator calculation using pandas-ta."""
import pandas as pd
import numpy as np
from typing import Optional
from .importer import load_ohlcv
from .ohlcv_utils import filter_regular_session, filter_time_window, resample_ohlcv


def _strip_nan(
    times: list,
    values: list,
    start: Optional[int] = None,
    end: Optional[int] = None,
) -> list[dict]:
    result = []
    for t, v in zip(times, values):
        if v is not None and not (isinstance(v, float) and np.isnan(v)):
            if start is not None and t < start:
                continue
            if end is not None and t > end:
                continue
            result.append({"time": int(t), "value": float(v)})
    return result


def calculate(
    file_path: str,
    indicator: str,
    params: dict,
    timeframe: Optional[str] = None,
    start: Optional[int] = None,
    end: Optional[int] = None,
    regular_session: bool = False,
    time_window_start: Optional[str] = None,
    time_window_end: Optional[str] = None,
    time_window_timezone: Optional[str] = None,
    asset_type: Optional[str] = None,
    interval: Optional[str] = None,
) -> dict[str, list[dict]]:
    df = load_ohlcv(file_path)
    df = filter_regular_session(df, asset_type, interval, regular_session)
    df = filter_time_window(
        df,
        interval,
        start_time=time_window_start,
        end_time=time_window_end,
    )
    df = resample_ohlcv(df, timeframe)
    times = df["time"].tolist()

    ind = indicator.lower()

    if ind == "ma":
        period = int(params.get("period", 20))
        values = df["close"].rolling(period).mean().tolist()
        return {f"MA{period}": _strip_nan(times, values, start, end)}

    elif ind == "ema":
        period = int(params.get("period", 20))
        values = df["close"].ewm(span=period, adjust=False).mean().tolist()
        return {f"EMA{period}": _strip_nan(times, values, start, end)}

    elif ind == "boll":
        period = int(params.get("period", 20))
        std_dev = float(params.get("std_dev", 2.0))
        ma = df["close"].rolling(period).mean()
        std = df["close"].rolling(period).std()
        upper = (ma + std_dev * std).tolist()
        middle = ma.tolist()
        lower = (ma - std_dev * std).tolist()
        return {
            "BOLL_upper": _strip_nan(times, upper, start, end),
            "BOLL_middle": _strip_nan(times, middle, start, end),
            "BOLL_lower": _strip_nan(times, lower, start, end),
        }

    elif ind == "macd":
        fast = int(params.get("fast", 12))
        slow = int(params.get("slow", 26))
        signal = int(params.get("signal", 9))
        ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
        ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return {
            "MACD": _strip_nan(times, macd_line.tolist(), start, end),
            "MACD_signal": _strip_nan(times, signal_line.tolist(), start, end),
            "MACD_hist": _strip_nan(times, histogram.tolist(), start, end),
        }

    elif ind == "rsi":
        period = int(params.get("period", 14))
        delta = df["close"].diff()
        gain = delta.clip(lower=0).rolling(period).mean()
        loss = (-delta.clip(upper=0)).rolling(period).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi = (100 - 100 / (1 + rs)).tolist()
        return {f"RSI{period}": _strip_nan(times, rsi, start, end)}

    elif ind == "kdj":
        period = int(params.get("period", 9))
        signal = int(params.get("signal", 3))
        low_min = df["low"].rolling(period).min()
        high_max = df["high"].rolling(period).max()
        denom = (high_max - low_min).replace(0, np.nan)
        rsv = (df["close"] - low_min) / denom * 100
        k = rsv.ewm(com=signal - 1, adjust=False).mean()
        d = k.ewm(com=signal - 1, adjust=False).mean()
        j = 3 * k - 2 * d
        return {
            "KDJ_K": _strip_nan(times, k.tolist(), start, end),
            "KDJ_D": _strip_nan(times, d.tolist(), start, end),
            "KDJ_J": _strip_nan(times, j.tolist(), start, end),
        }

    elif ind == "atr":
        period = int(params.get("period", 14))
        high = df["high"]
        low = df["low"]
        close_prev = df["close"].shift(1)
        tr = pd.concat([
            high - low,
            (high - close_prev).abs(),
            (low - close_prev).abs()
        ], axis=1).max(axis=1)
        atr = tr.rolling(period).mean().tolist()
        return {f"ATR{period}": _strip_nan(times, atr, start, end)}

    elif ind == "vwap":
        typical = (df["high"] + df["low"] + df["close"]) / 3
        cumvol = df["volume"].cumsum()
        cumtpvol = (typical * df["volume"]).cumsum()
        vwap = (cumtpvol / cumvol.replace(0, np.nan)).tolist()
        return {"VWAP": _strip_nan(times, vwap, start, end)}

    elif ind == "obv":
        direction = df["close"].diff().apply(lambda x: 1 if x > 0 else (-1 if x < 0 else 0))
        obv = (direction * df["volume"]).cumsum().tolist()
        return {"OBV": _strip_nan(times, obv, start, end)}

    else:
        raise ValueError(f"Unknown indicator: {indicator}")
