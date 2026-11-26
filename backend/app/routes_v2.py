"""/api/v2: portfolio advisor endpoints, TradingView + Telegram webhooks and a
small dashboard. Everything is protected by APP_SECRET (header X-App-Secret or
?secret=...). TradingView/Telegram put the secret in the URL path or body."""
import html
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import allocator, config, jobs, portfolio
from . import portfolio_db as db
from . import telegram as tg
from .analysis import analyze
from .assets import normalize
from .regime import market_regime

log = logging.getLogger(__name__)
router = APIRouter()


def require_secret(x_app_secret: str | None = Header(default=None), secret: str | None = Query(default=None)):
    expected = config.settings.APP_SECRET
    if not expected:
        return  # open until APP_SECRET is set (README tells you to set it)
    if (x_app_secret or secret) != expected:
        raise HTTPException(401, "Missing or wrong APP_SECRET")


auth = [Depends(require_secret)]


# --------------------------------------------------------------- models
class HoldingIn(BaseModel):
    ticker: str
    quantity: float
    avg_cost: float | None = None


class PortfolioIn(BaseModel):
    holdings: list[HoldingIn] | None = None
    watchlist: list[str] | None = None
    replace: bool = False


class TradeIn(BaseModel):
    ticker: str
    quantity: float
    price: float


# ------------------------------------------------------------- analysis
@router.get("/api/v2/analysis", dependencies=auth)
def all_analyses(refresh: bool = False):
    data = jobs.latest_analyses(refresh=refresh)
    return sorted(data.values(), key=lambda a: a.get("score") or -1, reverse=True)


@router.get("/api/v2/analysis/{ticker}", dependencies=auth)
def one_analysis(ticker: str):
    a = analyze(normalize(ticker))
    if a.get("score") is not None:
        db.save_snapshot(a["ticker"], a["as_of"], a)
    return a


@router.get("/api/v2/analysis/{ticker}/history", dependencies=auth)
def analysis_history(ticker: str, limit: int = Query(default=180, le=1000)):
    return [{"date": r["date"], "score": r.get("score"), "label": r.get("label"), "price": r.get("price")}
            for r in db.snapshot_history(normalize(ticker), limit)]


@router.get("/api/v2/regime", dependencies=auth)
def regime():
    return market_regime()


# ------------------------------------------------------------ portfolio
@router.get("/api/v2/portfolio", dependencies=auth)
def get_portfolio():
    analyses = jobs.latest_analyses()
    pf = portfolio.valuate(analyses)
    pf["reserve"] = allocator.reserve_state()
    pf["watchlist"] = db.list_watchlist()
    return pf


@router.put("/api/v2/portfolio", dependencies=auth)
def put_portfolio(body: PortfolioIn):
    if body.replace:
        for h in db.list_holdings():
            db.remove_holding(h["ticker"])
        for t in db.list_watchlist():
            db.remove_watch(t)
    for h in body.holdings or []:
        db.set_holding(normalize(h.ticker), h.quantity, h.avg_cost)
    for t in body.watchlist or []:
        db.add_watch(normalize(t))
    return {"holdings": db.list_holdings(), "watchlist": db.list_watchlist()}


@router.post("/api/v2/portfolio/trade", dependencies=auth)
def trade(body: TradeIn):
    db.record_buy(normalize(body.ticker), body.quantity, body.price,
                  note="buy" if body.quantity > 0 else "sell")
    return {"holdings": db.list_holdings()}


# ----------------------------------------------------------------- plan
@router.get("/api/v2/plan", dependencies=auth)
def plan(amount: float | None = None, summaries: bool = False):
    amount = amount or config.settings.MONTHLY_BUDGET
    analyses = jobs.latest_analyses()
    pf = portfolio.valuate(analyses)
    p = allocator.build_plan(amount, analyses, pf)
    db.set_state("last_plan", p)
    if summaries:
        from .summaries import summarize
        p["summaries"] = {l["ticker"]: summarize(analyses[l["ticker"]]) for l in p["lines"] if l["ticker"] in analyses}
    return p


@router.post("/api/v2/plan/confirm", dependencies=auth)
def plan_confirm():
    p = db.get_state("last_plan")
    if not p:
        raise HTTPException(400, "No plan to confirm; call GET /api/v2/plan first")
    res = allocator.confirm_plan(p)
    db.set_state("last_plan", None)
    return {"reserve": res}


# ----------------------------------------------------------------- jobs
@router.post("/api/v2/jobs/daily", dependencies=auth)
def run_daily(background: BackgroundTasks, wait: bool = False):
    if wait:
        return jobs.daily_job()
    background.add_task(jobs.daily_job)
    return {"started": True}


@router.post("/api/v2/jobs/monthly", dependencies=auth)
def run_monthly(background: BackgroundTasks, amount: float | None = None, wait: bool = False):
    if wait:
        return jobs.monthly_job(amount)
    background.add_task(jobs.monthly_job, amount)
    return {"started": True}


# ---------------------------------------------------------- tradingview
BULL = ("buy", "long", "bull", "bullish", "up", "golden")
BEAR = ("sell", "short", "bear", "bearish", "down", "death")


