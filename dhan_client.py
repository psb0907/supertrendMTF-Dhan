# dhan_client.py
# Real Dhan integration (v2.1.0 style) for order placement, modification, cancellation & queries.
# Also includes a safe PaperBroker fallback for PAPER_MODE.

import os
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
import pandas as pd

# ---- Paper fallback ----
class PaperBroker:
    def __init__(self):
        self.orders: Dict[str, Dict[str, Any]] = {}
    def place_order(self, **payload) -> Dict[str, Any]:
        oid = f"paper-{uuid.uuid4().hex[:8]}"
        self.orders[oid] = {"orderId": oid, "orderStatus": "PENDING", **payload}
        print("[PaperBroker] place_order:", self.orders[oid])
        return {"orderId": oid, "orderStatus": "PENDING"}
    def modify_order(self, order_id: str, **payload) -> Dict[str, Any]:
        if order_id in self.orders:
            self.orders[order_id].update(payload)
            self.orders[order_id]["orderStatus"] = "TRANSIT"
        print("[PaperBroker] modify_order:", self.orders.get(order_id, {}))
        return {"orderId": order_id, "orderStatus": "TRANSIT"}
    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        if order_id in self.orders:
            self.orders[order_id]["orderStatus"] = "CANCELLED"
        print("[PaperBroker] cancel_order:", order_id)
        return {"orderId": order_id, "orderStatus": "CANCELLED"}
    # Queries
    def get_order_list(self):
        return list(self.orders.values())
    def get_order_by_id(self, order_id: str):
        return self.orders.get(order_id, {})
    def get_trade_book(self, order_id: Optional[str] = None):
        return []
    def get_positions(self):
        return []
    def get_holdings(self):
        return []

# ---- Real Dhan client ----
try:
    from dhanhq import DhanContext, dhanhq  # SDK v2.1.0
    _DHAN_OK = True
except Exception:
    DhanContext = None  # type: ignore
    dhanhq = None       # type: ignore
    _DHAN_OK = False

INSTRUMENTS_CSV = os.getenv(
    "DHAN_INSTRUMENTS_CSV",
    "https://images.dhan.co/api-data/api-scrip-master.csv"
)  # securityId + DISPLAY_NAME etc. :contentReference[oaicite:1]{index=1}

@dataclass
class DhanConfig:
    client_id: Optional[str] = None
    access_token: Optional[str] = None
    paper_mode: bool = False

