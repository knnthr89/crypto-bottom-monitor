"""Big-picture market backdrop: are broad markets, chips and crypto in up- or
down-trends, how scared is the market (VIX, crypto Fear & Greed), and what are
rates and the dollar doing."""
from . import market_data as md
from .analysis import technicals

BENCHMARKS = {
    "SPY": "S&P 500", "QQQ": "Nasdaq 100", "SMH": "Semiconductors",
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum",
}


def market_regime():
    rows, ups, total = [], 0, 0
    for sym, name in BENCHMARKS.items():
        t = technicals(md.history(sym))
        if not t:
            continue
        above = t["dist_200d_pct"] is not None and t["dist_200d_pct"] > 0
        total += 1
        ups += 1 if above else 0
        rows.append({"symbol": sym, "name": name, "price": t["price"], "dist_200d_pct": t["dist_200d_pct"],
                     "ret_1m_pct": t["ret_1m_pct"], "drawdown_pct": t["drawdown_from_52w_high_pct"],
                     "trend": "up" if above else "down"})

    def last(sym):
        df = md.history(sym, period="3mo")
        if df is None or df.empty:
            return None, None
        now = float(df.close.iloc[-1])
        prev = float(df.close.iloc[-22]) if len(df) > 22 else None
        return round(now, 2), (round(now - prev, 2) if prev is not None else None)

    vix, vix_chg = last("^VIX")
    tnx, tnx_chg = last("^TNX")
    dxy, dxy_chg = last("DX-Y.NYB")
    fg = md.fear_greed()

    if total == 0:
        state = "unknown"
    elif ups / total >= 0.8 and (vix is None or vix < 22):
        state = "risk_on"
    elif ups / total <= 0.4 or (vix is not None and vix > 28):
        state = "risk_off"
    else:
        state = "mixed"

    notes = []
    if vix is not None:
        notes.append(f"VIX {vix} ({'calm' if vix < 16 else 'normal' if vix < 22 else 'elevated' if vix < 30 else 'panic'})")
    if tnx is not None and tnx_chg is not None:
        notes.append(f"10y yield {tnx}% ({tnx_chg:+.2f} in 1m)")
    if dxy is not None and dxy_chg is not None:
        notes.append(f"US dollar index {dxy} ({dxy_chg:+.2f} in 1m) - a rising dollar usually weighs on crypto")
    if fg:
        notes.append(f"Crypto Fear&Greed {fg['value']} ({fg['label']}), 30d avg {fg['avg_30d']}")
    return {"state": state, "benchmarks": rows, "vix": vix, "us10y": tnx, "dxy": dxy,
            "fear_greed": fg, "notes": notes}
