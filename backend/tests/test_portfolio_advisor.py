"""Offline tests for the portfolio advisor: market data and crypto lookups are faked."""
import os
import tempfile

import numpy as np
import pandas as pd
import pytest

os.environ["ENABLE_SCHEDULER"] = "false"


@pytest.fixture()
def env(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    from app import store, config
    monkeypatch.setattr(store, "DB", tmp.name)
    monkeypatch.setenv("APP_SECRET", "s3cret")
    monkeypatch.setenv("BASE_CURRENCY", "USD")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    config.reload()
    from app import portfolio_db as db, market_data as md, analysis
    from app.dbconn import database_url
    if database_url():  # running against Postgres: start every test from empty tables
        with store.conn() as c:
            for t in ("daily_features", "holdings", "watchlist", "asset_snapshots", "tv_alerts",
                      "alert_log", "kv_state", "transactions"):
                c.execute(f"DROP TABLE IF EXISTS {t}")
    store.init()
    db.init_portfolio_tables()
    md.clear_cache()
    analysis._CRYPTO_CACHE.clear()

    def series(kind):
        n = 400
        x = np.arange(n)
        if kind == "uptrend":
            close = 100 * np.exp(0.0015 * x) * (1 + 0.01 * np.sin(x / 5))
        elif kind == "crash":
            close = np.concatenate([np.linspace(100, 160, 250), np.linspace(160, 40, 150)])
        elif kind == "hot":
            close = np.concatenate([np.linspace(100, 110, 300), np.linspace(110, 260, 100)])
        else:
            close = 100 + 5 * np.sin(x / 10)
        idx = pd.date_range(end=pd.Timestamp.today().normalize(), periods=n, freq="D")
        return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                             "volume": np.full(n, 1e6)}, index=idx)

    shapes = {"NVDA": "uptrend", "SNDK": "crash", "MU": "hot", "IBIT": "flat", "ETHA": "crash", "AMD": "flat"}
    infos = {
        "NVDA": {"quoteType": "EQUITY", "currency": "USD", "shortName": "NVIDIA", "revenueGrowth": 0.6,
                 "grossMargins": 0.75, "operatingMargins": 0.6, "freeCashflow": 6e10, "totalCash": 4e10,
                 "totalDebt": 1e10, "returnOnEquity": 0.9, "forwardPE": 30, "trailingPegRatio": 1.1,
                 "targetMeanPrice": 250, "recommendationMean": 1.4, "shortPercentOfFloat": 0.01},
        "SNDK": {"quoteType": "EQUITY", "currency": "USD", "shortName": "Sandisk", "revenueGrowth": -0.2,
                 "grossMargins": 0.2, "operatingMargins": -0.05, "freeCashflow": -1e9,
                 "targetMeanPrice": 45, "recommendationMean": 2.8},
        "MU": {"quoteType": "EQUITY", "currency": "USD", "shortName": "Micron", "revenueGrowth": 0.4,
               "grossMargins": 0.4, "operatingMargins": 0.3, "forwardPE": 12},
        "AMD": {"quoteType": "EQUITY", "currency": "USD", "shortName": "AMD", "revenueGrowth": 0.3,
                "grossMargins": 0.5, "operatingMargins": 0.2, "forwardPE": 28, "targetMeanPrice": 130,
                "recommendationMean": 1.8},
        "IBIT": {"quoteType": "ETF", "currency": "USD", "shortName": "iShares Bitcoin"},
        "ETHA": {"quoteType": "ETF", "currency": "USD", "shortName": "iShares Ethereum"},
    }
    monkeypatch.setattr(md, "history", lambda t, period="2y": series(shapes.get(t, "flat")) if t in shapes else None)
    monkeypatch.setattr(md, "info", lambda t: infos.get(t, {}))
    monkeypatch.setattr(md, "extras", lambda t: {"earnings_surprises_pct": [5, 3, -1, 8],
                                                 "rating_changes_90d": {"upgrades": 2, "downgrades": 0, "latest": []},
                                                 "insider_net_shares_6m": None, "headlines": ["Test headline"]})
    monkeypatch.setattr(md, "fear_greed", lambda: {"value": 20, "label": "Extreme Fear", "avg_7d": 22, "avg_30d": 30})
    monkeypatch.setattr(md, "fx_rate", lambda a, b: 1.0)
    state = {"confirmed": set()}

    def fake_crypto(coin):
        return {"coin": coin, "bottom_score": 80.0 if coin in state["confirmed"] else 35.0,
                "bottom_label": "strong_confirmation" if coin in state["confirmed"] else "early_accumulation",
                "confirmed_bottom": coin in state["confirmed"],
                "derivatives": {"funding_rate": -0.005, "long_liquidations_24h_usd": 8e7,
                                "short_liquidations_24h_usd": 2e7, "open_interest_24h_change_pct": -6},
                "caveats": []}
    monkeypatch.setattr(analysis, "crypto_context", fake_crypto)
    return {"db": db, "state": state}


