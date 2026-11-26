"""Scores every ticker 0-100 from several angles and explains why.

Stocks:      quality 30 · valuation 20 · trend 15 · dip 20 · sentiment 15
Crypto ETFs: bottom-monitor score 35 · dip 20 · trend 15 · derivatives 15 · fear&greed 15
Other ETFs:  trend 50 · dip 50

Missing pieces are excluded (never counted as good), and the result reports
how much of the model had data (`coverage_pct`). This is a research aid, not
a prediction."""
import logging
import math

import numpy as np
import pandas as pd

from . import market_data as md
from .assets import meta, MONITORED_COINS
from . import portfolio_db as db

log = logging.getLogger(__name__)


def lin(x, lo, hi):
    """Map x linearly onto 0..1 between lo and hi (works with lo > hi for inverse)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    if hi == lo:
        return None
    return float(np.clip((x - lo) / (hi - lo), 0, 1))


def _avg(parts):
    vals = [(v, w) for v, w in parts if v is not None]
    if not vals:
        return None
    return sum(v * w for v, w in vals) / sum(w for _, w in vals)


def _num(d, key):
    v = d.get(key)
    try:
        v = float(v)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------ technicals
def rsi(close, n=14):
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / down.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(down > 0, 100.0)  # no down days at all = maximally overbought


def technicals(df):
    if df is None or len(df) < 30:
        return None
    c = df.close.astype(float)
    price = float(c.iloc[-1])

    def ret(days):
        return (price / float(c.iloc[-days - 1]) - 1) * 100 if len(c) > days else None

    ma50 = float(c.tail(50).mean()) if len(c) >= 50 else None
    ma200 = float(c.tail(200).mean()) if len(c) >= 200 else None
    ma200_prev = float(c.iloc[-221:-21].mean()) if len(c) >= 221 else None
    year = c.tail(252)
    high_52w = float(year.max())
    low_52w = float(year.min())
    running_peak = year.cummax()
    daily = c.pct_change().dropna()
    return {
        "price": round(price, 4),
        "ma50": round(ma50, 4) if ma50 else None,
        "ma200": round(ma200, 4) if ma200 else None,
        "dist_200d_pct": round((price / ma200 - 1) * 100, 2) if ma200 else None,
        "ma200_rising": (ma200 > ma200_prev) if ma200 and ma200_prev else None,
        "golden_cross": (ma50 > ma200) if ma50 and ma200 else None,
        "rsi14": round(float(rsi(c).iloc[-1]), 1) if len(c) > 15 else None,
        "ret_1m_pct": _round(ret(21)), "ret_3m_pct": _round(ret(63)),
        "ret_6m_pct": _round(ret(126)), "ret_1y_pct": _round(ret(252)),
        "high_52w": round(high_52w, 4), "low_52w": round(low_52w, 4),
        "drawdown_from_52w_high_pct": round((price / high_52w - 1) * 100, 2),
        "above_52w_low_pct": round((price / low_52w - 1) * 100, 2) if low_52w else None,
        "max_drawdown_1y_pct": round(float((year / running_peak - 1).min()) * 100, 2),
        "volatility_annual_pct": round(float(daily.tail(252).std() * np.sqrt(252) * 100), 1) if len(daily) > 20 else None,
        "volume_vs_avg": round(float(df.volume.tail(5).mean() / df.volume.tail(60).mean()), 2)
        if "volume" in df and df.volume.tail(60).mean() else None,
    }


def _round(v, n=2):
    return None if v is None else round(v, n)


def trend_score(t):
    if not t:
        return None
    above = None if t["dist_200d_pct"] is None else (1.0 if t["dist_200d_pct"] > 0 else 0.0)
    return _avg([
        (above, 0.35),
        (None if t["golden_cross"] is None else float(t["golden_cross"]), 0.2),
        (None if t["ma200_rising"] is None else float(t["ma200_rising"]), 0.15),
        (lin(t["ret_6m_pct"], -30, 40), 0.3),
    ])


def dip_score(t, crypto=False):
    """High when the price is cheap versus its own recent history."""
    if not t:
        return None
    deep = 70 if crypto else 50
    return _avg([
        (lin(-t["drawdown_from_52w_high_pct"], 5, deep), 0.45),
        (lin(t["rsi14"], 70, 25), 0.3),
        (lin(t["dist_200d_pct"], 30, -30) if t["dist_200d_pct"] is not None else None, 0.25),
    ])


# ---------------------------------------------------------- fundamentals
def fundamentals(info):
    keys = ["revenueGrowth", "earningsGrowth", "grossMargins", "operatingMargins", "profitMargins",
            "returnOnEquity", "trailingPE", "forwardPE", "trailingPegRatio", "pegRatio",
            "priceToSalesTrailing12Months", "enterpriseToEbitda", "freeCashflow", "totalCash", "totalDebt",
            "debtToEquity", "marketCap", "targetMeanPrice", "targetHighPrice", "targetLowPrice",
            "recommendationMean", "numberOfAnalystOpinions", "shortPercentOfFloat",
            "heldPercentInstitutions", "heldPercentInsiders", "beta", "currentPrice"]
    f = {k: _num(info, k) for k in keys}
    f["recommendationKey"] = info.get("recommendationKey")
    f["peg"] = f["trailingPegRatio"] if f["trailingPegRatio"] is not None else f["pegRatio"]
    return f


def quality_score(f):
    net_cash = None
    if f["totalCash"] is not None and f["totalDebt"] is not None:
        net_cash = 1.0 if f["totalCash"] >= f["totalDebt"] else lin(f["totalDebt"] / max(f["totalCash"], 1), 4, 1)
    fcf = None if f["freeCashflow"] is None else (1.0 if f["freeCashflow"] > 0 else 0.0)
    return _avg([
        (lin(f["revenueGrowth"], -0.05, 0.35), 0.3),
        (lin(f["grossMargins"], 0.2, 0.7), 0.15),
        (lin(f["operatingMargins"], 0.0, 0.35), 0.2),
        (fcf, 0.15),
        (net_cash, 0.1),
        (lin(f["returnOnEquity"], 0.0, 0.3), 0.1),
    ])


def valuation_score(f, price):
    upside = None
    if f["targetMeanPrice"] and price:
        upside = f["targetMeanPrice"] / price - 1
    fpe = f["forwardPE"] if f["forwardPE"] and f["forwardPE"] > 0 else None
    return _avg([
        (lin(fpe, 60, 12), 0.35),
        (lin(f["peg"], 3, 0.8) if f["peg"] and f["peg"] > 0 else None, 0.25),
        (lin(upside, -0.1, 0.4), 0.4),
    ]), upside


def sentiment_score(f, x):
    insider = None
    if x.get("insider_net_shares_6m") is not None:
        insider = 0.7 if x["insider_net_shares_6m"] > 0 else 0.4
    surprises = x.get("earnings_surprises_pct") or []
    beat = (sum(1 for s in surprises if s > 0) / len(surprises)) if surprises else None
    rc = x.get("rating_changes_90d") or {}
    ups, downs = rc.get("upgrades", 0), rc.get("downgrades", 0)
    revisions = 0.5 + 0.5 * (ups - downs) / (ups + downs) if (ups + downs) else None
    short = lin(f["shortPercentOfFloat"], 0.2, 0.02) if f["shortPercentOfFloat"] is not None else None
    return _avg([
        (lin(f["recommendationMean"], 3.2, 1.3), 0.3),
        (beat, 0.25),
        (revisions, 0.2),
        (insider, 0.1),
        (short, 0.15),
    ])


# ---------------------------------------------------------------- crypto
_CRYPTO_CACHE = {}


def crypto_context(coin):
    """Bottom-monitor score (BTC/ETH/SOL) plus CoinGlass derivatives for the coin.
    Cached 30 minutes so several ETFs on the same coin share one lookup."""
    import time
    hit = _CRYPTO_CACHE.get(coin)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    out = _crypto_context(coin)
    _CRYPTO_CACHE[coin] = (time.time(), out)
    return out


def _crypto_context(coin):
    out = {"coin": coin, "bottom_score": None, "bottom_label": None, "confirmed_bottom": False,
           "derivatives": None, "caveats": []}
    if coin in MONITORED_COINS:
        try:
            from .main import build_snapshot  # lazy: avoids circular import
            snap = build_snapshot(coin)
            out.update(bottom_score=snap.score, bottom_label=snap.label,
                       confirmed_bottom=snap.confirmed_bottom, derivatives=snap.derivatives,
                       coin_price_usd=snap.price_usd, coin_regime=snap.market_regime,
                       bottom_indicators={i.key: i.score for i in snap.indicators})
            out["caveats"] += snap.caveats
        except Exception as exc:  # noqa: BLE001
            out["caveats"].append(f"Bottom monitor unavailable for {coin}: {type(exc).__name__}")
    else:
        try:
            from .providers import coinglass_derivatives_result
            d, reason = coinglass_derivatives_result(coin)
            out["derivatives"] = d
            if reason:
                out["caveats"].append(reason)
            out["caveats"].append(f"{coin} is not covered by the bottom monitor; rated on ETF price, derivatives and sentiment.")
        except Exception as exc:  # noqa: BLE001
            out["caveats"].append(f"Derivatives unavailable for {coin}: {type(exc).__name__}")
    return out


def derivatives_score(d):
    """Contrarian read: negative funding and long liquidations flushing = fear = better entries."""
    if not d:
        return None
    funding = d.get("funding_rate")
    f_score = lin(funding, 0.05, -0.01) if funding is not None else None
    long_l, short_l = d.get("long_liquidations_24h_usd") or 0, d.get("short_liquidations_24h_usd") or 0
    flush = lin(long_l / (long_l + short_l), 0.4, 0.8) if (long_l + short_l) > 0 else None
    oi = d.get("open_interest_24h_change_pct")
    deleverage = lin(oi, 5, -10) if oi is not None else None
    return _avg([(f_score, 0.5), (flush, 0.25), (deleverage, 0.25)])


def fear_greed_score(fg):
    if not fg:
        return None
    return lin(fg.get("avg_7d", fg.get("value")), 80, 15)


# --------------------------------------------------------------- combine
WEIGHTS = {
    "stock": {"quality": 30, "valuation": 20, "trend": 15, "dip": 20, "sentiment": 15},
    "crypto_etf": {"bottom": 35, "dip": 20, "trend": 15, "derivatives": 15, "fear_greed": 15},
    "crypto": {"bottom": 35, "dip": 20, "trend": 15, "derivatives": 15, "fear_greed": 15},
    "etf": {"trend": 50, "dip": 50},
}


def combine(kind, parts):
    weights = WEIGHTS.get(kind, WEIGHTS["etf"])
    have = {k: v for k, v in parts.items() if k in weights and v is not None}
    total_w = sum(weights[k] for k in have)
    if not total_w:
        return None, 0.0
    score = sum(weights[k] * v for k, v in have.items()) * 100 / total_w
    coverage = total_w * 100 / sum(weights.values())
    return round(score, 1), round(coverage, 0)


def tv_adjustment(ticker):
    alerts = db.recent_tv_alerts(ticker, days=7)
    bull = sum(1 for a in alerts if a["signal"] == "bullish")
    bear = sum(1 for a in alerts if a["signal"] == "bearish")
    return max(-10, min(10, 5 * (bull - bear))), alerts


def label_for(kind, score, parts, tech, fund):
    crypto = kind in ("crypto_etf", "crypto")
    if score is None:
        return "insufficient_data"
    if tech and tech["dist_200d_pct"] is not None and tech["rsi14"] is not None:
        hot = 80 if crypto else 50
        if tech["dist_200d_pct"] > hot and tech["rsi14"] > 72:
            return "trim_zone"
    trend = parts.get("trend")
    if tech and tech["drawdown_from_52w_high_pct"] < -40 and trend is not None and trend < 0.3:
        if crypto:
            if not parts.get("_confirmed_bottom") and (parts.get("bottom") or 0) < 0.5:
                return "falling_knife"
        else:
            weak_business = (parts.get("quality") is not None and parts["quality"] < 0.4) or \
                            (fund and fund.get("revenueGrowth") is not None and fund["revenueGrowth"] < 0)
            if weak_business:
                return "falling_knife"
    overbought = tech is not None and tech.get("rsi14") is not None and tech["rsi14"] > 72
    if score >= 75 and not overbought:  # great name but stretched short-term -> accumulate, not strong buy
        return "strong_buy_zone"
    if score >= 60:
        return "accumulate"
    if score >= 45:
        return "hold"
    return "weak"


def reasons(kind, tech, fund, parts, upside, x, crypto, fg):
    good, bad = [], []
    if tech:
        dd = tech["drawdown_from_52w_high_pct"]
        if dd <= -30:
            good.append(f"{abs(dd):.0f}% below its 52-week high")
        if tech["rsi14"] is not None:
            if tech["rsi14"] < 32:
                good.append(f"oversold (RSI {tech['rsi14']:.0f})")
            elif tech["rsi14"] > 72:
                bad.append(f"overbought (RSI {tech['rsi14']:.0f})")
        if tech["dist_200d_pct"] is not None:
            (good if tech["dist_200d_pct"] > 0 else bad).append(
                f"{'above' if tech['dist_200d_pct'] > 0 else 'below'} 200-day average ({tech['dist_200d_pct']:+.0f}%)")
    if fund:
        g = fund.get("revenueGrowth")
        if g is not None:
            (good if g > 0.15 else bad if g < 0 else good).append(f"revenue growth {g * 100:+.0f}% y/y")
        om = fund.get("operatingMargins")
        if om is not None and om > 0.25:
            good.append(f"operating margin {om * 100:.0f}%")
        elif om is not None and om < 0:
            bad.append("losing money at the operating level")
        fpe = fund.get("forwardPE")
        if fpe and fpe > 0:
            (good if fpe < 20 else bad if fpe > 45 else good).append(f"forward P/E {fpe:.0f}")
        if upside is not None:
            (good if upside > 0.15 else bad if upside < 0 else good).append(f"analyst target {upside * 100:+.0f}% vs price")
    if x:
        rc = x.get("rating_changes_90d") or {}
        if rc.get("downgrades", 0) > rc.get("upgrades", 0):
            bad.append(f"{rc['downgrades']} analyst downgrades in 90d")
        elif rc.get("upgrades", 0) > 0:
            good.append(f"{rc['upgrades']} analyst upgrades in 90d")
    if crypto:
        if crypto.get("bottom_score") is not None:
            msg = f"{crypto['coin']} bottom score {crypto['bottom_score']:.0f} ({crypto['bottom_label']})"
            (good if crypto["bottom_score"] >= 50 else bad).append(msg)
        if crypto.get("confirmed_bottom"):
            good.insert(0, f"{crypto['coin']} CONFIRMED bottom signal")
        d = crypto.get("derivatives") or {}
        if d.get("funding_rate") is not None:
            fr = d["funding_rate"]
            if fr < 0:
                good.append(f"negative funding ({fr:.4f}) - shorts crowded")
            elif fr > 0.03:
                bad.append(f"high funding ({fr:.4f}) - longs crowded")
    if fg and crypto is not None:
        if fg["value"] <= 25:
            good.append(f"crypto Fear&Greed {fg['value']} ({fg['label']})")
        elif fg["value"] >= 75:
            bad.append(f"crypto Fear&Greed {fg['value']} ({fg['label']})")
    return good[:6], bad[:6]


def analyze(ticker, with_extras=True):
    """Full analysis of one ticker. Never raises."""
    inf = md.info(ticker)
    m = meta(ticker, inf)
    kind = m["kind"]
    df = md.history(m["ticker"])
    tech = technicals(df)
    crypto = fund = x = upside = fg = None
    parts = {"trend": trend_score(tech), "dip": dip_score(tech, crypto=m["is_crypto"])}
    caveats = []
    if tech is None:
        caveats.append("No price history from Yahoo Finance.")

    if kind == "stock":
        fund = fundamentals(inf)
        x = md.extras(m["ticker"]) if with_extras else {}
        parts["quality"] = quality_score(fund)
        parts["valuation"], upside = valuation_score(fund, tech["price"] if tech else fund.get("currentPrice"))
        parts["sentiment"] = sentiment_score(fund, x or {})
    elif m["is_crypto"]:
        crypto = crypto_context(m["underlying"])
        caveats += crypto["caveats"]
        parts["bottom"] = crypto["bottom_score"] / 100 if crypto["bottom_score"] is not None else None
        parts["_confirmed_bottom"] = crypto["confirmed_bottom"]
        parts["derivatives"] = derivatives_score(crypto["derivatives"])
        fg = md.fear_greed()
        parts["fear_greed"] = fear_greed_score(fg)

    score, coverage = combine(kind, parts)
    adj, tv = tv_adjustment(m["ticker"])
    if score is not None and adj:
        score = round(max(0, min(100, score + adj)), 1)
    label = label_for(kind, score, parts, tech, fund)
    good, bad = reasons(kind, tech, fund, parts, upside, x, crypto, fg)
    if adj:
        (good if adj > 0 else bad).append(f"TradingView alerts last 7d: {adj:+d} pts")

    return {
        "ticker": m["ticker"], "name": inf.get("shortName") or inf.get("longName") or m.get("name") or m["ticker"],
        "kind": kind, "theme": m.get("theme"), "underlying": m.get("underlying"),
        "currency": (inf.get("currency") or ("CAD" if m["ticker"].endswith(".TO") else "USD")).upper(),
        "price": tech["price"] if tech else _num(inf, "currentPrice"),
        "score": score, "coverage_pct": coverage, "label": label,
        "parts": {k: (round(v * 100, 1) if isinstance(v, float) else v) for k, v in parts.items() if not k.startswith("_")},
        "positives": good, "negatives": bad,
        "technicals": tech, "fundamentals": fund, "analyst_upside_pct": round(upside * 100, 1) if upside is not None else None,
        "extras": x, "crypto": crypto, "fear_greed": fg, "tradingview_alerts": tv,
        "sector": inf.get("sector"), "industry": inf.get("industry"),
        "caveats": caveats, "as_of": md.today(),
    }
