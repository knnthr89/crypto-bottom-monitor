"""The daily check, the monthly plan, and the Telegram command handler."""
import logging
from datetime import date

from . import allocator, config, portfolio, signals, summaries
from . import market_data as md
from . import portfolio_db as db
from . import telegram as tg
from .analysis import analyze
from .assets import MONITORED_COINS, normalize
from .regime import market_regime

log = logging.getLogger(__name__)
LABEL_ICON = {"strong_buy_zone": "🟢", "accumulate": "🟩", "hold": "⚪", "weak": "🔻",
              "falling_knife": "🔪", "trim_zone": "🟠", "insufficient_data": "❔"}


# --------------------------------------------------------------- analysis
def run_analysis(save=True, tickers=None):
    tickers = tickers or db.universe()
    out = {}
    for t in tickers:
        try:
            a = analyze(t)
            out[a["ticker"]] = a
            if save and a.get("score") is not None:
                db.save_snapshot(a["ticker"], a["as_of"], a)
        except Exception as exc:  # noqa: BLE001
            log.exception("analysis failed for %s: %s", t, exc)
    if save:
        _save_crypto_history()
    return out


def _save_crypto_history():
    """Persist one bottom-monitor row per coin per day so ETH/SOL build history too."""
    from .main import build_snapshot
    from .store import save_row
    for coin in MONITORED_COINS:
        try:
            snap = build_snapshot(coin)
            if snap.score is None or snap.price_usd is None:
                continue
            available = sum(i.maximum for i in snap.indicators if i.score is not None)
            save_row(coin, md.today(), snap.price_usd,
                     {"score": snap.score, "confirmed_bottom": snap.confirmed_bottom},
                     {"source": "live_daily_job", "coverage_pct": available,
                      "indicators": {i.key: i.score for i in snap.indicators}, "label": snap.label})
        except Exception as exc:  # noqa: BLE001
            log.warning("crypto history save failed for %s: %s", coin, exc)


def latest_analyses(refresh=False):
    if refresh:
        return run_analysis(save=True)
    out, missing = {}, []
    for t in db.universe():
        snap = db.latest_snapshot(t)
        if snap:
            out[t] = snap
        else:
            missing.append(t)
    if missing:
        out.update(run_analysis(save=True, tickers=missing))
    return out


def previous_analyses(tickers):
    today = md.today()
    return {t: db.latest_snapshot(t, before_date=today) for t in tickers}


# ------------------------------------------------------------ formatting
def fmt_scores(analyses, limit=20):
    rows = sorted(analyses.values(), key=lambda a: a.get("score") or -1, reverse=True)[:limit]
    lines = []
    for a in rows:
        t = a.get("technicals") or {}
        dd = t.get("drawdown_from_52w_high_pct")
        lines.append(f"{LABEL_ICON.get(a.get('label'), '•')} {a['ticker']:<8} {a.get('score') or '–':>5}  "
                     f"{(a.get('label') or '').replace('_', ' ')}"
                     + (f" · {dd:+.0f}% from high" if dd is not None else ""))
    return "\n".join(lines)


def fmt_portfolio(pf):
    if not pf.get("has_quantities"):
        return "Holdings have no quantities yet. Use /set TICKER QTY AVGCOST for each position."
    lines = [f"Total: {pf['total_value']:,.0f} {pf['base_currency']} · crypto {pf['crypto_pct']}%"]
    for p in sorted(pf["positions"], key=lambda p: p["value_base"], reverse=True):
        if not p["quantity"]:
            continue
        g = f"{p['gain_pct']:+.0f}%" if p["gain_pct"] is not None else "n/a"
        lines.append(f"  {p['ticker']:<8} {p['weight_pct']:>5}%  {p['value_base']:>10,.0f}  P/L {g}")
    return "\n".join(lines)


def fmt_regime(r):
    icon = {"risk_on": "🟢", "mixed": "🟡", "risk_off": "🔴"}.get(r["state"], "❔")
    lines = [f"{icon} Market backdrop: {r['state'].replace('_', ' ')}"]
    for b in r["benchmarks"]:
        lines.append(f"  {b['name']:<15} {b['trend']:<4} ({b['dist_200d_pct']:+.0f}% vs 200d, "
                     f"{b['drawdown_pct']:+.0f}% from high)" if b["dist_200d_pct"] is not None else f"  {b['name']}")
    lines += [f"  {n}" for n in r["notes"]]
    return "\n".join(lines)


