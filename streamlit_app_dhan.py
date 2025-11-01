import os
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from engine_mtf import STParams, prepare_mtf, latest_signal_and_sl, position_size
from dhan_client import DhanClient, DhanConfig

# Load .env for convenience
load_dotenv()

st.set_page_config(page_title="Supertrend MTF — Backtest + Live (Dhan)", layout="wide")
st.title("Supertrend (MTF) — Backtest + Live (Dhan)")

tab_bt, tab_live = st.tabs(["Backtest (CSV)", "Live (Dhan)"])

with tab_bt:
    st.subheader("Upload OHLCV CSV")
    uploaded = st.file_uploader("CSV with Date, Open, High, Low, Close, Volume", type=["csv"])

    atr = st.number_input("ATR period", 2, 200, 10, 1)
    mult = st.number_input("ATR multiplier", 1.0, 10.0, 3.0, 0.1)
    ltf = st.selectbox("Lower timeframe (entries)", ["1T","3T","5T","15T","30T","1H"], index=2)
    htf = st.selectbox("Higher timeframe (filter)", ["15T","30T","1H","2H","4H","1D"], index=2)

    if uploaded:
        df = pd.read_csv(uploaded)
        st.dataframe(df.head())
        p = STParams(atr_period=atr, multiplier=mult, ltf=ltf, htf=htf)
        env = prepare_mtf(df, p)
        ldf = env["ltf"]
        st.line_chart(ldf["Close"])
        st.line_chart(ldf["st"])

with tab_live:
    st.subheader("Dhan Live Signal & Trade")
    st.caption("Set env vars DHAN_CLIENT_ID, DHAN_ACCESS_TOKEN or enter below. Use PAPER_MODE for dry-run.")

    colA, colB = st.columns(2)
    with colA:
        client_id = st.text_input("DHAN_CLIENT_ID", os.getenv("DHAN_CLIENT_ID", ""))
        access_token = st.text_input("DHAN_ACCESS_TOKEN", os.getenv("DHAN_ACCESS_TOKEN", ""), type="password")
        paper_mode = st.checkbox("Paper mode", value=os.getenv("PAPER_MODE","false").lower()=="true")
    with colB:
        symbol = st.text_input("Symbol (Dhan format)", os.getenv("SYMBOL", "NSE:RELIANCE"))
        history_ltf = st.text_input("History TF (LTF)", os.getenv("HISTORY_LTF","5m"))
        history_htf = st.text_input("History TF (HTF)", os.getenv("HISTORY_HTF","1h"))
        fetch_limit = st.number_input("Fetch limit", 200, 2000, int(os.getenv("FETCH_LIMIT","600")), 50)

    ltf = st.selectbox("LTF (engine)", ["1T","3T","5T","15T","30T","1H"], index=2, key="live_ltf")
    htf = st.selectbox("HTF (engine)", ["15T","30T","1H","2H","4H","1D"], index=2, key="live_htf")
    atr = st.number_input("ATR period", 2, 200, 10, 1, key="live_atr")
    mult = st.number_input("ATR multiplier", 1.0, 10.0, 3.0, 0.1, key="live_mult")
    equity = st.number_input("Equity (₹)", 10000.0, 1e9, float(os.getenv("EQUITY","1000000")), 1000.0)
    risk = st.number_input("Risk per trade (fraction)", 0.001, 0.2, float(os.getenv("RISK_PER_TRADE","0.01")), 0.001, format="%.3f")

    run_btn = st.button("Check Signal & (Optionally) Place Order")

    if run_btn:
        cfg = DhanConfig(client_id=client_id, access_token=access_token, paper_mode=paper_mode)
        broker = DhanClient(cfg)

        if broker.paper:
            st.warning("PAPER MODE or dhanhq not installed. Orders will be logged only.")

        try:
            df5 = broker.get_history_df(symbol=symbol, timeframe=history_ltf, limit=fetch_limit)
            df1 = broker.get_history_df(symbol=symbol, timeframe=history_htf, limit=fetch_limit)
        except Exception as e:
            st.error(f"Failed to fetch history: {e}")
            st.stop()

        df = pd.concat([df5, df1]).drop_duplicates(subset=["Date"]).sort_values("Date")
        p = STParams(atr_period=atr, multiplier=mult, ltf=ltf, htf=htf)
        env = prepare_mtf(df, p)
        ldf = env["ltf"]
        st.line_chart(ldf["Close"])

        signal, st_line = latest_signal_and_sl(ldf)
        last_close = float(ldf["Close"].iloc[-1])

        st.write({"signal": int(signal), "st_line": st_line, "last_close": last_close})
        if signal != 0:
            qty = position_size(equity, risk, last_close, st_line)
            st.write({"qty": int(qty)})

            place = st.checkbox("Place live order now", value=False)
            if place and qty > 0:
                side = "BUY" if signal == 1 else "SELL"
                try:
                    resp = broker.place_order(symbol=symbol, side=side, qty=int(qty), order_type="MARKET")
                    st.success(f"Order placed: {resp}")
                except Exception as e:
                    st.error(f"Order failed: {e}")
        else:
            st.info("No actionable signal on the latest bar.")