def test_scores_and_labels(env):
    from app.analysis import analyze
    nvda, sndk, mu = analyze("NVDA"), analyze("SNDK"), analyze("MU")
    assert nvda["score"] > sndk["score"]
    assert sndk["label"] == "falling_knife"          # deep drop + weak trend + shrinking business
    assert mu["label"] == "trim_zone"                # far above 200d and overbought
    assert nvda["coverage_pct"] > 80
    assert any("revenue growth" in p for p in nvda["positives"])


def test_crypto_etf_uses_bottom_monitor(env):
    from app.analysis import analyze
    a = analyze("IBIT")
    assert a["kind"] == "crypto_etf" and a["underlying"] == "BTC"
    assert a["parts"]["bottom"] == 35.0
    assert a["parts"]["fear_greed"] is not None and a["parts"]["derivatives"] is not None


def test_plan_reserve_and_targets(env):
    from app import allocator, portfolio, jobs
    db = env["db"]
    for t, q, c in [("IBIT", 100, 60), ("ETHA", 100, 30), ("NVDA", 5, 100)]:
        db.set_holding(t, q, c)
    for t in ("SNDK", "AMD", "MU"):
        db.add_watch(t)
    analyses = jobs.run_analysis(save=True)
    pf = portfolio.valuate(analyses)
    assert pf["crypto_pct"] > 60
    plan = allocator.build_plan(1750, analyses, pf)
    tickers = {l["ticker"] for l in plan["lines"]}
    assert "SNDK" not in tickers and "MU" not in tickers   # falling knife / trim zone skipped
    assert plan["reserve_after"] == pytest.approx(350)     # 20% held back
    total = sum(l["amount_base"] for l in plan["lines"]) + plan["reserve_after"] - plan["reserve_before"]
    assert total == pytest.approx(1750, abs=5)
    assert plan["stock_amount"] >= plan["crypto_amount"]   # crypto overweight -> new money leans to stocks
    allocator.confirm_plan(plan)
    assert allocator.reserve_state()["balance"] == pytest.approx(350)

    # a confirmed BTC bottom releases the reserve into the BTC ETF
    env["state"]["confirmed"].add("BTC")
    analyses = jobs.run_analysis(save=False)
    plan2 = allocator.build_plan(1750, analyses, portfolio.valuate(analyses))
    sig = [l for l in plan2["lines"] if l["bucket"] == "signal"]
    assert sig and sig[0]["ticker"] == "IBIT"
    assert plan2["signal_amount"] == pytest.approx(700)
    assert plan2["reserve_after"] == 0


