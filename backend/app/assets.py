"""What each ticker is. Crypto ETFs are linked to their coin so the bottom-monitor
score and CoinGlass derivatives data feed into the ETF's rating."""

# ticker -> metadata. Unknown tickers are classified from Yahoo data at runtime.
KNOWN = {
    # spot crypto ETFs
    "IBIT":    {"kind": "crypto_etf", "underlying": "BTC", "theme": "crypto", "name": "iShares Bitcoin Trust"},
    "FBTC":    {"kind": "crypto_etf", "underlying": "BTC", "theme": "crypto"},
    "BTCC.TO": {"kind": "crypto_etf", "underlying": "BTC", "theme": "crypto"},
    "ETHA":    {"kind": "crypto_etf", "underlying": "ETH", "theme": "crypto", "name": "iShares Ethereum Trust"},
    "ETHH.TO": {"kind": "crypto_etf", "underlying": "ETH", "theme": "crypto"},
    "SOLA.TO": {"kind": "crypto_etf", "underlying": "SOL", "theme": "crypto", "name": "Evolve Solana ETF (CAD)"},
    "SOLA.U.TO": {"kind": "crypto_etf", "underlying": "SOL", "theme": "crypto"},
    "HYPG":    {"kind": "crypto_etf", "underlying": "HYPE", "theme": "crypto", "name": "Grayscale Hyperliquid Staking ETF"},
    # broad / thematic ETFs
    "SMH":  {"kind": "etf", "theme": "semis"},
    "SOXX": {"kind": "etf", "theme": "semis"},
    "QQQ":  {"kind": "etf", "theme": "broad"},
    "VOO":  {"kind": "etf", "theme": "broad"},
    "XEQT.TO": {"kind": "etf", "theme": "broad"},
    # stocks by theme
    "NVDA": {"kind": "stock", "theme": "semis"},
    "AMD":  {"kind": "stock", "theme": "semis"},
    "MU":   {"kind": "stock", "theme": "semis"},
    "SNDK": {"kind": "stock", "theme": "semis"},
    "TSM":  {"kind": "stock", "theme": "semis"},
    "AVGO": {"kind": "stock", "theme": "semis"},
    "ASML": {"kind": "stock", "theme": "semis"},
    "GOOGL": {"kind": "stock", "theme": "ai_platforms"},
    "META": {"kind": "stock", "theme": "ai_platforms"},
    "MSFT": {"kind": "stock", "theme": "ai_platforms"},
    "AMZN": {"kind": "stock", "theme": "ai_platforms"},
}

# Friendly aliases people type in Telegram.
ALIASES = {"SOLA": "SOLA.TO", "GOOG": "GOOGL"}

# Coins scored by the original bottom monitor (Binance pairs).
MONITORED_COINS = {"BTC", "ETH", "SOL"}


def normalize(ticker):
    t = ticker.strip().upper()
    return ALIASES.get(t, t)


def meta(ticker, yahoo_info=None):
    t = normalize(ticker)
    if t in KNOWN:
        m = dict(KNOWN[t])
    else:
        qt = (yahoo_info or {}).get("quoteType", "").upper()
        if qt == "CRYPTOCURRENCY":
            m = {"kind": "crypto", "underlying": t.split("-")[0], "theme": "crypto"}
        elif qt == "ETF":
            m = {"kind": "etf", "theme": "other"}
        else:
            m = {"kind": "stock", "theme": (yahoo_info or {}).get("sector", "other") or "other"}
    m["ticker"] = t
    m["is_crypto"] = m["kind"] in ("crypto_etf", "crypto")
    return m
