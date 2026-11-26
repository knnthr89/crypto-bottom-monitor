"""Telegram: sending messages and handling commands from your own chat only."""
import logging

import requests

from . import config

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"

HELP = """📊 Portfolio advisor commands

/status – portfolio, reserve, market mood, top scores
/score TICKER – full read on one ticker (e.g. /score SNDK)
/plan [amount] – this month's buy plan (default MONTHLY_BUDGET)
/confirm – mark the last plan as done (updates the reserve)
/bought TICKER QTY PRICE – record a buy
/sold TICKER QTY PRICE – record a sale
/set TICKER QTY AVGCOST – set a holding directly
/holdings – list holdings
/watch TICKER · /unwatch TICKER – edit the watchlist
/check – run the daily check now
/market – market backdrop

Research aid only, not financial advice."""


def enabled():
    return bool(config.settings.TELEGRAM_BOT_TOKEN)


def call(method, **params):
    token = config.settings.TELEGRAM_BOT_TOKEN
    if not token:
        return None
    try:
        r = requests.post(API.format(token=token, method=method), json=params, timeout=20)
        return r.json()
    except Exception as exc:  # noqa: BLE001
        log.warning("telegram %s failed: %s", method, exc)
        return None


def send(text, chat_id=None):
    """Send plain text, split into Telegram-sized chunks."""
    chat_id = chat_id or config.settings.TELEGRAM_CHAT_ID
    if not enabled() or not chat_id or not text:
        log.info("telegram (not sent): %s", text[:200] if text else text)
        return False
    chunks, current = [], ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > 3900:
            chunks.append(current)
            current = ""
        current += line + "\n"
    if current.strip():
        chunks.append(current)
    ok = True
    for chunk in chunks:
        res = call("sendMessage", chat_id=chat_id, text=chunk, disable_web_page_preview=True)
        ok = ok and bool(res and res.get("ok"))
    return ok


def set_webhook():
    s = config.settings
    if not (s.PUBLIC_URL and s.APP_SECRET):
        return {"ok": False, "error": "Set PUBLIC_URL and APP_SECRET first"}
    url = f"{s.PUBLIC_URL}/api/v2/telegram/webhook/{s.APP_SECRET}"
    res = call("setWebhook", url=url, allowed_updates=["message"])
    call("setMyCommands", commands=[
        {"command": c, "description": d} for c, d in [
            ("status", "Portfolio, reserve, market mood"), ("score", "Read on one ticker"),
            ("plan", "This month's buy plan"), ("confirm", "Mark last plan done"),
            ("bought", "Record a buy"), ("sold", "Record a sale"), ("set", "Set a holding"),
            ("holdings", "List holdings"), ("watch", "Add to watchlist"), ("unwatch", "Remove from watchlist"),
            ("check", "Run daily check now"), ("market", "Market backdrop"), ("help", "Commands")]])
    return res or {"ok": False, "error": "Telegram not reachable or token missing"}