def test_signals_and_dedupe(env):
    from app import signals, portfolio, jobs
    db = env["db"]
    db.set_holding("MU", 100, 50)
    db.set_holding("NVDA", 1, 100)
    env["state"]["confirmed"].add("ETH")
    db.add_watch("ETHA")
    analyses = jobs.run_analysis(save=False)
    pf = portfolio.valuate(analyses)
    alerts = signals.evaluate(analyses, pf, {})
    rules = {(a["rule"], a["ticker"]) for a in alerts}
    assert ("trim", "MU") in rules
    assert ("profit", "MU") in rules                  # 50 -> ~260
    assert ("bottom", "ETH") in rules
    first = signals.filter_new(alerts)
    assert first and signals.filter_new(alerts) == []  # cooldown prevents repeats


def test_api_auth_and_tradingview(env):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        assert client.get("/api/v2/portfolio").status_code == 401
        r = client.put("/api/v2/portfolio?secret=s3cret",
                       json={"holdings": [{"ticker": "sola", "quantity": 10, "avg_cost": 9}], "watchlist": ["amd"]})
        assert r.status_code == 200
        assert any(h["ticker"] == "SOLA.TO" for h in r.json()["holdings"])   # alias resolved
        assert client.post("/webhooks/tradingview", json={"ticker": "NASDAQ:NVDA", "signal": "buy"}).status_code == 401
        r = client.post("/webhooks/tradingview",
                        json={"secret": "s3cret", "ticker": "NASDAQ:NVDA", "signal": "Bullish cross", "price": 101.5})
        assert r.json() == {"ok": True, "ticker": "NVDA", "signal": "bullish"}
        r = client.post("/webhooks/tradingview?secret=s3cret", content="AMD sell RSI overbought")
        assert r.json()["signal"] == "bearish"
        assert client.get("/dashboard?secret=s3cret").status_code == 200


def test_telegram_commands(env, monkeypatch):
    from app import jobs, config, telegram
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, chat_id=None: sent.append(text) or True)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    config.reload()
    jobs.handle_command("/bought nvda 2 100", 42)
    jobs.handle_command("/bought NVDA 2 120", 42)
    h = {x["ticker"]: x for x in env["db"].list_holdings()}["NVDA"]
    assert h["quantity"] == 4 and h["avg_cost"] == pytest.approx(110)
    jobs.handle_command("/holdings", 999)               # stranger ignored
    assert "NVDA" in sent[-1] and len(sent) == 2
    jobs.handle_command("/score SNDK", 42)
    assert "falling knife" in sent[-1]
    jobs.handle_command("/bought", 42)
    assert "Use /bought" in sent[-1]


def test_daily_and_monthly_messages(env, capsys):
    from app import jobs
    db = env["db"]
    for t, q, c in [("IBIT", 100, 60), ("ETHA", 100, 30), ("NVDA", 5, 100), ("MU", 10, 50)]:
        db.set_holding(t, q, c)
    db.add_watch("AMD")
    db.add_watch("SNDK")
    m = jobs.monthly_job(1750, send=False)
    assert "Plan for 1,750" in m["message"] and "Reserve:" in m["message"]
    d = jobs.daily_job(send=False)
    assert d["analyzed"] == 6
    with capsys.disabled():
        print("\n----- MONTHLY -----\n" + m["message"])
        print("\n----- DAILY -----\n" + (d["message"] or "(no new signals)"))
        print("\n----- SCORE -----\n" + jobs.fmt_analysis(jobs.analyze("NVDA")))


def test_postgres_translation():
    from app.dbconn import translate
    assert translate("INSERT OR REPLACE INTO kv_state VALUES(?,?)") == \
        "INSERT INTO kv_state VALUES(%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value"
    assert translate("INSERT OR IGNORE INTO watchlist VALUES(?,?)") == \
        "INSERT INTO watchlist VALUES(%s,%s) ON CONFLICT DO NOTHING"
    assert "SERIAL PRIMARY KEY" in translate("id INTEGER PRIMARY KEY AUTOINCREMENT, price REAL")
    assert "DOUBLE PRECISION" in translate("price REAL")
