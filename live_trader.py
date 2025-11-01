import os, time, json
from datetime import datetime, timezone
import pandas as pd
from dotenv import load_dotenv

from dhan_client import DhanClient, DhanConfig
from engine_mtf import STParams, prepare_mtf, latest_signal_and_sl, position_size

# Load .env if present
load_dotenv()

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
    print(f"Symbol={SYMBOL} LTF={LTF}/{HISTORY_TF_LIVE} HTF={HTF}/{HISTORY_TF_HTF} PAPER_MODE={broker.paper}")
    params = STParams(
        atr_period=ATR_PERIOD, multiplier=MULTIPLIER,
        risk_per_trade=RISK_PER_TRADE, initial_capital=EQUITY,
        ltf=LTF, htf=HTF
    )

    while True:
        try:
            # 1) Fetch latest candles (per doc’s API shape)
            df5 = broker.get_history_df(symbol=SYMBOL, timeframe=HISTORY_TF_LIVE, limit=FETCH_LIMIT)
            df1 = broker.get_history_df(symbol=SYMBOL, timeframe=HISTORY_TF_HTF,  limit=FETCH_LIMIT)

            # 2) Combine and compute signals
            df = pd.concat([df5, df1]).drop_duplicates(subset=["Date"]).sort_values("Date")
            env = prepare_mtf(df, params)
            ltf = env["ltf"]

            # 3) Latest actionable signal + SL line
            signal, st_line = latest_signal_and_sl(ltf)
            last_close = float(ltf["Close"].iloc[-1])
            now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            print(f"[{now}] Close={last_close:.2f} ST={st_line:.2f} Signal={signal} Pos={state['position']}")

            # 4) Entries / Exits
            if state["position"] == 0:
                if signal in (1, -1):
                    qty = position_size(EQUITY, RISK_PER_TRADE, last_close, st_line)
                    if qty > 0:
                        side = "BUY" if signal == 1 else "SELL"
                        resp = broker.place_order(symbol=SYMBOL, side=side, qty=qty, order_type="MARKET")
                        print(f"Entered {'LONG' if signal==1 else 'SHORT'}:", resp)
                        state = {"position": signal, "entry_price": last_close, "qty": qty}
                        save_state(state)
            else:
                # exit on opposite flip (close-based)
                if (state["position"] == 1 and signal == -1) or (state["position"] == -1 and signal == 1):
                    side = "SELL" if state["position"] == 1 else "BUY"
                    resp = broker.place_order(symbol=SYMBOL, side=side, qty=state["qty"], order_type="MARKET")
                    print("Exited:", resp)
                    state = {"position": 0, "entry_price": None, "qty": 0}
                    save_state(state)

        except Exception as e:
            print("Error in loop:", e)

        time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    main()
