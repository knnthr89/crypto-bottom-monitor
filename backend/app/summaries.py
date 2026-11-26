"""Short plain-language summary per ticker. Uses Claude if ANTHROPIC_API_KEY is set
(only for the few names in the monthly plan, so cost stays tiny); otherwise a
template built from the same data."""
import json
import logging

import requests

from . import config

log = logging.getLogger(__name__)


def _compact(a):
    keep = {k: a.get(k) for k in ("ticker", "name", "kind", "price", "currency", "score", "label",
                                  "parts", "positives", "negatives", "analyst_upside_pct", "sector", "industry")}
    t = a.get("technicals") or {}
    keep["technicals"] = {k: t.get(k) for k in ("dist_200d_pct", "rsi14", "ret_3m_pct", "ret_1y_pct",
                                                "drawdown_from_52w_high_pct", "volatility_annual_pct")}
    f = a.get("fundamentals") or {}
    keep["fundamentals"] = {k: f.get(k) for k in ("revenueGrowth", "earningsGrowth", "grossMargins", "operatingMargins",
                                                  "forwardPE", "peg", "recommendationKey", "numberOfAnalystOpinions")}
    x = a.get("extras") or {}
    keep["next_earnings"] = x.get("next_earnings")
    keep["earnings_surprises_pct"] = x.get("earnings_surprises_pct")
    keep["headlines"] = (x.get("headlines") or [])[:5]
    c = a.get("crypto") or {}
    if c:
        keep["crypto"] = {k: c.get(k) for k in ("coin", "bottom_score", "bottom_label", "confirmed_bottom")}
        keep["crypto"]["funding_rate"] = (c.get("derivatives") or {}).get("funding_rate")
    return keep


def template_summary(a):
    lines = [f"{a['ticker']} ({a.get('name')}) · score {a.get('score')} · {a.get('label', '').replace('_', ' ')}"]
    if a.get("positives"):
        lines.append("+ " + "; ".join(a["positives"][:4]))
    if a.get("negatives"):
        lines.append("− " + "; ".join(a["negatives"][:3]))
    x = a.get("extras") or {}
    if x.get("next_earnings"):
        lines.append(f"Next earnings: {str(x['next_earnings'])[:10]}")
    if x.get("headlines"):
        lines.append("News: " + x["headlines"][0])
    return "\n".join(lines)


def summarize(a):
    key = config.settings.ANTHROPIC_API_KEY
    if not key:
        return template_summary(a)
    prompt = (
        "You are helping a long-term (2-year) personal investor. From this JSON, write a 3-4 sentence plain-English "
        "summary: what the company/asset is, how the business or trend is going, what looks good, the main risk, and "
        "any upcoming event. No buy/sell instruction, no hype, use only the data given.\n\n"
        + json.dumps(_compact(a), default=str)
    )
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": config.settings.ANTHROPIC_MODEL, "max_tokens": 300,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=40,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text").strip()
        return f"{a['ticker']} · score {a.get('score')} · {a.get('label', '').replace('_', ' ')}\n{text}" if text \
            else template_summary(a)
    except Exception as exc:  # noqa: BLE001
        log.warning("summary via Claude failed for %s: %s", a.get("ticker"), exc)
        return template_summary(a)
