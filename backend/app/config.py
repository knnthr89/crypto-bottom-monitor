"""Central settings for the portfolio advisor. Every value can be overridden with a
Railway variable of the same name, so nothing needs a code change to tune."""
import os


def _f(name, default):
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


def _i(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return int(default)


def _list(name, default):
    raw = os.getenv(name, default)
    return [x.strip().upper() for x in raw.split(",") if x.strip()]


class Settings:
    def __init__(self):
        # --- money ---------------------------------------------------------
        self.MONTHLY_BUDGET = _f("MONTHLY_BUDGET", 1750)          # in BASE_CURRENCY
        self.BASE_CURRENCY = os.getenv("BASE_CURRENCY", "CAD").upper()
        self.RESERVE_PCT = _f("RESERVE_PCT", 20)                  # % of each month held back for signals
        self.RESERVE_MAX_MONTHS = _i("RESERVE_MAX_MONTHS", 3)     # unused reserve is invested after N months
        self.MIN_TICKET = _f("MIN_TICKET", 100)                   # smallest single buy suggested

        # --- risk limits ---------------------------------------------------
        self.TARGET_CRYPTO_PCT = _f("TARGET_CRYPTO_PCT", 60)      # long-run crypto share target
        self.MAX_SINGLE_STOCK_PCT = _f("MAX_SINGLE_STOCK_PCT", 12)
        self.MAX_SINGLE_CRYPTO_PCT = _f("MAX_SINGLE_CRYPTO_PCT", 35)
        self.TRAILING_REVIEW_PCT = _f("TRAILING_REVIEW_PCT", 35)  # drop from peak that triggers a thesis review
        self.PROFIT_TAKE_PCT = _f("PROFIT_TAKE_PCT", 100)         # gain vs cost that suggests taking some profit
        self.STOCK_PICKS_PER_MONTH = _i("STOCK_PICKS_PER_MONTH", 3)
        self.CRYPTO_PICKS_PER_MONTH = _i("CRYPTO_PICKS_PER_MONTH", 2)

        # --- universe ------------------------------------------------------
        self.DEFAULT_HOLDINGS = _list("DEFAULT_HOLDINGS", "ETHA,IBIT,SOLA.TO,HYPG,MU,GOOGL,META,NVDA")
        self.DEFAULT_WATCHLIST = _list("DEFAULT_WATCHLIST", "SNDK,AMD,TSM,AVGO,ASML,SMH")

        # --- schedule (local time) -----------------------------------------
        self.TIMEZONE = os.getenv("TIMEZONE", "America/Toronto")
        self.DAILY_JOB_HOUR = _i("DAILY_JOB_HOUR", 20)            # after US close and the UTC daily candle
        self.DAILY_JOB_MINUTE = _i("DAILY_JOB_MINUTE", 30)
        self.PAYDAY_DAY = _i("PAYDAY_DAY", 1)                     # day of month the plan is sent
        self.ENABLE_SCHEDULER = os.getenv("ENABLE_SCHEDULER", "true").lower() == "true"
        self.DAILY_DIGEST = os.getenv("DAILY_DIGEST", "signals_only")  # signals_only | always

        # --- integrations --------------------------------------------------
        self.TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
        self.PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")  # e.g. https://your-app.up.railway.app
        self.APP_SECRET = os.getenv("APP_SECRET", "")              # protects every /api/v2 route, webhooks and the dashboard
        self.ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
        self.ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5")


settings = Settings()


def reload():
    """Re-read environment (used by tests)."""
    global settings
    settings = Settings()
    return settings
