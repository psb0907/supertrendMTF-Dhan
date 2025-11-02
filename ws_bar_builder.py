# ws_bar_builder.py
from dataclasses import dataclass
from typing import Optional, Dict
import pandas as pd
import numpy as np
from datetime import datetime, timezone

@dataclass
class Bar:
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

class BarBuilder:
    """
    Aggregates tick data (ltp, ts) into rolling time bars (e.g., '1T').

    Usage:
      bb = BarBuilder('1T')
      bb.update(price, ts)   # ts in epoch seconds or aware datetime
      ready = bb.flush_completed_bars()  # returns DataFrame of any completed bars
    """
    def __init__(self, rule: str = "1T"):
        self.rule = rule
        self._cur_start: Optional[pd.Timestamp] = None
        self._cur_bar: Optional[Bar] = None
        self._bars = []  # list of (Timestamp, Bar)

    def _bucket_start(self, ts: pd.Timestamp) -> pd.Timestamp:
        # floor to bucket start (e.g., 10:01:23 -> 10:01:00 for '1T')
        return ts.floor(self.rule)

    def update(self, price: float, ts) -> Optional[pd.DataFrame]:
        if isinstance(ts, (int, float)):
            ts = pd.Timestamp(datetime.fromtimestamp(ts, tz=timezone.utc))
        elif not isinstance(ts, pd.Timestamp):
            ts = pd.Timestamp(ts, tz="UTC")

        start = self._bucket_start(ts)
        if self._cur_start is None:
            self._cur_start = start
            self._cur_bar = Bar(price, price, price, price)
            return None

        if start != self._cur_start:
            # prior bar closed
            self._bars.append((self._cur_start, self._cur_bar))
            self._cur_start = start
            self._cur_bar = Bar(price, price, price, price)
        else:
            b = self._cur_bar
            b.high = max(b.high, price)
            b.low = min(b.low, price)
            b.close = price
        return None

    def flush_completed_bars(self) -> Optional[pd.DataFrame]:
        if not self._bars:
            return None
        idx = [t for t, _ in self._bars]
        data = {
            "Open": [b.open for _, b in self._bars],
            "High": [b.high for _, b in self._bars],
            "Low":  [b.low  for _, b in self._bars],
            "Close":[b.close for _, b in self._bars],
            "Volume":[b.volume for _, b in self._bars],
        }
        df = pd.DataFrame(data, index=pd.DatetimeIndex(idx, name="Date"))
        self._bars.clear()
        return df