def fmt_analysis(a):
    t, f = a.get("technicals") or {}, a.get("fundamentals") or {}
    lines = [f"{LABEL_ICON.get(a.get('label'), '•')} {a['ticker']} – {a.get('name')}",
             f"Score {a.get('score')} ({(a.get('label') or '').replace('_', ' ')}) · data coverage {a.get('coverage_pct')}%",
             "Parts: " + ", ".join(f"{k} {v}" for k, v in (a.get("parts") or {}).items() if v is not None)]
    if t:
        lines.append(f"Price {t.get('price')} {a.get('currency')} · {t.get('drawdown_from_52w_high_pct'):+.0f}% from 52w high · "
                     f"RSI {t.get('rsi14')} · 1y {t.get('ret_1y_pct')}%")
    if f and f.get("revenueGrowth") is not None:
        lines.append(f"Revenue growth {f['revenueGrowth'] * 100:+.0f}% · op margin "
                     f"{(f.get('operatingMargins') or 0) * 100:.0f}% · fwd P/E {f.get('forwardPE') and round(f['forwardPE'], 1)} · "
                     f"analysts: {f.get('recommendationKey')} ({a.get('analyst_upside_pct')}% to target)")
    if a.get("positives"):
        lines.append("➕ " + "; ".join(a["positives"]))
    if a.get("negatives"):
        lines.append("➖ " + "; ".join(a["negatives"]))
    x = a.get("extras") or {}
    if x.get("next_earnings"):
        lines.append(f"📅 Next earnings {str(x['next_earnings'])[:10]}")
    for h in (x.get("headlines") or [])[:3]:
        lines.append(f"📰 {h}")
    if a.get("caveats"):
        lines.append("ℹ️ " + " ".join(a["caveats"][:2]))
    return "\n".join(lines)


def fmt_plan(plan, with_summaries=True, analyses=None):
    base = plan["base_currency"]
    lines = [f"🗓 Plan for {plan['amount']:,.0f} {base}", ""]
    for l in plan["lines"]:
        units = f" ≈ {l['est_units']} units" if l.get("est_units") else ""
        native = f" ({l['amount_native']:,.0f} {l['currency']})" if l["currency"] != base else ""
        lines.append(f"• {l['ticker']}: {l['amount_base']:,.0f} {base}{native}{units} – {l['why']}")
    if not plan["lines"]:
        lines.append("No buys this month (everything held in the reserve).")
    lines += ["", f"Reserve: {plan['reserve_before']:,.0f} → {plan['reserve_after']:,.0f} {base}"]
    lines += [f"ℹ️ {n}" for n in plan["notes"]]
    skipped = [f"{s['ticker']} ({(s['label'] or '').replace('_', ' ')})" for s in plan["skipped"]]
    if skipped:
        lines.append("Skipped: " + ", ".join(skipped))
    if with_summaries and analyses:
        lines += ["", "— Why these —"]
        for l in plan["lines"]:
            a = analyses.get(l["ticker"])
            if a:
                lines += [summaries.summarize(a), ""]
    lines.append("Reply /confirm once you've bought, so the reserve is updated. " + plan["disclaimer"])
    return "\n".join(lines)


# ------------------------------------------------------------------- jobs
def daily_job(send=True):
    analyses = run_analysis(save=True)
    prev = previous_analyses(analyses.keys())
    pf = portfolio.valuate(analyses)
    alerts = signals.filter_new(signals.evaluate(analyses, pf, prev))
    reg = market_regime()
    weekly = date.today().weekday() == 6
    msg = None
    if alerts or weekly or config.settings.DAILY_DIGEST == "always":
        parts = []
        if alerts:
            parts.append("🔔 Signals\n" + "\n".join(a["message"] for a in alerts))
        if weekly or config.settings.DAILY_DIGEST == "always":
            parts += [fmt_regime(reg), "Scores\n" + fmt_scores(analyses), fmt_portfolio(pf)]
        msg = "\n\n".join(parts)
        if send:
            tg.send(msg)
    return {"analyzed": len(analyses), "alerts": alerts, "regime": reg["state"], "message": msg}


def monthly_job(amount=None, send=True):
    amount = amount or config.settings.MONTHLY_BUDGET
    analyses = run_analysis(save=True)
    pf = portfolio.valuate(analyses)
    plan = allocator.build_plan(amount, analyses, pf)
    db.set_state("last_plan", plan)
    text = fmt_plan(plan, with_summaries=True, analyses=analyses)
    if send:
        tg.send(text)
    return {"plan": plan, "message": text}


