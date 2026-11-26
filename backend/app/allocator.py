"""Monthly plan: how to split this month's money.

1. RESERVE_PCT of the money goes to a cash reserve.
2. The reserve is spent when a strong signal fires (confirmed crypto bottom, or a
   ticker scoring 80+ in the strong buy zone). If nothing fires for
   RESERVE_MAX_MONTHS, the reserve is invested normally so it never sits forever.
3. The rest is split between crypto and stocks, steering toward TARGET_CRYPTO_PCT
   with new money only (nothing is sold).
4. Inside each bucket the best-scoring names get the money; falling knives,
   overextended names, weak scores and positions above their cap are skipped.
"""
from . import config
from . import market_data as md
from . import portfolio_db as db

SKIP_LABELS = {"falling_knife", "trim_zone", "insufficient_data", "weak"}


def reserve_state():
    return db.get_state("reserve", {"balance": 0.0, "months": 0}) or {"balance": 0.0, "months": 0}


def _round5(x):
    return float(int(x / 5) * 5)


def _split(amount, ranked, picks, min_ticket):
    """Score-weighted split across the top `picks` candidates."""
    chosen = ranked[:picks]
    while chosen and amount / len(chosen) < min_ticket and len(chosen) > 1:
        chosen = chosen[:-1]
    if not chosen or amount <= 0:
        return []
    weights = [max(a["score"] - 40, 5) ** 1.5 for a in chosen]
    total_w = sum(weights)
    lines = []
    for a, w in zip(chosen, weights):
        lines.append([a, amount * w / total_w])
    # merge tiny tickets into the top pick
    small = [l for l in lines[1:] if l[1] < min_ticket]
    for l in small:
        lines[0][1] += l[1]
        lines.remove(l)
    out = [[a, _round5(v)] for a, v in lines]
    out[0][1] += _round5(amount) - sum(v for _, v in out)  # rounding remainder to top pick
    return out


