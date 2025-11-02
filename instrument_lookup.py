# instrument_lookup.py
import os
import pandas as pd

DHAN_INSTRUMENTS_CSV = os.getenv(
    "DHAN_INSTRUMENTS_CSV",
    "https://images.dhan.co/api-data/api-scrip-master.csv"  # compact list
)

# Dhan Annexure: exchange segment enums
EXCHANGE_SEGMENT = {
    "NSE": 1,   # NSE_EQ
    "BSE": 4,   # BSE_EQ
    "NSE_FNO": 2,
    "MCX": 5,
}

def resolve_instrument(display: str):
    """
    Accepts strings like 'NSE:RELIANCE' or 'BSE:TCS'.
    Returns a tuple: (exchange_segment_id:int, security_id:str, display_name:str)
    """
    exch, symbol = display.split(":", 1)
    seg = EXCHANGE_SEGMENT[exch]

    df = pd.read_csv(DHAN_INSTRUMENTS_CSV)
    # Column names come from Dhan docs; compact CSV has DISPLAY_NAME and SecurityId-like fields.
    # We'll try multiple likely columns for safety:
    cols = {c.lower(): c for c in df.columns}
    name_col = cols.get("display_name") or cols.get("sm_custom_symbol") or cols.get("symbol_name")
    secid_col = cols.get("security_id") or cols.get("sm_security_id") or cols.get("securityid")

    if not name_col or not secid_col:
        raise ValueError(f"Instrument CSV missing expected columns. Got: {list(df.columns)}")

    row = df[df[name_col].str.upper() == symbol.upper()]
    if row.empty:
        # fall back: try SYMBOL_NAME match
        row = df[df[name_col].str.contains(symbol, case=False, na=False)]
        if row.empty:
            raise ValueError(f"Could not resolve {display}. Try a different column or detailed CSV.")

    security_id = str(row.iloc[0][secid_col])
    display_name = str(row.iloc[0][name_col])
    return seg, security_id, display_name