# --------------------------------------------------------------- commands
def handle_command(text, chat_id):
    s = config.settings
    if not s.TELEGRAM_CHAT_ID:
        tg.send(f"Your chat id is {chat_id}. Set TELEGRAM_CHAT_ID={chat_id} in Railway, then redeploy.", chat_id)
        return
    if str(chat_id) != str(s.TELEGRAM_CHAT_ID):
        return  # ignore everyone else
    parts = (text or "").strip().split()
    if not parts:
        return
    cmd, args = parts[0].split("@")[0].lower(), parts[1:]
    try:
        reply = _dispatch(cmd, args)
    except (ValueError, IndexError):
        reply = "Couldn't read that. " + HELP_SHORT.get(cmd, "Send /help for the command list.")
    except Exception as exc:  # noqa: BLE001
        log.exception("command failed")
        reply = f"Something went wrong: {type(exc).__name__}"
    if reply:
        tg.send(reply)


HELP_SHORT = {"/bought": "Use /bought TICKER QTY PRICE", "/sold": "Use /sold TICKER QTY PRICE",
              "/set": "Use /set TICKER QTY AVGCOST", "/score": "Use /score TICKER", "/plan": "Use /plan 1750"}


def _dispatch(cmd, args):
    if cmd in ("/start", "/help"):
        return tg.HELP
    if cmd == "/status":
        analyses = latest_analyses()
        pf = portfolio.valuate(analyses)
        res = allocator.reserve_state()
        return "\n\n".join([fmt_portfolio(pf),
                            f"Signal reserve: {res['balance']:,.0f} {config.settings.BASE_CURRENCY} ({res['months']} month(s))",
                            fmt_regime(market_regime()), "Scores\n" + fmt_scores(analyses)])
    if cmd == "/score":
        t = normalize(args[0])
        tg.send(f"Analysing {t}…")
        a = analyze(t)
        if a.get("score") is not None:
            db.save_snapshot(a["ticker"], a["as_of"], a)
        return fmt_analysis(a)
    if cmd == "/plan":
        amount = float(args[0]) if args else None
        tg.send("Building the plan, this takes about a minute…")
        return monthly_job(amount=amount, send=False)["message"]
    if cmd == "/confirm":
        plan = db.get_state("last_plan")
        if not plan:
            return "No plan to confirm. Send /plan first."
        res = allocator.confirm_plan(plan)
        db.set_state("last_plan", None)
        return f"✅ Plan confirmed. Reserve is now {res['balance']:,.0f} {config.settings.BASE_CURRENCY}. " \
               f"Record the actual fills with /bought TICKER QTY PRICE."
    if cmd == "/bought":
        t, q, p = normalize(args[0]), float(args[1]), float(args[2])
        db.record_buy(t, q, p)
        return f"✅ Recorded buy: {q} {t} @ {p}"
    if cmd == "/sold":
        t, q, p = normalize(args[0]), float(args[1]), float(args[2])
        db.record_buy(t, -q, p, note="sell")
        return f"✅ Recorded sale: {q} {t} @ {p}"
    if cmd == "/set":
        t, q = normalize(args[0]), float(args[1])
        cost = float(args[2]) if len(args) > 2 else None
        db.set_holding(t, q, cost)
        return f"✅ {t}: {q} units" + (f" @ {cost}" if cost else "")
    if cmd == "/holdings":
        hs = db.list_holdings()
        return "Holdings\n" + "\n".join(f"  {h['ticker']:<8} {h['quantity']:g} @ {h['avg_cost'] or '–'}" for h in hs) + \
               "\nWatchlist: " + ", ".join(db.list_watchlist())
    if cmd == "/watch":
        t = normalize(args[0])
        db.add_watch(t)
        return f"👀 Watching {t}"
    if cmd == "/unwatch":
        t = normalize(args[0])
        db.remove_watch(t)
        return f"Removed {t} from the watchlist"
    if cmd == "/check":
        tg.send("Running the daily check…")
        r = daily_job(send=False)
        return r["message"] or f"No new signals. {r['analyzed']} tickers checked, market {r['regime'].replace('_', ' ')}."
    if cmd == "/market":
        return fmt_regime(market_regime())
    return "Unknown command. Send /help."
