# Portfolio Advisor (v0.3)

Adds a portfolio advisor on top of the crypto bottom monitor. Everything runs in the same Railway service.

- **Scores every holding and watchlist ticker from 0 to 100, every day**
  - Stocks: quality 30, valuation 20, trend 15, dip 20, sentiment 15. Sentiment covers analyst ratings, earnings beats, upgrades and downgrades, insider activity and short interest.
  - Crypto ETFs (IBIT, ETHA, SOLA.TO, HYPG): your **bottom-monitor score** 35, dip 20, trend 15, CoinGlass derivatives 15 (funding, liquidations, open interest), crypto Fear & Greed 15.
  - Zones: 🟢 strong buy zone · 🟩 accumulate · ⚪ hold · 🔻 weak · 🔪 falling knife (deep drop, weak trend and a weak business, or no crypto bottom yet) · 🟠 trim zone (far above the 200-day average and overbought).
- **Monthly plan.** About 20% of each month goes to a signal reserve. It's spent when a crypto bottom is confirmed or a ticker scores 80+. If no signal arrives within 3 months, it's invested normally. The rest goes to the best-scoring names, steering toward your crypto target with new money only (nothing is ever sold).
- **Daily alerts on Telegram:** confirmed bottoms, new strong buy zones, falling knives, trim zones, positions over their cap, large gains (consider taking out your cost), large drops from peak while below the 200-day average (re-check why you own it), revenue turning negative, downgrade clusters and earnings in the next 3 days. Each alert has a cooldown so it doesn't repeat.
- **Market backdrop:** S&P 500, Nasdaq, semiconductors, BTC and ETH trends, VIX, 10-year yield, US dollar index and Fear & Greed.
- **TradingView webhook:** your alerts are forwarded to Telegram and add or subtract up to 10 points from that ticker's score for 7 days.
- **Dashboard** at `/dashboard?secret=APP_SECRET`, which works on a phone.
- **ETH and SOL now build daily history:** the daily job saves a bottom-monitor row for BTC, ETH and SOL every day.

> This is a research aid, not financial advice. The scores are rules applied to public data, not predictions.

## Setup (about 15 minutes)

### 1. Telegram bot
1. In Telegram, message **@BotFather**, send `/newbot`, pick a name, and copy the **token**.
2. Send your new bot any message (for example "hi").

### 2. Railway variables
In the service, under **Variables**, add:

| Variable | Value |
|---|---|
| `APP_SECRET` | a long random string (for example from a password manager) |
| `PUBLIC_URL` | your Railway domain, e.g. `https://xxx.up.railway.app` |
| `TELEGRAM_BOT_TOKEN` | the token from BotFather |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (add a Railway **Postgres** database first; **required**, otherwise your holdings are lost on every deploy). Alternative: a Railway Volume at `/data` with `DB_PATH=/data/monitor.db` |
| `MONTHLY_BUDGET` | `1750` |
| `BASE_CURRENCY` | `CAD` (or `USD`) |
| `COINGLASS_API_KEY` | you already have this |
| `ANTHROPIC_API_KEY` | optional; makes the plan's company summaries read better |

See `backend/.env.example` for every setting, including risk limits, schedule and number of picks.

### 3. Connect Telegram
After deploying, run this once from any terminal:
```bash
curl -X POST "https://YOUR-APP.up.railway.app/api/v2/telegram/setup?secret=YOUR_APP_SECRET"
```
Send `/start` to the bot. It replies with your **chat id**. Add `TELEGRAM_CHAT_ID=<that id>` in Railway and redeploy. From then on the bot only answers you.

### 4. Enter your holdings
In Telegram, one line per position (quantity, average cost in the ticker's own currency):
```
/set ETHA 120 28.50
/set IBIT 200 55.10
/set SOLA 300 9.80
/set HYPG 40 25
/set MU 10 95
/set GOOGL 5 170
/set META 2 600
/set NVDA 8 140
```
(`SOLA` is resolved automatically to `SOLA.TO`, the TSX listing.) Then use `/watch SNDK`, `/watch AMD`, and so on. SNDK, AMD, TSM, AVGO, ASML and SMH are on the watchlist by default.

### 5. TradingView alerts (optional)
For any alert, open **Notifications → Webhook URL**:
```
https://YOUR-APP.up.railway.app/webhooks/tradingview
```
Message:
```json
{"secret":"YOUR_APP_SECRET","ticker":"{{ticker}}","signal":"bullish","name":"RSI oversold daily","price":{{close}}}
```
Use `"signal":"bearish"` for bearish alerts. Good alerts to start with on the daily chart: RSI crossing up through 30, price crossing above the 200-day average, and 50/200 golden or death crosses.

## Telegram commands
```
/status    portfolio, reserve, market mood, scores
/score X   full read on one ticker
/plan      this month's plan (or /plan 2000)
/confirm   after buying, commit the plan (updates the reserve)
/bought X QTY PRICE   /sold X QTY PRICE   /set X QTY COST
/holdings  /watch X  /unwatch X  /check  /market
```

## Schedule (America/Toronto)
- **Every day at 20:30:** analysis, then alerts if anything new fired. **Sunday:** full weekly digest.
- **On `PAYDAY_DAY` at 09:00:** the monthly plan with a summary of each pick.

## API (`?secret=APP_SECRET` or header `X-App-Secret`)
`GET /api/v2/analysis` · `GET /api/v2/analysis/{ticker}` · `GET /api/v2/analysis/{ticker}/history` ·
`GET /api/v2/portfolio` · `PUT /api/v2/portfolio` · `POST /api/v2/portfolio/trade` ·
`GET /api/v2/plan?amount=1750&summaries=true` · `POST /api/v2/plan/confirm` · `GET /api/v2/regime` ·
`POST /api/v2/jobs/daily?wait=true` · `POST /api/v2/jobs/monthly` · `POST /webhooks/tradingview`

## Data sources and limits
- **Yahoo Finance via yfinance** (free, no key): prices, fundamentals, analyst targets, earnings, insiders, news. It's unofficial and occasionally rate-limits cloud servers. Failures are skipped and reported, never treated as good data. If it becomes a problem, swapping in a paid fundamentals API only touches `market_data.py`.
- **Binance, CoinGlass, ETF flows and Google Trends:** unchanged from the bottom monitor. HYPE isn't covered by the bottom monitor, so HYPG is rated on its price action, CoinGlass HYPE derivatives and Fear & Greed.
- **Cost basis** is assumed to be in each ticker's own currency (SOLA.TO in CAD, the US tickers in USD). Values are converted to `BASE_CURRENCY`.
- **Backtest the new scores** after a few months of daily snapshots (`/api/v2/analysis/{ticker}/history`) before trusting them heavily.
