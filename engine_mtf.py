from dataclasses import dataclass
from typing import Dict, Tuple
import numpy as np
import pandas as pd

@dataclass
class STParams:
    atr_period: int = 10
    multiplier: float = 3.0
    risk_per_trade: float = 0.01
    initial_capital: float = 1_000_000.0
    htf: str = "1H"  # higher timeframe for filter (pandas rule)
    ltf: str = "5T"  # lower timeframe for entries (pandas rule)

def _true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["Close"].shift(1)
    tr1 = df["High"] - df["Low"]
    tr2 = (df["High"] - prev_close).abs()
    tr3 = (df["Low"] - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

def wilder_atr(df: pd.DataFrame, period: int) -> pd.Series:
    tr = _true_range(df)
    return tr.ewm(alpha=1/period, adjust=False).mean()

def supertrend(df: pd.DataFrame, atr_period: int = 10, multiplier: float = 3.0) -> pd.DataFrame:
    out = df.copy()
    atr = wilder_atr(out, atr_period)
    hl2 = (out["High"] + out["Low"]) / 2.0
    ub = hl2 + multiplier * atr
    lb = hl2 - multiplier * atr

    fub = ub.copy(); flb = lb.copy()
    st = pd.Series(index=out.index, dtype=float)
    dirn = pd.Series(index=out.index, dtype=int)

    fub.iloc[0] = ub.iloc[0]; flb.iloc[0] = lb.iloc[0]
    st.iloc[0]  = flb.iloc[0]; dirn.iloc[0] = 1

    for i in range(1, len(out)):
        fub.iloc[i] = ub.iloc[i] if (ub.iloc[i] < fub.iloc[i-1]) or (out["Close"].iloc[i-1] > fub.iloc[i-1]) else fub.iloc[i-1]
        flb.iloc[i] = lb.iloc[i] if (lb.iloc[i] > flb.iloc[i-1]) or (out["Close"].iloc[i-1] < flb.iloc[i-1]) else flb.iloc[i-1]
        if out["Close"].iloc[i] <= fub.iloc[i]:
            st.iloc[i] = fub.iloc[i]; dirn.iloc[i] = -1
        else:
            st.iloc[i] = flb.iloc[i]; dirn.iloc[i] = 1

    out["st"] = st
    out["st_dir"] = dirn
    return out

def resample_ohlc(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule).agg({
        "Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"
    }).dropna()

def merge_htf_dir(ltf: pd.DataFrame, htf: pd.DataFrame) -> pd.DataFrame:
    tmp = htf[["st_dir"]].copy(); tmp.columns = ["htf_dir"]
    return pd.merge_asof(
        ltf.sort_index(), tmp.sort_index(),
        left_index=True, right_index=True, direction="backward"
    )

def prepare_mtf(df_raw: pd.DataFrame, p: STParams) -> Dict[str, pd.DataFrame]:
    df = df_raw.copy()
    if "Date" in df.columns:
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.sort_values("Date").set_index("Date")

    ltf = resample_ohlc(df, p.ltf)
    htf = resample_ohlc(df, p.htf)

    ltf = supertrend(ltf, p.atr_period, p.multiplier)
    htf = supertrend(htf, p.atr_period, p.multiplier)

    ltf = merge_htf_dir(ltf, htf)
    ltf["dir_shift"] = ltf["st_dir"].shift(1)
    ltf["flip_to_long"] = (ltf["dir_shift"] == -1) & (ltf["st_dir"] == 1)
    ltf["flip_to_short"] = (ltf["dir_shift"] == 1) & (ltf["st_dir"] == -1)
    ltf["long_entry"] = ltf["flip_to_long"] & (ltf["htf_dir"] == 1)
    ltf["short_entry"] = ltf["flip_to_short"] & (ltf["htf_dir"] == -1)
    return {"ltf": ltf, "htf": htf}

def latest_signal_and_sl(ltf: pd.DataFrame) -> Tuple[int, float]:
    """
    Returns (signal, st_line) for the latest bar.
    signal: 1 (go long), -1 (go short), 0 (no action)
    """
    last = ltf.iloc[-1]
    if last.get("long_entry", False):  return 1, float(last["st"])
    if last.get("short_entry", False): return -1, float(last["st"])
    return 0, float(last["st"])

def position_size(equity: float, risk_perc: float, entry: float, stop: float) -> int:
    risk_ps = abs(entry - stop)
    if risk_ps <= 0:
        return 0
    qty = int(np.floor((equity * risk_perc) / risk_ps))
    return max(qty, 0)
