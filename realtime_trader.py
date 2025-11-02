# realtime_trader.py
import os
import time
import pandas as pd
from dotenv import load_dotenv
from dhanhq import DhanContext, MarketFeed, OrderUpdate  # v2.1.0+ style
from engine_mtf import STParams, prepare_mtf, latest_signal_and_sl, position_size
from instrument_lookup import resolve_instrument
from ws_bar_builder import BarBuilder



CLIENT_ID     = os.getenv("DHAN_CLIENT_ID")
ACCESS_TOKEN  = os.getenv("DHAN_ACCESS_TOKEN")
SYMBOL        = os.getenv("SYMBOL", "NSE:RELIANCE")
ENGINE_LTF    = os.getenv("LTF", "5T")     # pandas resample rule for entries
ENGINE_HTF    = os.getenv("HTF", "1H")     # pandas resample rule for filter
BAR_RULE      = os.getenv("TICK_BAR_RULE", "1T")  # build bars at this base (e.g., 1T)
EQUITY        = float(os.getenv("EQUITY", "1000000"))
RISK          = float(os.getenv("RISK_PER_TRADE", "0.01"))
ATR_PERIOD    = int(os.getenv("ATR_PERIOD", "10"))
MULT          = float(os.getenv("MULTIPLIER", "3.0"))
PLACE_ORDERS  = os.getenv("PLACE_LIVE_ORDERS", "false").lower() == "true"

def main():
    # 1) Resolve Dhan instrument
    exch_id, security_id, disp = resolve_instrument(SYMBOL)
    instruments = [(exch_id, security_id)]  # SDK expects tuples like (segment_id, "SecurityId") – per README

    # 2) Context + MarketFeed
    ctx = DhanContext(CLIENT_ID, ACCESS_TOKEN)

    # Choose mode: Ticker (price+time) is enough to build bars fast; Quote/Full adds volume/depth if you need it.
    feed = MarketFeed(ctx, instruments, mode=MarketFeed.Ticker)

    # Optional: live order status socket
    # order_ws = OrderUpdate(ctx)

    print(f"Streaming {SYMBOL} -> (seg={exch_id}, secId={security_id})  | bar={BAR_RULE}  | LTF={ENGINE_LTF}  HTF={ENGINE_HTF}")

    # 3) Build bars from ticks
    bb = BarBuilder(BAR_RULE)
    hist = pd.DataFrame(columns=["Open","High","Low","Close","Volume"])

    params = STParams(
        atr_period=ATR_PERIOD, multiplier=MULT,
        risk_per_trade=RISK, initial_capital=EQUITY,
        ltf=ENGINE_LTF, htf=ENGINE_HTF
    )

    try:
        feed.run_forever()              # establish WS; the SDK handles pings & binary decode
        while True:
            pkt = feed.get_data()       # non-blocking or short-blocking fetch, returns dict(s)
            if not pkt:
                # slight chill to let next tick arrive; SDK may already block internally
                time.sleep(0.01)
                continue

            # Minimal fields for bar build (from Ticker): price + epoch time
            # MarketFeed v2 sends decoded fields; exact keys depend on mode.
            # Typical keys: {"ltp": float, "ltt": epoch, "securityId": "1333", "exchangeSegment": 1, ...}
            for tick in (pkt if isinstance(pkt, list) else [pkt]):
                price = float(tick.get("ltp") or tick.get("LTP") or 0.0)
                ts    = int(tick.get("ltt") or tick.get("LTT") or time.time())
                if price <= 0:
                    continue
                bb.update(price, ts)

            # pull any completed bars
            newbars = bb.flush_completed_bars()
            if newbars is not None and len(newbars):
                hist = pd.concat([hist, newbars]).sort_index()
                # keep a rolling window to avoid unbounded memory (e.g., last 10k bars)
                hist = hist.iloc[-10000:]

                # 4) Compute Supertrend MTF on the fly using your existing engine
                env = prepare_mtf(hist.reset_index().rename(columns={"index":"Date"}), params)
                ltf = env["ltf"]
                signal, st_line = latest_signal_and_sl(ltf)
                last_close = float(ltf["Close"].iloc[-1])

                print(f"[BAR {hist.index[-1]}] close={last_close:.2f} ST={st_line:.2f} signal={signal}")

                # 5) Optional live execution
                if PLACE_ORDERS and signal != 0:
                    qty = position_size(EQUITY, RISK, last_close, st_line)
                    # If you want to fire orders here: use your existing place_order via REST
                    # (MarketFeed is data-only; orders go via REST dhanhq.dhanhq or your DhanClient wrapper)
                    # Example:
                    #   from dhanhq import dhanhq
                    #   dh = dhanhq(CLIENT_ID, ACCESS_TOKEN)
                    #   dh.place_order(...)
                    # For now, we print the intent:
                    side = "BUY" if signal == 1 else "SELL"
                    print(f"ORDER INTENT: {side} {qty} @ market")
    except KeyboardInterrupt:
        print("Shutting down…")
    finally:
        try:
            feed.close()
        except Exception:
            pass

if __name__ == "__main__":
    main()
