# Dhan integration thin wrapper.
# Style based on your doc: from dhanhq import dhanhq; dh = dhanhq(client_id, access_token)
# Falls back to a "PaperBroker" if dhanhq is unavailable or credentials missing.

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, List
import pandas as pd

try:
    from dhanhq import dhanhq as DhanHQ  # type: ignore
    _DHAN_AVAILABLE = True
except Exception:
    DhanHQ = None  # type: ignore
    _DHAN_AVAILABLE = False


@dataclass
class DhanConfig:
    client_id: Optional[str] = None
    access_token: Optional[str] = None
    paper_mode: bool = False


class PaperBroker:
    """Simple paper broker that logs orders in memory."""
    def __init__(self):
        self.orders: List[Dict[str, Any]] = []

    def place_order(self, **kwargs) -> Dict[str, Any]:
        ord_obj = {"status": "ok", "order_id": f"paper-{len(self.orders)+1}", **kwargs}
        self.orders.append(ord_obj)
        print("[PaperBroker] Placed order:", ord_obj)
        return ord_obj

    def get_history(self, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError("PaperBroker has no data API. Provide OHLC from elsewhere.")


class DhanClient:
    def __init__(self, config: Optional[DhanConfig] = None):
        self.cfg = config or DhanConfig(
            client_id=os.getenv("DHAN_CLIENT_ID"),
            access_token=os.getenv("DHAN_ACCESS_TOKEN"),
            paper_mode=os.getenv("PAPER_MODE", "false").lower() == "true",
        )

        if self.cfg.paper_mode or not _DHAN_AVAILABLE or not (self.cfg.client_id and self.cfg.access_token):
            self.paper = True
            self.client = PaperBroker()
        else:
            self.paper = False
            self.client = DhanHQ(self.cfg.client_id, self.cfg.access_token)

    # --- Market data ---
    def get_history_df(self, symbol: str, timeframe: str, limit: int = 500, **kwargs) -> pd.DataFrame:
        """
        Fetch OHLC history and return DataFrame with Date, Open, High, Low, Close, Volume.
        Relies on dh.get_history(symbol=..., timeframe=..., limit=...) per your template.
        """
        if self.paper:
            raise RuntimeError("Paper mode has no data API. Use CSV or external feed.")
        resp = self.client.get_history(symbol=symbol, timeframe=timeframe, limit=limit, **kwargs)
        data = resp.get("data", resp)  # accept both shapes
        df = pd.DataFrame(data)
        # Normalize columns
        rename_map = {c: c.strip().title() for c in df.columns}
        df = df.rename(columns=rename_map)

        required = {"Open", "High", "Low", "Close"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"History missing columns: {missing}. Got: {list(df.columns)}")

        if "Date" not in df.columns:
            for cand in ["Datetime", "Time", "Timestamp", "DateTime"]:
                if cand in df.columns:
                    df = df.rename(columns={cand: "Date"})
                    break
        if "Date" not in df.columns:
            raise ValueError("No datetime column found in history response.")

        df["Date"] = pd.to_datetime(df["Date"])
        if "Volume" not in df.columns:
            df["Volume"] = 0
        return df[["Date", "Open", "High", "Low", "Close", "Volume"]].sort_values("Date")

    # --- Orders ---
    def place_order(self, symbol: str, side: str, qty: int, order_type: str = "MARKET", **kwargs) -> Dict[str, Any]:
        """
        Place an order via Dhan or PaperBroker.
        side: 'BUY' or 'SELL'
        order_type: e.g., 'MARKET' or 'LIMIT'
        """
        payload = {"symbol": symbol, "side": side, "qty": int(qty), "order_type": order_type}
        payload.update(kwargs)
        return self.client.place_order(**payload)
