"""Rules that turn the daily analysis into alerts. Each alert has a key so the
same message is not repeated for several days. Sell-side rules are written as
'review / consider' prompts: they tell you a rule fired and why, you decide."""
from datetime import date, datetime

from . import config
from . import portfolio_db as db

COOLDOWN_DAYS = {"buy": 7, "bottom": 14, "trim": 7, "review": 14, "profit": 30,
                 "fundamental": 30, "earnings": 5, "knife": 14, "concentration": 30}


def _alert(kind, ticker, message, rule):
    return {"kind": kind, "ticker": ticker, "message": message, "rule": rule,
            "key": f"{rule}:{ticker}"}


def evaluate(analyses, portfolio, previous=None):
    """analyses: {ticker: analysis}; portfolio: output of portfolio.valuate;
    previous: {ticker: yesterday's analysis} (optional)."""
    s = config.settings
    previous = previous or {}
    held = {p["ticker"]: p for p in portfolio.get("positions", []) if (p["quantity"] or 0) > 0}
    out, seen_coins = [], set()

    for t, a in analyses.items():
        prev = previous.get(t) or {}
        label, prev_label = a.get("label"), prev.get("label")
        crypto = a.get("crypto") or {}

        # 1. confirmed crypto bottom (once per coin)
        if crypto.get("confirmed_bottom") and crypto.get("coin") not in seen_coins:
            seen_coins.add(crypto["coin"])
            out.append(_alert("buy", crypto["coin"],
                              f"🟢 {crypto['coin']} bottom monitor: CONFIRMED bottom (score {crypto.get('bottom_score')}). "
                              f"Reserve can be deployed into {t}.", "bottom"))

        # 2. moved into the strong buy zone
        if label == "strong_buy_zone" and prev_label != "strong_buy_zone":
            out.append(_alert("buy", t, f"🟢 {t} entered STRONG BUY ZONE (score {a.get('score')}). "
                              f"+ {', '.join(a.get('positives', [])[:3])}", "buy"))

        # 3. newly a falling knife
        if label == "falling_knife" and prev_label != "falling_knife":
            out.append(_alert("warn", t, f"⚠️ {t} looks like a FALLING KNIFE: deep drop with a weak trend"
                              f"{' and weakening business' if a.get('kind') == 'stock' else ''}. "
                              f"Wait for the trend to turn before adding.", "knife"))

        p = held.get(t)
        if not p:
            continue

        # 4. overextended holding
        if label == "trim_zone":
            out.append(_alert("sell", t, f"🟠 {t} is far above its 200-day average and overbought. "
                              f"Consider trimming 10-25% to lock in gains.", "trim"))

        # 5. position too big
        cap = s.MAX_SINGLE_CRYPTO_PCT if p["is_crypto"] else s.MAX_SINGLE_STOCK_PCT
        if p["weight_pct"] > cap:
            out.append(_alert("sell", t, f"🟠 {t} is {p['weight_pct']}% of the portfolio (cap {cap:.0f}%). "
                              f"New money will skip it; consider trimming back to the cap.", "concentration"))

        # 6. big drop from peak while below the 200-day average -> review the thesis
        tech = a.get("technicals") or {}
        if p.get("from_peak_pct") is not None and p["from_peak_pct"] <= -s.TRAILING_REVIEW_PCT \
                and (tech.get("dist_200d_pct") or 0) < 0:
            out.append(_alert("review", t, f"🔎 {t} is {abs(p['from_peak_pct']):.0f}% below its peak since you have tracked it "
                              f"and under its 200-day average. Re-check why you own it: still valid → hold/add; broken → exit.",
                              "review"))

        # 7. large gain
        if p.get("gain_pct") is not None and p["gain_pct"] >= s.PROFIT_TAKE_PCT:
            out.append(_alert("sell", t, f"💰 {t} is up {p['gain_pct']:.0f}% vs your cost. "
                              f"Consider selling enough to recover your original cost and let the rest run.", "profit"))

        # 8. fundamentals deteriorating
        f, pf = a.get("fundamentals") or {}, prev.get("fundamentals") or {}
        if f.get("revenueGrowth") is not None and pf.get("revenueGrowth") is not None \
                and pf["revenueGrowth"] >= 0 > f["revenueGrowth"]:
            out.append(_alert("review", t, f"🔎 {t} revenue growth turned negative ({f['revenueGrowth'] * 100:.0f}%).",
                              "fundamental"))
        rc = (a.get("extras") or {}).get("rating_changes_90d") or {}
        if rc.get("downgrades", 0) >= 3 and rc.get("downgrades", 0) > 2 * rc.get("upgrades", 0):
            out.append(_alert("review", t, f"🔎 {t}: {rc['downgrades']} analyst downgrades in 90 days.", "fundamental"))

        # 9. earnings coming up
        ne = (a.get("extras") or {}).get("next_earnings")
        if ne:
            try:
                days = (datetime.fromisoformat(str(ne)[:10]).date() - date.today()).days
                if 0 <= days <= 3:
                    out.append(_alert("info", t, f"📅 {t} reports earnings on {str(ne)[:10]}. Expect big moves.", "earnings"))
            except ValueError:
                pass

    # 10. overall crypto concentration
    if portfolio.get("has_quantities") and portfolio.get("crypto_pct", 0) > s.TARGET_CRYPTO_PCT + 15:
        out.append(_alert("info", "PORTFOLIO",
                          f"ℹ️ Crypto is {portfolio['crypto_pct']}% of the portfolio (target {s.TARGET_CRYPTO_PCT:.0f}%). "
                          f"Monthly plans steer new money to stocks until it drifts closer, except when a crypto "
                          f"bottom is confirmed.", "concentration"))
    return out


def filter_new(alerts):
    """Drop alerts already sent within their cooldown, and mark the rest as sent."""
    fresh = []
    for a in alerts:
        if db.alert_recently_sent(a["key"], COOLDOWN_DAYS.get(a["rule"], 7)):
            continue
        db.mark_alert_sent(a["key"], a["message"])
        fresh.append(a)
    return fresh