class DhanClient:
    """
    Thin wrapper over official SDK:
      - Symbol form: "NSE:RELIANCE" / "BSE:TCS" or `security_id` directly.
      - Methods: place_order, modify_order, cancel_order, plus convenience helpers.
      - Product/order/validity enums are mapped to SDK constants.
    """
    def __init__(self, cfg: Optional[DhanConfig] = None):
        self.cfg = cfg or DhanConfig(
            client_id=os.getenv("DHAN_CLIENT_ID"),
            access_token=os.getenv("DHAN_ACCESS_TOKEN"),
            paper_mode=os.getenv("PAPER_MODE", "false").lower() == "true",
        )
        self._csv_df: Optional[pd.DataFrame] = None
        self._sdk = None
        self.paper = self.cfg.paper_mode or (not _DHAN_OK) or not (self.cfg.client_id and self.cfg.access_token)
        if not self.paper:
            ctx = DhanContext(self.cfg.client_id, self.cfg.access_token)
            self._sdk = dhanhq(ctx)  # gives .place_order/.modify_order/.cancel_order etc. :contentReference[oaicite:2]{index=2}
        else:
            self._sdk = PaperBroker()

    # ---------- Instrument / enums ----------
    def _load_instruments(self):
        if self._csv_df is None:
            self._csv_df = pd.read_csv(INSTRUMENTS_CSV)  # DISPLAY_NAME, SYMBOL_NAME, SECURITY_ID... :contentReference[oaicite:3]{index=3}
            # unify column names to uppercase for robust lookup
            self._csv_df.columns = [c.upper() for c in self._csv_df.columns]

    def _resolve_exchange(self, exch: str):
        exch = exch.upper()
        if self.paper:
            return exch  # just echo in paper
        # SDK constants for segments (equity cash):
        # Equity NSE -> self._sdk.NSE ; BSE -> self._sdk.BSE ; F&O -> self._sdk.NSE_FNO etc. :contentReference[oaicite:4]{index=4}
        return {
            "NSE": self._sdk.NSE,
            "BSE": self._sdk.BSE,
            "NSE_FNO": self._sdk.NSE_FNO,
            "MCX": getattr(self._sdk, "MCX", "MCX"),
        }.get(exch, self._sdk.NSE)

    def _resolve_security(self, symbol_or_secid: str) -> Tuple[Any, str, str]:
        """
        Accepts 'NSE:RELIANCE' / 'BSE:TCS' / raw security id ('1333').
        Returns (exchange_segment, security_id, display_name)
        """
        if ":" not in symbol_or_secid:
            # assume raw security id
            return (self._resolve_exchange("NSE"), str(symbol_or_secid), str(symbol_or_secid))

        exch, token = symbol_or_secid.split(":", 1)
        exch_seg = self._resolve_exchange(exch)
        self._load_instruments()
        df = self._csv_df
        # Prefer DISPLAY_NAME exact match; fallbacks if provider changes headers
        for col in ("DISPLAY_NAME", "SM_CUSTOM_SYMBOL", "SYMBOL_NAME", "SM_SYMBOL_NAME"):
            if col in df.columns:
                hit = df[df[col].astype(str).str.upper() == token.upper()]
                if not hit.empty:
                    # security id column candidates:
                    for sidcol in ("SECURITY_ID", "SM_SECURITY_ID", "SECURITYID"):
                        if sidcol in df.columns:
                            secid = str(hit.iloc[0][sidcol])
                            return (exch_seg, secid, str(hit.iloc[0][col]))
        raise ValueError(f"Could not resolve instrument for {symbol_or_secid}. Check token or use security_id.")

    def _enum_tx_side(self, side: str):
        return self._sdk.BUY if str(side).upper() == "BUY" else self._sdk.SELL

    def _enum_order_type(self, order_type: str):
        key = str(order_type).upper()
        return {
            "MARKET": self._sdk.MARKET,
            "LIMIT": self._sdk.LIMIT,
            "STOP_LOSS": self._sdk.STOP_LOSS,
            "STOP_LOSS_MARKET": self._sdk.STOP_LOSS_MARKET,
            "SL": self._sdk.STOP_LOSS,
            "SLM": self._sdk.STOP_LOSS_MARKET,
        }[key]

    def _enum_product(self, product_type: str):
        # SDK uses INTRA (vs docs 'INTRADAY'); handle both. :contentReference[oaicite:5]{index=5}
        key = str(product_type).upper()
        if key == "INTRADAY":
            key = "INTRA"
        return {
            "CNC": self._sdk.CNC,
            "INTRA": self._sdk.INTRA,
            "MARGIN": getattr(self._sdk, "MARGIN", "MARGIN"),
            "MTF": self._sdk.MTF,
            "CO": self._sdk.CO,
            "BO": self._sdk.BO,
        }[key]

    def _enum_validity(self, validity: str):
        key = str(validity).upper()
        return {"DAY": self._sdk.DAY, "IOC": self._sdk.IOC}[key]

    # ---------- Public: core orders ----------
    def place_order(
        self,
        symbol_or_secid: str,
        side: str,
        qty: int,
        *,
        order_type: str = "MARKET",
        price: float = 0.0,
        trigger_price: float = 0.0,
        product_type: str = "INTRA",
        validity: str = "DAY",
        disclosed_quantity: Optional[int] = None,
        bo_profit_value: Optional[float] = None,
        bo_stop_loss_value: Optional[float] = None,
        after_market_order: Optional[bool] = None,
        amo_time: Optional[str] = None,
        correlation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        One unified call for: MARKET/LIMIT/SL/SL-M + CNC/INTRA/MARGIN/MTF/BO/CO.
        Maps to v2 POST /orders via official SDK .place_order()  (fields per docs). :contentReference[oaicite:6]{index=6}
        """
        exch_seg, secid, disp = self._resolve_security(symbol_or_secid)
        payload = {
            "security_id": secid,
            "exchange_segment": exch_seg if self.paper else exch_seg,  # SDK expects enum const
            "transaction_type": side,
            "quantity": int(qty),
            "order_type": order_type,
            "product_type": product_type,
            "price": float(price or 0),
            "trigger_price": float(trigger_price or 0),
            "validity": validity,
        }
        if disclosed_quantity is not None:
            payload["disclosed_quantity"] = int(disclosed_quantity)
        if bo_profit_value is not None:
            payload["bo_profit_value"] = float(bo_profit_value)
        if bo_stop_loss_value is not None:
            payload["bo_stop_loss_value"] = float(bo_stop_loss_value)
        if after_market_order is not None:
            payload["after_market_order"] = bool(after_market_order)
        if amo_time is not None:
            payload["amo_time"] = str(amo_time)
        if correlation_id is None:
            correlation_id = uuid.uuid4().hex
        payload["correlation_id"] = correlation_id  # traceable via GET /orders/external/{id} :contentReference[oaicite:7]{index=7}

        if self.paper:
            # Paper: log & return
            return self._sdk.place_order(**payload)

        # Map strings to SDK enums
        payload["transaction_type"] = self._enum_tx_side(side)
        payload["order_type"] = self._enum_order_type(order_type)
        payload["product_type"] = self._enum_product(product_type)
        payload["validity"] = self._enum_validity(validity)

        # Call SDK
        return self._sdk.place_order(**payload)

    # Convenience helpers
    def buy_market(self, symbol_or_secid: str, qty: int, product_type: str = "INTRA", validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "BUY", qty, order_type="MARKET", product_type=product_type, validity=validity, price=0)

    def sell_market(self, symbol_or_secid: str, qty: int, product_type: str = "INTRA", validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "SELL", qty, order_type="MARKET", product_type=product_type, validity=validity, price=0)

    def buy_limit(self, symbol_or_secid: str, qty: int, price: float, product_type: str = "INTRA", validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "BUY", qty, order_type="LIMIT", price=price, product_type=product_type, validity=validity)

    def sell_limit(self, symbol_or_secid: str, qty: int, price: float, product_type: str = "INTRA", validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "SELL", qty, order_type="LIMIT", price=price, product_type=product_type, validity=validity)

    def buy_sl(self, symbol_or_secid: str, qty: int, trigger_price: float, limit_price: Optional[float] = None, product_type: str = "INTRA", validity: str = "DAY"):
        ot = "STOP_LOSS" if limit_price is not None else "STOP_LOSS_MARKET"
        return self.place_order(symbol_or_secid, "BUY", qty, order_type=ot, trigger_price=trigger_price, price=(limit_price or 0), product_type=product_type, validity=validity)

    def sell_sl(self, symbol_or_secid: str, qty: int, trigger_price: float, limit_price: Optional[float] = None, product_type: str = "INTRA", validity: str = "DAY"):
        ot = "STOP_LOSS" if limit_price is not None else "STOP_LOSS_MARKET"
        return self.place_order(symbol_or_secid, "SELL", qty, order_type=ot, trigger_price=trigger_price, price=(limit_price or 0), product_type=product_type, validity=validity)

    # BO (target + SL deltas) — requires instruments where BO is allowed; values are *offsets* per docs. :contentReference[oaicite:8]{index=8}
    def buy_bo(self, symbol_or_secid: str, qty: int, entry_price: float, target_delta: float, sl_delta: float, validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "BUY", qty, order_type="LIMIT", price=entry_price, product_type="BO", validity=validity, bo_profit_value=target_delta, bo_stop_loss_value=sl_delta)

    def sell_bo(self, symbol_or_secid: str, qty: int, entry_price: float, target_delta: float, sl_delta: float, validity: str = "DAY"):
        return self.place_order(symbol_or_secid, "SELL", qty, order_type="LIMIT", price=entry_price, product_type="BO", validity=validity, bo_profit_value=target_delta, bo_stop_loss_value=sl_delta)

    # ---------- Public: modify/cancel & queries ----------
    def modify_order(self, order_id: str, *, order_type: Optional[str] = None, quantity: Optional[int] = None,
                     price: Optional[float] = None, trigger_price: Optional[float] = None,
                     disclosed_quantity: Optional[int] = None, validity: Optional[str] = None,
                     leg_name: Optional[str] = None):
        """
        Maps to PUT /orders/{order-id}. Fields per docs. :contentReference[oaicite:9]{index=9}
        """
        if self.paper:
            return self._sdk.modify_order(order_id, order_type=order_type, quantity=quantity, price=price, trigger_price=trigger_price, disclosed_quantity=disclosed_quantity, validity=validity, leg_name=leg_name)

        kwargs: Dict[str, Any] = {}
        if order_type: kwargs["order_type"] = self._enum_order_type(order_type)
        if validity:   kwargs["validity"]   = self._enum_validity(validity)
        if leg_name:   kwargs["leg_name"]   = leg_name  # ENTRY_LEG / TARGET_LEG / STOP_LOSS_LEG for BO
        if quantity is not None:        kwargs["quantity"]         = int(quantity)
        if price is not None:           kwargs["price"]            = float(price)
        if trigger_price is not None:   kwargs["trigger_price"]    = float(trigger_price)
        if disclosed_quantity is not None: kwargs["disclosed_quantity"] = int(disclosed_quantity)
        return self._sdk.modify_order(order_id, **kwargs)

    def cancel_order(self, order_id: str):
        """DELETE /orders/{order-id} (SDK wrapper). :contentReference[oaicite:10]{index=10}"""
        return self._sdk.cancel_order(order_id)

    # Queries
    def get_order_list(self):             # GET /orders
        return self._sdk.get_order_list()
    def get_order_by_id(self, order_id):  # GET /orders/{id}
        return self._sdk.get_order_by_id(order_id)
    def get_order_by_correlation(self, correlation_id: str):  # GET /orders/external/{cid}
        return self._sdk.get_order_by_corelationID(correlation_id)  # SDK naming
    def get_trade_book(self, order_id: Optional[str] = None): # GET /trades (or by order)
        if hasattr(self._sdk, "get_trade_book"):
            return self._sdk.get_trade_book(order_id) if order_id else self._sdk.get_trade_book()
        return []
    def get_positions(self):
        return self._sdk.get_positions()
    def get_holdings(self):
        return self._sdk.get_holdings()
