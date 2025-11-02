"""
live_trader.py
Runs a polling loop: fetch OHLC from Dhan, compute Supertrend (MTF), and place/exit orders.

TWEAK ADDED:
- Reads PRODUCT_TYPE and VALIDITY from env (defaults: INTRA + DAY).
- Passes product_type/validity into real order API calls for both entry and exit.
"""

import os
import time
import json
from datetime import datetime, timezone

import pandas as pd
from dotenv import load_dotenv

from dhan_client import DhanClient, DhanConfig
from engine_mtf import STParams, prepare_mtf, latest_signal_and_sl, position_size

# Load .env if present
load_dotenv()

# ------- Core config -------
SYMBOL = os.getenv("SYMBOL", "NSE:RELIANCE")
LTF = os.getenv("LTF", "5T")
HTF = os.getenv("HTF", "1H")
ATR_PERIOD = int(os.getenv("ATR_PERIOD", "10"))
MULTIPLIER = float(os.getenv("MULTIPLIER", "3.0"))
RISK_PER_TRADE = float(os.getenv("RISK_PER_TRADE", "0.01"))
EQUITY = float(os.getenv("EQUITY", "1000000"))
FETCH_LIMIT = int(os.getenv("FETCH_LIMIT", "600"))
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "30"))
HISTORY_TF_LIVE = os.getenv("HISTORY_LTF", "5m")  # Dhan history token for LTF
HISTORY_TF_HTF = os.getenv("HISTORY_HTF", "1h")   # Dhan history token for HTF
STATE_FILE = os.getenv("STATE_FILE", "state.json")

# --- tweak: product & validity are now configurable via env ---
PRODUCT_TYPE = os.getenv("PRODUCT_TYPE", "INTRA")  # e.g., INTRA, CNC, MTF, BO, CO
VALIDITY = os.getenv("VALIDITY", "DAY")            # e.g., DAY or IOC
# ----------------------------

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    return {"position": 0, "entry_price": None, "qty": 0}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def main():
    cfg = DhanConfig(
        client_id=os.getenv("DHAN_CLIENT_ID"),
        access_token=os.getenv("DHAN_ACCESS_TOKEN"),
        paper_mode=os.getenv("PAPER_MODE", "false").lower() == "true",
    )
    broker = DhanClient(cfg)
    state = load_state()

    print("=== Live trader starting ===")
    print(
        f"Symbol={SYMBOL}  LTF={LTF}/{HISTORY_TF_LIVE}  HTF={HTF}/{HISTORY_TF_HTF}  "
        f"PRODUCT_TYPE={PRODUCT_TYPE}  VALIDITY={VALIDITY}  PAPER_MODE={broker.paper}"
    )

    params = STParams(
        atr_period=ATR_PERIOD,
        multiplier=MULTIPLIER,
        risk_per_trade=RISK_PER_TRADE,
        initial_capital=EQUITY,
        ltf=LTF,
        htf=HTF,
    )

    while True:
        try:
            # 1) Fetch histories from Dhan
            df_ltf = broker.get_history_df(symbol=SYMBOL, timeframe=HISTORY_TF_LIVE, limit=FETCH_LIMIT)
            df_htf = broker.get_history_df(symbol=SYMBOL, timeframe=HISTORY_TF_HTF,  limit=FETCH_LIMIT)

            # 2) Combine and compute signals
            df = pd.concat([df_ltf, df_htf]).drop_duplicates(subset=["Date"]).sort_values("Date")
            env = prepare_mtf(df, params)
            ltf_df = env["ltf"]

            # 3) Latest signal + ST line
            signal, st_line = latest_signal_and_sl(ltf_df)
            last_close = float(ltf_df["Close"].iloc[-1])
            now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            print(f"[{now}] Close={last_close:.2f} ST={st_line:.2f} Signal={signal} Pos={state['position']}")

            # 4) Entries / Exits
            if state["position"] == 0:
                if signal in (1, -1):
                    qty = position_size(EQUITY, RISK_PER_TRADE, last_close, st_line)
                    if qty > 0:
                        if signal == 1:
                            # --- tweak: include product_type & validity on entry ---
                            # Option A (convenience helper):
                            resp = broker.buy_market(SYMBOL, qty, product_type=PRODUCT_TYPE, validity=VALIDITY)
                            # Option B (explicit call):
                            # resp = broker.place_order(
                            #     symbol_or_secid=SYMBOL, side="BUY", qty=qty,
                            #     order_type="MARKET", product_type=PRODUCT_TYPE, validity=VALIDITY
                            # )
                            print("Entered LONG:", resp)
                            state = {"position": 1, "entry_price": last_close, "qty": qty}
                            save_state(state)
                        else:
                            # short entry
                            # --- tweak: include product_type & validity on entry ---
                            resp = broker.sell_market(SYMBOL, qty, product_type=PRODUCT_TYPE, validity=VALIDITY)
                            # Or explicit:
                            # resp = broker.place_order(
                            #     symbol_or_secid=SYMBOL, side="SELL", qty=qty,
                            #     order_type="MARKET", product_type=PRODUCT_TYPE, validity=VALIDITY
                            # )
                            print("Entered SHORT:", resp)
                            state = {"position": -1, "entry_price": last_close, "qty": qty}
                            save_state(state)

            else:
                # Exit when opposite flip shows up
                exit_needed = (state["position"] == 1 and signal == -1) or (state["position"] == -1 and signal == 1)
                if exit_needed and state["qty"] > 0:
                    side = "SELL" if state["position"] == 1 else "BUY"
                    # --- tweak: include product_type & validity on exit too ---
                    resp = broker.place_order(
                        symbol_or_secid=SYMBOL,
                        side=side,
                        qty=int(state["qty"]),
                        order_type="MARKET",
                        product_type=PRODUCT_TYPE,
                        validity=VALIDITY,
                    )
                    print("Exited:", resp)
                    state = {"position": 0, "entry_price": None, "qty": 0}
                    save_state(state)

        except Exception as e:
            print("Error in loop:", e)

        time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    main()