def build_plan(amount, analyses, portfolio):
    s = config.settings
    base = s.BASE_CURRENCY
    amount = float(amount)
    res = reserve_state()
    positions = {p["ticker"]: p for p in portfolio.get("positions", [])}
    held_tickers = {t for t, p in positions.items() if (p["quantity"] or 0) > 0}
    notes = []

    def over_cap(a):
        p = positions.get(a["ticker"])
        if not p or not (p["quantity"] or 0):
            return False
        cap = s.MAX_SINGLE_CRYPTO_PCT if p["is_crypto"] else s.MAX_SINGLE_STOCK_PCT
        return p["weight_pct"] >= cap

    def eligible(a):
        return a.get("score") is not None and a.get("label") not in SKIP_LABELS and not over_cap(a)

    # ---- reserve and triggers
    reserve_cut = round(amount * s.RESERVE_PCT / 100, 2)
    triggers = []
    confirmed_coins = {a["crypto"]["coin"] for a in analyses.values()
                       if a.get("crypto") and a["crypto"].get("confirmed_bottom")}
    for coin in confirmed_coins:
        options = [a for a in analyses.values() if a.get("underlying") == coin and a.get("score") is not None]
        options.sort(key=lambda a: (a["ticker"] in held_tickers, a["score"]), reverse=True)
        if options:
            triggers.append((options[0], f"{coin} confirmed bottom"))
    for a in analyses.values():
        if a.get("label") == "strong_buy_zone" and (a.get("score") or 0) >= 80 and eligible(a) \
                and a["ticker"] not in [t[0]["ticker"] for t in triggers]:
            triggers.append((a, f"score {a['score']} strong buy zone"))

    signal_money, normal_money = 0.0, amount - reserve_cut
    new_reserve = res["balance"] + reserve_cut
    months = res["months"] + 1
    if triggers:
        signal_money = new_reserve
        new_reserve, months = 0.0, 0
        notes.append(f"Signal fired ({'; '.join(r for _, r in triggers)}): reserve of {signal_money:,.0f} {base} deployed.")
    elif months > s.RESERVE_MAX_MONTHS and res["balance"] > 0:
        normal_money += res["balance"]
        notes.append(f"No strong signal for {res['months']} months: old reserve of {res['balance']:,.0f} {base} invested normally.")
        new_reserve, months = reserve_cut, 1
    else:
        notes.append(f"{reserve_cut:,.0f} {base} added to the signal reserve (now {new_reserve:,.0f} {base}).")

    # ---- crypto vs stocks for the normal money
    total = portfolio.get("total_value", 0.0) if portfolio.get("has_quantities") else 0.0
    crypto_val = total * portfolio.get("crypto_pct", 0) / 100
    signal_crypto = sum(1 for a, _ in triggers if a.get("kind") in ("crypto_etf", "crypto"))
    signal_to_crypto = signal_money * signal_crypto / len(triggers) if triggers else 0.0
    future_total = total + normal_money + signal_money
    if total > 0:
        want = s.TARGET_CRYPTO_PCT / 100 * future_total - crypto_val - signal_to_crypto
        crypto_amt = min(max(want, 0.0), normal_money)
    else:
        crypto_amt = normal_money * s.TARGET_CRYPTO_PCT / 100
    stock_amt = normal_money - crypto_amt

    crypto_rank = sorted([a for a in analyses.values() if a.get("kind") in ("crypto_etf", "crypto") and eligible(a)],
                         key=lambda a: a["score"], reverse=True)
    # prefer one ETF per coin
    seen, deduped = set(), []
    for a in crypto_rank:
        if a.get("underlying") in seen:
            continue
        seen.add(a.get("underlying"))
        deduped.append(a)
    crypto_rank = deduped
    stock_rank = sorted([a for a in analyses.values() if a.get("kind") in ("stock", "etf") and eligible(a)],
                        key=lambda a: a["score"], reverse=True)
    if not crypto_rank and crypto_amt > 0:
        notes.append("No crypto name passes the filters this month (falling knife / weak); crypto money moved to stocks.")
        stock_amt += crypto_amt
        crypto_amt = 0
    if not stock_rank and stock_amt > 0:
        notes.append("No stock passes the filters; that money goes to the reserve instead.")
        new_reserve += stock_amt
        stock_amt = 0
    if total > 0 and portfolio.get("crypto_pct", 0) > s.TARGET_CRYPTO_PCT:
        notes.append(f"Crypto is {portfolio['crypto_pct']}% vs target {s.TARGET_CRYPTO_PCT:.0f}%, so regular money leans to stocks.")

    # ---- lines
    lines = []
    fx_cache = {}

    def add(a, amt, bucket, why):
        if amt <= 0:
            return
        ccy = a.get("currency", "USD")
        if ccy not in fx_cache:
            fx_cache[ccy] = md.fx_rate(base, ccy) or 1.0
        native = amt * fx_cache[ccy]
        lines.append({
            "ticker": a["ticker"], "name": a.get("name"), "bucket": bucket, "amount_base": round(amt, 2),
            "amount_native": round(native, 2), "currency": ccy, "price": a.get("price"),
            "est_units": round(native / a["price"], 4) if a.get("price") else None,
            "score": a.get("score"), "label": a.get("label"), "why": why,
            "positives": a.get("positives", [])[:3], "negatives": a.get("negatives", [])[:2],
        })

    if triggers:
        each = signal_money / len(triggers)
        for a, why in triggers:
            add(a, _round5(each), "signal", why)
    for a, amt in _split(crypto_amt, crypto_rank, s.CRYPTO_PICKS_PER_MONTH, s.MIN_TICKET):
        add(a, amt, "crypto", f"top crypto score {a['score']}")
    for a, amt in _split(stock_amt, stock_rank, s.STOCK_PICKS_PER_MONTH, s.MIN_TICKET):
        add(a, amt, "stocks", f"top stock score {a['score']}")

    skipped = [{"ticker": a["ticker"], "label": "over position cap" if over_cap(a) else a.get("label"),
                "score": a.get("score")} for a in analyses.values() if not eligible(a)]
    return {
        "amount": amount, "base_currency": base, "lines": lines,
        "reserve_before": round(res["balance"], 2), "reserve_after": round(new_reserve, 2),
        "reserve_months_after": months, "crypto_amount": round(crypto_amt, 2), "stock_amount": round(stock_amt, 2),
        "signal_amount": round(signal_money, 2), "notes": notes, "skipped": skipped,
        "disclaimer": "Rules-based research output, not financial advice. You decide what to buy.",
    }


def confirm_plan(plan):
    """Commit the reserve change of a plan once you actually invested."""
    db.set_state("reserve", {"balance": plan["reserve_after"], "months": plan["reserve_months_after"]})
    log = db.get_state("contributions", []) or []
    log.append({"date": md.today(), "amount": plan["amount"],
                "lines": [{"ticker": l["ticker"], "amount": l["amount_base"]} for l in plan["lines"]]})
    db.set_state("contributions", log[-60:])
    return db.get_state("reserve")
