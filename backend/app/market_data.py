"""Market data from Yahoo Finance (via yfinance, free, no key) plus a few free
public sources. Every function returns None/empty on failure instead of raising,
so one bad ticker never breaks the daily run."""
import logging
import time
from datetime import datetime, timezone

import pandas as pd
import requests

log = logging.getLogger(__name__)
_CACHE = {}
_TTL = 60 * 30  # 30 minutes


def _cached(key, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    value = fn()
    if value is not None:
        _CACHE[key] = (time.time(), value)
    return value


def clear_cache():
    _CACHE.clear()


def _yf():
    import yfinance as yf  # imported lazily so tests can run without network
    return yf


def history(ticker, period="2y"):
    """Daily OHLCV, oldest first, columns: open high low close volume."""
    def load():
        try:
            df = _yf().Ticker(ticker).history(period=period, interval="1d", auto_adjust=True)
            if df is None or df.empty:
                return None
            df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
            df.index = pd.to_datetime(df.index).tz_localize(None)
            return df.dropna(subset=["close"])
        except Exception as exc:  # noqa: BLE001 - provider errors vary widely
            log.warning("history %s failed: %s", ticker, exc)
            return None
    return _cached(("hist", ticker, period), load)


def info(ticker):
    def load():
        try:
            data = _yf().Ticker(ticker).info or {}
            return data if data else None
        except Exception as exc:  # noqa: BLE001
            log.warning("info %s failed: %s", ticker, exc)
            return None
    return _cached(("info", ticker), load) or {}


def extras(ticker):
    """Earnings date, recent earnings surprises, insider activity, analyst
    rating changes and headlines. Each part is optional."""
    def load():
        out = {"next_earnings": None, "earnings_surprises_pct": [], "insider_net_shares_6m": None,
               "insider_buys_6m": None, "insider_sells_6m": None,
               "rating_changes_90d": {"upgrades": 0, "downgrades": 0, "latest": []}, "headlines": []}
        try:
            t = _yf().Ticker(ticker)
        except Exception:  # noqa: BLE001
            return out
        try:
            cal = t.calendar or {}
            dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
            if dates:
                out["next_earnings"] = str(dates[0])
        except Exception:  # noqa: BLE001
            pass
        try:
            eh = t.earnings_history
            if eh is not None and not eh.empty and "surprisePercent" in eh.columns:
                out["earnings_surprises_pct"] = [round(float(x) * 100, 1) for x in eh["surprisePercent"].dropna().tail(4)]
        except Exception:  # noqa: BLE001
            pass
        try:
            ip = t.insider_purchases
            if ip is not None and not ip.empty:
                col0 = ip.columns[0]
                rows = {str(r[col0]).lower(): r for _, r in ip.iterrows()}
                def shares(label):
                    for k, r in rows.items():
                        if k.startswith(label):
                            v = r.get("Shares")
                            return float(v) if v is not None and pd.notna(v) else None
                    return None
                out["insider_buys_6m"] = shares("purchases")
                out["insider_sells_6m"] = shares("sales")
                out["insider_net_shares_6m"] = shares("net shares")
        except Exception:  # noqa: BLE001
            pass
        try:
            ud = t.upgrades_downgrades
            if ud is not None and not ud.empty:
                ud = ud.copy()
                ud.index = pd.to_datetime(ud.index).tz_localize(None)
                recent = ud[ud.index >= pd.Timestamp.now() - pd.Timedelta(days=90)]
                actions = recent.get("Action", pd.Series(dtype=str)).astype(str).str.lower()
                out["rating_changes_90d"]["upgrades"] = int((actions == "up").sum())
                out["rating_changes_90d"]["downgrades"] = int((actions == "down").sum())
                for idx, r in recent.head(3).iterrows():
                    out["rating_changes_90d"]["latest"].append(
                        f"{idx.date()} {r.get('Firm', '')}: {r.get('FromGrade', '')} -> {r.get('ToGrade', '')}")
        except Exception:  # noqa: BLE001
            pass
        try:
            for item in (t.news or [])[:5]:
                content = item.get("content", item)
                title = content.get("title")
                if title:
                    out["headlines"].append(title)
        except Exception:  # noqa: BLE001
            pass
        return out
    return _cached(("extras", ticker), load)


def fx_rate(from_ccy, to_ccy):
    """How many `to_ccy` one unit of `from_ccy` buys."""
    from_ccy, to_ccy = (from_ccy or "USD").upper(), (to_ccy or "USD").upper()
    if from_ccy == to_ccy:
        return 1.0
    df = history(f"{from_ccy}{to_ccy}=X", period="5d")
    if df is not None and not df.empty:
        return float(df.close.iloc[-1])
    inv = history(f"{to_ccy}{from_ccy}=X", period="5d")
    if inv is not None and not inv.empty and float(inv.close.iloc[-1]):
        return 1.0 / float(inv.close.iloc[-1])
    log.warning("FX %s->%s unavailable, assuming 1.0", from_ccy, to_ccy)
    return None


def fear_greed():
    """Crypto Fear & Greed index (alternative.me, free)."""
    def load():
        try:
            r = requests.get("https://api.alternative.me/fng/", params={"limit": 30}, timeout=15)
            r.raise_for_status()
            data = r.json().get("data", [])
            if not data:
                return None
            vals = [int(x["value"]) for x in data]
            return {"value": vals[0], "label": data[0].get("value_classification"),
                    "avg_7d": round(sum(vals[:7]) / min(7, len(vals)), 1),
                    "avg_30d": round(sum(vals) / len(vals), 1)}
        except Exception as exc:  # noqa: BLE001
            log.warning("fear&greed failed: %s", exc)
            return None
    return _cached(("fng",), load)


def today():
    return datetime.now(timezone.utc).date().isoformat()