@router.post("/webhooks/tradingview")
async def tradingview(request: Request, secret: str | None = None):
    """TradingView alert webhook. Message can be JSON, e.g.
    {"secret":"...","ticker":"{{ticker}}","signal":"bullish","name":"RSI oversold","price":{{close}}}
    or plain text like 'NVDA bullish RSI oversold' (then put ?secret=... in the URL)."""
    raw = (await request.body()).decode("utf-8", "replace")[:4000]
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            body = {}
    except ValueError:
        body = {}
    expected = config.settings.APP_SECRET
    if expected and (body.get("secret") or secret) != expected:
        raise HTTPException(401, "bad secret")
    if body:
        ticker = str(body.get("ticker", "")).split(":")[-1]
        sig_text = str(body.get("signal", body.get("action", ""))).lower()
        name = str(body.get("name", body.get("message", "")))[:200]
        price = body.get("price")
    else:
        words = raw.split()
        ticker = words[0].split(":")[-1] if words else ""
        sig_text = raw.lower()
        name = raw[:200]
        price = None
    if not ticker:
        raise HTTPException(400, "ticker missing")
    signal = "bullish" if any(w in sig_text for w in BULL) else "bearish" if any(w in sig_text for w in BEAR) else "neutral"
    try:
        price = float(price) if price is not None else None
    except (TypeError, ValueError):
        price = None
    ticker = normalize(ticker)
    db.save_tv_alert(ticker, signal, name, price, raw)
    icon = {"bullish": "📈", "bearish": "📉"}.get(signal, "📍")
    tg.send(f"{icon} TradingView: {ticker} {signal} – {name}" + (f" @ {price}" if price else ""))
    return {"ok": True, "ticker": ticker, "signal": signal}


# ------------------------------------------------------------- telegram
@router.post("/api/v2/telegram/webhook/{path_secret}")
async def telegram_webhook(path_secret: str, request: Request, background: BackgroundTasks):
    if not config.settings.APP_SECRET or path_secret != config.settings.APP_SECRET:
        raise HTTPException(401, "bad secret")
    update = await request.json()
    msg = update.get("message") or {}
    text, chat = msg.get("text"), (msg.get("chat") or {}).get("id")
    if text and chat:
        background.add_task(jobs.handle_command, text, chat)  # reply async; Telegram wants a fast 200
    return {"ok": True}


@router.post("/api/v2/telegram/setup", dependencies=auth)
def telegram_setup():
    return tg.set_webhook()


@router.post("/api/v2/telegram/test", dependencies=auth)
def telegram_test():
    return {"sent": tg.send("✅ Portfolio advisor connected. Send /help for commands.")}


# ------------------------------------------------------------ dashboard
@router.get("/dashboard", response_class=HTMLResponse, dependencies=auth)
def dashboard():
    analyses = jobs.latest_analyses()
    pf = portfolio.valuate(analyses)
    res = allocator.reserve_state()
    e = html.escape
    rows = []
    for a in sorted(analyses.values(), key=lambda a: a.get("score") or -1, reverse=True):
        t = a.get("technicals") or {}
        p = next((p for p in pf["positions"] if p["ticker"] == a["ticker"]), None)
        rows.append(
            f"<tr><td><b>{e(a['ticker'])}</b><br><small>{e(str(a.get('name') or ''))}</small></td>"
            f"<td class=s>{a.get('score') or '–'}</td><td><span class='l {e(a.get('label') or '')}'>"
            f"{e((a.get('label') or '').replace('_', ' '))}</span></td>"
            f"<td>{t.get('drawdown_from_52w_high_pct', '–')}%</td><td>{t.get('rsi14', '–')}</td>"
            f"<td>{(str(p['weight_pct']) + '%') if p and p['quantity'] else ''}</td>"
            f"<td><small>➕ {e('; '.join(a.get('positives', [])[:3]))}<br>➖ {e('; '.join(a.get('negatives', [])[:2]))}</small></td></tr>")
    body = f"""<!DOCTYPE html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Portfolio advisor</title><style>
body{{font-family:system-ui,sans-serif;margin:16px;background:#0f1115;color:#e6e6e6}}
table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{padding:8px;border-bottom:1px solid #2a2d35;text-align:left;vertical-align:top}}
.s{{font-size:18px;font-weight:700}}.l{{padding:2px 8px;border-radius:10px;background:#2a2d35;white-space:nowrap}}
.strong_buy_zone{{background:#11603a}}.accumulate{{background:#1d4d33}}.falling_knife{{background:#6b1d1d}}.trim_zone{{background:#7a4a10}}
.card{{display:inline-block;background:#1a1d24;padding:12px 16px;border-radius:10px;margin:0 8px 12px 0}}small{{color:#9aa0aa}}
</style></head><body><h2>Portfolio advisor</h2>
<div class=card>Total<br><b>{pf['total_value']:,.0f} {pf['base_currency']}</b></div>
<div class=card>Crypto<br><b>{pf['crypto_pct']}%</b> (target {config.settings.TARGET_CRYPTO_PCT:.0f}%)</div>
<div class=card>Signal reserve<br><b>{res['balance']:,.0f} {pf['base_currency']}</b></div>
<table><tr><th>Ticker</th><th>Score</th><th>Zone</th><th>From high</th><th>RSI</th><th>Weight</th><th>Why</th></tr>
{''.join(rows)}</table><p><small>Research aid, not financial advice. Data: Yahoo Finance, Binance, CoinGlass, alternative.me.</small></p>
</body></html>"""
    return HTMLResponse(body)
