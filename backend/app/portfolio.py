"""Turns holdings + latest prices into values, weights and gains in your base currency."""
from . import config
from . import market_data as md
from . import portfolio_db as db


def valuate(analyses):
    """analyses: {ticker: analysis dict}. Returns positions and totals in BASE_CURRENCY."""
    base = config.settings.BASE_CURRENCY
    fx_cache = {}
    positions, total = [], 0.0
    peaks = db.get_state("peaks", {}) or {}
    for h in db.list_holdings():
        a = analyses.get(h["ticker"]) or {}
        price, ccy = a.get("price"), a.get("currency", "USD")
        if ccy not in fx_cache:
            fx_cache[ccy] = md.fx_rate(ccy, base)
        fx = fx_cache[ccy] or 1.0
        value = (h["quantity"] or 0) * (price or 0) * fx
        gain = ((price / h["avg_cost"] - 1) * 100) if price and h["avg_cost"] else None
        if price and h["quantity"]:
            peaks[h["ticker"]] = max(peaks.get(h["ticker"], 0) or 0, price)
        peak = peaks.get(h["ticker"])
        positions.append({
            "ticker": h["ticker"], "quantity": h["quantity"], "avg_cost": h["avg_cost"],
            "price": price, "currency": ccy, "value_base": round(value, 2),
            "gain_pct": round(gain, 1) if gain is not None else None,
            "from_peak_pct": round((price / peak - 1) * 100, 1) if price and peak else None,
            "is_crypto": a.get("kind") in ("crypto_etf", "crypto"),
            "theme": a.get("theme"), "label": a.get("label"), "score": a.get("score"),
        })
        total += value
    db.set_state("peaks", peaks)
    themes = {}
    for p in positions:
        p["weight_pct"] = round(p["value_base"] * 100 / total, 1) if total else 0.0
        themes[p["theme"] or "other"] = themes.get(p["theme"] or "other", 0) + p["weight_pct"]
    crypto_pct = round(sum(p["weight_pct"] for p in positions if p["is_crypto"]), 1)
    invested_cost = sum((h["quantity"] or 0) * (h["avg_cost"] or 0) for h in db.list_holdings())
    return {
        "base_currency": base, "total_value": round(total, 2), "positions": positions,
        "crypto_pct": crypto_pct, "theme_pct": {k: round(v, 1) for k, v in themes.items()},
        "has_quantities": any((p["quantity"] or 0) > 0 for p in positions),
        "fx": {k: v for k, v in fx_cache.items()},
        "note": "Cost basis is assumed to be in each ticker's own currency." if invested_cost else None,
    }
