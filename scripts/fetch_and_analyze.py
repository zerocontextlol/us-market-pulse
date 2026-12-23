#!/usr/bin/env python3
"""US Market Pulse: fetch US stocks/ETFs + macro news, analyze with Gemini, alert Discord."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

try:
    import requests
except ImportError:
    requests = None

try:
    import feedparser
except ImportError:
    feedparser = None

try:
    import yfinance as yf
except ImportError:
    yf = None

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "watchlist.json"
DATA_DIR = ROOT / "data"
LATEST_PATH = DATA_DIR / "latest.json"
HISTORY_PATH = DATA_DIR / "history.json"
STATE_PATH = DATA_DIR / "state.json"

HKT = timezone(timedelta(hours=8))

RSS_FEEDS = [
    ("Fed & 息率", "https://news.google.com/rss/search?q=Federal+Reserve+interest+rate+OR+FOMC+OR+CPI+inflation&hl=en-US&gl=US&ceid=US:en"),
    ("政治 & 外交", "https://news.google.com/rss/search?q=US+tariffs+OR+trade+war+OR+geopolitics+stock+market&hl=en-US&gl=US&ceid=US:en"),
    ("美股大市", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=SPY,QQQ,^GSPC&region=US&lang=en-US"),
    ("AI & 晶片", "https://news.google.com/rss/search?q=NVDA+OR+Anthropic+ANT+OR+MU+OR+SNDK+OR+WDC+OR+MRVL+OR+NBIS+OR+CRWV+AI+stock&hl=en-US&gl=US&ceid=US:en"),
    ("醫療保健", "https://news.google.com/rss/search?q=MRNA+OR+BNTX+OR+XBI+OR+Eli+Lilly+OR+FDA+biotech+stocks&hl=en-US&gl=US&ceid=US:en"),
    ("航太 & 衛星", "https://news.google.com/rss/search?q=SpaceX+SPCX+OR+RKLB+OR+ASTS+space+stock&hl=en-US&gl=US&ceid=US:en"),
    ("Crypto 相關", "https://news.google.com/rss/search?q=Bitcoin+ETF+IBIT+OR+Coinbase+COIN+OR+MSTR+stock&hl=en-US&gl=US&ceid=US:en"),
]

URGENT_KEYWORDS = [
    "rate cut", "rate hike", "fomc", "fed holds", "emergency", "tariff",
    "sanction", "war ", "missile", "cpi", "nfp", "payroll", "crash",
    "surge", "halt", "circuit breaker", "ban ", "recession", "default",
]

BULLISH_WORDS = ["rally", "surge", "beat", "upgrade", "bullish", "cut", "record", "gain", "soar", "jump", "strong"]
BEARISH_WORDS = ["drop", "fall", "plunge", "miss", "downgrade", "bearish", "hike", "tariff", "war", "fear", "slump", "weak"]


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def now_iso() -> tuple[str, str]:
    utc_now = datetime.now(timezone.utc)
    hkt_now = utc_now.astimezone(HKT)
    return utc_now.strftime("%Y-%m-%dT%H:%M:%SZ"), hkt_now.strftime("%Y-%m-%d %H:%M HKT")


def get_us_market_session(utc_now: datetime) -> dict[str, str]:
    # Approximate ET offset (UTC-4 during DST Mar-Nov, UTC-5 otherwise).
    month = utc_now.month
    et_offset = -4 if 3 <= month <= 10 else -5
    if month == 3 and utc_now.day < 8:
        et_offset = -5
    if month == 11 and utc_now.day < 2:
        et_offset = -4
    et_now = utc_now.astimezone(timezone(timedelta(hours=et_offset)))
    weekday = et_now.weekday()
    mins = et_now.hour * 60 + et_now.minute

    if weekday >= 5:
        status, label = "closed", "休市（週末）"
    elif 570 <= mins < 960:  # 09:30 - 16:00 ET
        status, label = "regular", "美股開市中"
    elif 240 <= mins < 570:  # 04:00 - 09:30 ET
        status, label = "pre", "盤前交易"
    elif 960 <= mins < 1200:  # 16:00 - 20:00 ET
        status, label = "after", "盤後交易"
    else:
        status, label = "closed", "休市"

    tz_name = "EDT" if et_offset == -4 else "EST"
    return {
        "status": status,
        "label": label,
        "etTime": et_now.strftime(f"%Y-%m-%d %H:%M {tz_name}"),
    }


def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def compute_atr(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    trs = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    return round(sum(trs[-period:]) / period, 2)


def safe_float(val: Any) -> float | None:
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def fetch_market_quotes(config: dict[str, Any]) -> list[dict[str, Any]]:
    if yf is None:
        raise RuntimeError("yfinance is not installed. Run: pip install -r scripts/requirements.txt")

    symbol_meta: dict[str, dict[str, str]] = {}
    symbols: list[str] = []
    for cat in config["categories"]:
        for item in cat["tickers"]:
            sym = item["symbol"]
            symbols.append(sym)
            symbol_meta[sym] = {
                "symbol": sym,
                "name": item["name"],
                "type": item["type"],
                "categoryId": cat["id"],
                "categoryName": cat["shortName"],
            }

    df = yf.download(
        tickers=" ".join(symbols),
        period="3mo",
        interval="1d",
        group_by="ticker",
        auto_adjust=True,
        progress=False,
        threads=True,
    )

    quotes: list[dict[str, Any]] = []
    for sym in symbols:
        meta = symbol_meta[sym]
        try:
            sub = df[sym].dropna(how="all") if len(symbols) > 1 else df.dropna(how="all")
            if sub.empty or "Close" not in sub:
                continue
            closes = [safe_float(v) for v in sub["Close"].tolist()]
            highs = [safe_float(v) for v in sub["High"].tolist()]
            lows = [safe_float(v) for v in sub["Low"].tolist()]
            volumes = [safe_float(v) for v in sub["Volume"].tolist()]

            valid_idx = [i for i, c in enumerate(closes) if c is not None]
            if len(valid_idx) < 2:
                continue
            closes = [closes[i] for i in valid_idx if closes[i] is not None]
            highs = [highs[i] if highs[i] is not None else closes[k] for k, i in enumerate(valid_idx)]
            lows = [lows[i] if lows[i] is not None else closes[k] for k, i in enumerate(valid_idx)]
            volumes = [volumes[i] if volumes[i] is not None else 0.0 for i in valid_idx]

            last = closes[-1]
            prev = closes[-2]
            change_pct = ((last - prev) / prev) * 100.0 if prev else 0.0
            change_5d_pct = ((last - closes[-6]) / closes[-6]) * 100.0 if len(closes) >= 6 and closes[-6] else 0.0
            sma20 = sum(closes[-20:]) / min(len(closes), 20)
            avg_vol20 = sum(volumes[-21:-1]) / max(1, len(volumes[-21:-1]))
            vol_ratio = (volumes[-1] / avg_vol20) if avg_vol20 > 0 else 1.0
            rsi14 = compute_rsi(closes, 14)
            atr14 = compute_atr(highs, lows, closes, 14)

            if last > sma20 and (rsi14 or 50) < 72:
                trend = "上升趨勢"
            elif last > sma20 and (rsi14 or 50) >= 72:
                trend = "偏強超買"
            elif last < sma20 and (rsi14 or 50) <= 32:
                trend = "超賣反彈區"
            else:
                trend = "偏弱整理"

            quotes.append({
                **meta,
                "price": round(last, 2),
                "prevClose": round(prev, 2),
                "changePct": round(change_pct, 2),
                "change5dPct": round(change_5d_pct, 2),
                "dayHigh": round(highs[-1], 2),
                "dayLow": round(lows[-1], 2),
                "sma20": round(sma20, 2),
                "rsi14": rsi14,
                "atr14": atr14,
                "volRatio": round(vol_ratio, 2),
                "trend": trend,
            })
        except Exception as exc:
            print(f"[warn] Failed parsing {sym}: {exc}", file=sys.stderr)
            continue

    return quotes


def score_headline_sentiment(title: str) -> str:
    low = title.lower()
    bull = sum(1 for w in BULLISH_WORDS if w in low)
    bear = sum(1 for w in BEARISH_WORDS if w in low)
    if bull > bear:
        return "bullish"
    if bear > bull:
        return "bearish"
    return "neutral"


def fetch_news(max_per_feed: int = 5) -> list[dict[str, Any]]:
    if feedparser is None:
        return []
    seen_titles: set[str] = set()
    items: list[dict[str, Any]] = []
    for category, url in RSS_FEEDS:
        try:
            resp = requests.get(
                url,
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0 (compatible; USMarketPulse/1.0)"},
            )
            if resp.status_code != 200:
                continue
            parsed = feedparser.parse(resp.content)
            count = 0
            for entry in parsed.entries:
                title = re.sub(r"\s+", " ", (entry.get("title") or "").strip())
                if not title or title.lower() in seen_titles:
                    continue
                seen_titles.add(title.lower())
                low = title.lower()
                is_urgent = any(k in low for k in URGENT_KEYWORDS)
                source = ""
                if isinstance(entry.get("source"), dict):
                    source = entry["source"].get("title", "")
                items.append({
                    "category": category,
                    "title": title,
                    "link": entry.get("link", ""),
                    "source": source or category,
                    "published": entry.get("published", ""),
                    "sentiment": score_headline_sentiment(title),
                    "urgent": is_urgent,
                })
                count += 1
                if count >= max_per_feed:
                    break
        except Exception as exc:
            print(f"[warn] News fetch failed for {category}: {exc}", file=sys.stderr)
            continue
    # Urgent news first, keep capped for concise display and Gemini token efficiency
    items.sort(key=lambda x: (not x["urgent"], x["category"]))
    return items[:28]


def detect_big_moves(
    quotes: list[dict[str, Any]],
    news: list[dict[str, Any]],
    prev_prices: dict[str, float],
    thresholds: dict[str, Any],
) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    etf_thresh = float(thresholds.get("etfBigMovePct", 1.8))
    stock_thresh = float(thresholds.get("stockBigMovePct", 4.2))
    vix_thresh = float(thresholds.get("vixSpikePct", 8.0))
    delta_thresh = float(thresholds.get("deltaAlertPct", 1.2))

    for q in quotes:
        sym = q["symbol"]
        pct = abs(q["changePct"])
        if sym == "^VIX" and q["changePct"] >= vix_thresh:
            alerts.append({
                "symbol": sym,
                "severity": "high",
                "message": f"恐慌指數 VIX 急升 {q['changePct']:+.2f}%（現報 {q['price']}）",
            })
        elif q["type"] == "ETF" and pct >= etf_thresh:
            alerts.append({
                "symbol": sym,
                "severity": "medium" if pct < etf_thresh * 1.5 else "high",
                "message": f"{sym}（{q['categoryName']}）單日波動 {q['changePct']:+.2f}%（現報 ${q['price']}）",
            })
        elif q["type"] == "Stock" and pct >= stock_thresh:
            alerts.append({
                "symbol": sym,
                "severity": "medium" if pct < stock_thresh * 1.4 else "high",
                "message": f"{sym} 單日異動 {q['changePct']:+.2f}%（現報 ${q['price']}，量比 {q['volRatio']}x）",
            })
        if sym in prev_prices and prev_prices[sym] > 0:
            delta_pct = ((q["price"] - prev_prices[sym]) / prev_prices[sym]) * 100.0
            if abs(delta_pct) >= delta_thresh and sym != "^VIX":
                alerts.append({
                    "symbol": sym,
                    "severity": "high",
                    "message": f"{sym} 較上次更新快速變動 {delta_pct:+.2f}%（現報 ${q['price']}）",
                })

    urgent_news = [n for n in news if n.get("urgent")]
    if urgent_news:
        top = urgent_news[0]
        alerts.append({
            "symbol": "MACRO",
            "severity": "medium",
            "message": f"重要宏觀/突發消息（{top['category']}）：{top['title'][:90]}",
        })

    return alerts[:8]


def fallback_analysis(
    quotes: list[dict[str, Any]],
    news: list[dict[str, Any]],
    alerts: list[dict[str, str]],
) -> dict[str, Any]:
    by_sym = {q["symbol"]: q for q in quotes}
    spy = by_sym.get("SPY", {})
    qqq = by_sym.get("QQQ", {})
    vix = by_sym.get("^VIX", {})

    spy_chg = spy.get("changePct", 0.0)
    qqq_chg = qqq.get("changePct", 0.0)
    vix_lvl = vix.get("price", 18.0)

    if spy_chg >= 0.7 and qqq_chg >= 0.8 and vix_lvl < 20:
        sentiment, sentiment_label = "bullish", "偏多樂觀"
    elif spy_chg <= -0.7 or vix_lvl >= 24:
        sentiment, sentiment_label = "bearish", "偏淡避險"
    elif alerts:
        sentiment, sentiment_label = "cautious", "波動審慎"
    else:
        sentiment, sentiment_label = "neutral", "中性觀望"

    # Build category average moves
    cat_moves: dict[str, list[float]] = {}
    for q in quotes:
        if q["symbol"] == "^VIX":
            continue
        cat_moves.setdefault(q["categoryName"], []).append(q["changePct"])
    sorted_cats = sorted(
        [(k, sum(v) / len(v)) for k, v in cat_moves.items()],
        key=lambda x: x[1],
        reverse=True,
    )
    sector_highlights = []
    if sorted_cats:
        best = sorted_cats[0]
        worst = sorted_cats[-1]
        sector_highlights.append(f"最強板塊：{best[0]}（平均 {best[1]:+.2f}%）")
        sector_highlights.append(f"最弱板塊：{worst[0]}（平均 {worst[1]:+.2f}%）")

    # Select up to 4 short-term setup candidates using simple momentum + RSI + ATR
    tradable = [q for q in quotes if q["symbol"] != "^VIX" and q.get("atr14")]
    tradable.sort(key=lambda q: (abs(q["changePct"]) * 0.6 + (q["volRatio"] or 1.0) * 1.2), reverse=True)
    setups = []
    for q in tradable[:5]:
        price = q["price"]
        atr = q["atr14"] or max(price * 0.02, 1.0)
        rsi = q.get("rsi14") or 50.0
        if rsi <= 38:
            direction = "LONG"
            entry_low = round(price * 0.99, 2)
            entry_high = round(price * 1.005, 2)
            tp = round(price + atr * 2.2, 2)
            sl = round(price - atr * 1.1, 2)
            thesis = f"RSI {rsi} 處於偏低反彈區，留意守穩短期支撐後短炒反彈。"
        elif q["price"] >= q["sma20"] and q["changePct"] >= 0:
            direction = "LONG"
            entry_low = round(max(q["sma20"], price - atr * 0.45), 2)
            entry_high = round(price, 2)
            tp = round(price + atr * 2.0, 2)
            sl = round(entry_low - atr * 0.95, 2)
            thesis = f"股價站穩 20 日均線（${q['sma20']}）上方，量比 {q['volRatio']}x，順勢留意回踩承接。"
        else:
            direction = "WATCH"
            entry_low = round(price - atr * 0.8, 2)
            entry_high = round(price - atr * 0.3, 2)
            tp = round(price + atr * 1.5, 2)
            sl = round(entry_low - atr * 0.9, 2)
            thesis = f"短線仍受制 20 日均線（${q['sma20']}），暫列觀察，待企穩或回落至支撐區再部署。"

        risk = max(entry_high - sl, 0.01)
        reward = max(tp - entry_high, 0.01)
        rr = round(reward / risk, 1)
        setups.append({
            "symbol": q["symbol"],
            "name": q["name"],
            "category": q["categoryName"],
            "direction": direction,
            "confidence": "中" if q["volRatio"] >= 1.2 else "中低",
            "entryZone": f"${entry_low:.2f} - ${entry_high:.2f}",
            "topProfit": f"${tp:.2f}",
            "stopLoss": f"${sl:.2f}",
            "riskReward": f"1 : {rr}",
            "timeframe": "1-5 個交易日",
            "thesis": thesis,
            "invalidation": f"有效跌穿 ${sl:.2f} 或放量跌破關鍵支撐",
        })

    urgent_titles = [n["title"] for n in news if n.get("urgent")][:3]
    key_drivers = urgent_titles or [n["title"] for n in news[:3]] or ["暫無重大突發新聞，以技術面及板塊輪動為主。"]

    return {
        "engine": "rule-based",
        "model": "quantitative-fallback",
        "sentiment": sentiment,
        "sentimentLabel": sentiment_label,
        "headline": f"大市 {sentiment_label}：SPY {spy_chg:+.2f}% / QQQ {qqq_chg:+.2f}% / VIX {vix_lvl:.2f}",
        "summary": (
            f"美股整體表現{sentiment_label}，標普 ETF（SPY）變動 {spy_chg:+.2f}%，"
            f"納指 ETF（QQQ）變動 {qqq_chg:+.2f}%，恐慌指數 VIX 報 {vix_lvl:.2f}。"
            + (f" 目前偵測到 {len(alerts)} 項顯著異動，建議控制倉位並嚴守止蝕。" if alerts else " 目前波幅溫和，可留意強勢板塊回踩短炒機會。")
        ),
        "keyDrivers": key_drivers,
        "sectorHighlights": sector_highlights,
        "shortTermSetups": setups,
        "riskWatch": "（目前未偵測或未設定 GEMINI_API_KEY，已自動使用量化規則版分析。設定 Key 後將自動升級為 Gemini AI 深度解讀。）",
    }


def call_gemini_analysis(
    quotes: list[dict[str, Any]],
    news: list[dict[str, Any]],
    alerts: list[dict[str, str]],
    market_session: dict[str, str],
) -> dict[str, Any] | None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    compact_quotes = [
        {
            "s": q["symbol"],
            "cat": q["categoryName"],
            "px": q["price"],
            "chg%": q["changePct"],
            "5d%": q["change5dPct"],
            "sma20": q["sma20"],
            "rsi14": q["rsi14"],
            "atr14": q["atr14"],
            "volR": q["volRatio"],
        }
        for q in quotes
    ]
    compact_news = [
        {"cat": n["category"], "title": n["title"], "urgent": n["urgent"]}
        for n in news[:20]
    ]

    prompt = f"""你係一位專業嘅美股及宏觀分析師，請用香港投資者易讀嘅繁體中文（專業簡潔，可自然夾雜常用英文金融術語如 ETF、CPI、FOMC、Support/Resistance），根據以下即時市場數據與新聞，輸出嚴格嘅 JSON 報告。

市場時段：{market_session['label']}（{market_session['etTime']}）
異動警報：{json.dumps(alerts, ensure_ascii=False)}
股票與 ETF 數據：{json.dumps(compact_quotes, ensure_ascii=False)}
最新財經/政治/外交/板塊新聞：{json.dumps(compact_news, ensure_ascii=False)}

請只輸出 JSON，欄位如下（唔好包 markdown code fence）：
{{
  "sentiment": "bullish | neutral | cautious | bearish 其中一個",
  "sentimentLabel": "例如：偏多樂觀 / 震盪觀望 / 謹慎偏淡",
  "headline": "一句總結今日核心走勢（30字內）",
  "summary": "100-180字整體分析，涵蓋大市、利率/政治/外交影響、資金流向。",
  "keyDrivers": ["重點驅動因素1", "重點驅動因素2", "重點驅動因素3"],
  "sectorHighlights": ["最強板塊與原因", "最弱板塊與原因", "其他值得留意輪動"],
  "shortTermSetups": [
    {{
      "symbol": "必須嚟自提供清單",
      "name": "簡稱",
      "category": "所屬板塊",
      "direction": "LONG 或 WATCH 或 HEDGE",
      "confidence": "高 / 中高 / 中 / 中低",
      "entryZone": "例如 $123.50 - $126.00",
      "topProfit": "例如 $136.00",
      "stopLoss": "例如 $119.50",
      "riskReward": "例如 1 : 2.1",
      "timeframe": "例如 1-5 個交易日",
      "thesis": "簡短清晰嘅短炒邏輯",
      "invalidation": "失效條件（例如跌穿某價位）"
    }}
  ],
  "riskWatch": "提醒最重要嘅短期風險（例如議息、數據、關稅、財報或 VIX 波動）。"
}}

要求：
1. shortTermSetups 提供 4 至 6 隻最值得短炒或觀察嘅美股/ETF，覆蓋唔同板塊（例如唔好全部都係晶片）。
2. entryZone、topProfit、stopLoss 必須參考現價 px、sma20 同 atr14，數值合理。
3. 唔好捏造提供清單以外嘅價位數據。"""

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.35,
            "responseMimeType": "application/json",
        },
    }

    try:
        resp = requests.post(endpoint, json=body, timeout=45)
        if resp.status_code != 200:
            print(f"[warn] Gemini API returned HTTP {resp.status_code}: {resp.text[:250]}", file=sys.stderr)
            return None
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
        parsed = json.loads(cleaned)
        parsed["engine"] = "gemini"
        parsed["model"] = model
        return parsed
    except Exception as exc:
        print(f"[warn] Gemini analysis failed, falling back to rules: {exc}", file=sys.stderr)
        return None


def build_discord_payload(report: dict[str, Any], is_alert: bool = False) -> dict[str, Any]:
    analysis = report["analysis"]
    sentiment = analysis.get("sentiment", "neutral")
    color_map = {
        "bullish": 0x10B981,
        "neutral": 0x38BDF8,
        "cautious": 0xF59E0B,
        "bearish": 0xF43F5E,
    }
    color = 0xF59E0B if is_alert else color_map.get(sentiment, 0x38BDF8)

    prefix = "🚨 即時異動警報" if is_alert else "📊 美股每日/定時分析"
    title = f"{prefix}｜{analysis.get('headline', 'US Market Pulse')}"

    fields = []
    if report.get("alerts"):
        alert_lines = "\n\n".join(f"• {a['message']}" for a in report["alerts"][:4])
        fields.append({"name": "⚡ 異動偵測", "value": f"{alert_lines}\n\u200b"[:1024], "inline": False})

    setups = analysis.get("shortTermSetups", [])[:4]
    if setups:
        setup_lines = []
        for s in setups:
            setup_lines.append(
                f"**{s['symbol']}** `{s['direction']}`\n"
                f"入手 `{s['entryZone']}`｜止賺 `{s['topProfit']}`｜止蝕 `{s['stopLoss']}`\n"
                f"_{s.get('thesis', '')[:85]}_"
            )
        setup_text = "\n\n".join(setup_lines)
        fields.append({"name": "🎯 短炒觀察名單（參考）", "value": f"{setup_text}\n\u200b"[:1024], "inline": False})

    drivers = analysis.get("keyDrivers", [])[:3]
    if drivers:
        driver_lines = "\n\n".join(f"• {d[:110]}" for d in drivers)
        fields.append({
            "name": "🌍 宏觀 & 新聞焦點",
            "value": driver_lines[:1024],
            "inline": False,
        })

    footer_text = (
        f"更新：{report['updatedAtHkt']} · 引擎：{analysis.get('model', 'fallback')} · "
        f"僅供參考，非投資建議"
    )
    embed: dict[str, Any] = {
        "title": title[:256],
        "description": analysis.get("summary", "")[:2000],
        "color": color,
        "fields": fields,
        "footer": {"text": footer_text[:2048]},
    }
    if report.get("dashboardUrl"):
        embed["url"] = report["dashboardUrl"]

    return {"username": "US Market Pulse", "embeds": [embed]}


def send_discord(report: dict[str, Any], is_alert: bool = False) -> bool:
    default_hook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    alert_hook = os.environ.get("DISCORD_ALERT_WEBHOOK_URL", "").strip() or default_hook
    daily_hook = os.environ.get("DISCORD_DAILY_WEBHOOK_URL", "").strip() or default_hook
    target = alert_hook if is_alert else daily_hook
    if not target:
        print("[info] No Discord webhook configured; skipping Discord notification.")
        return False

    payload = build_discord_payload(report, is_alert=is_alert)
    try:
        resp = requests.post(target, json=payload, timeout=15)
        if resp.status_code in (200, 204):
            print(f"[info] Discord notification sent ({'alert' if is_alert else 'report'}).")
            return True
        print(f"[warn] Discord webhook HTTP {resp.status_code}: {resp.text[:200]}", file=sys.stderr)
        return False
    except Exception as exc:
        print(f"[warn] Discord send failed: {exc}", file=sys.stderr)
        return False


def build_seed_report(config: dict[str, Any]) -> dict[str, Any]:
    utc_str, hkt_str = now_iso()
    session = get_us_market_session(datetime.now(timezone.utc))
    sample_quotes = [
        {"symbol": "SPY", "name": "SPDR S&P 500 ETF", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 598.40, "prevClose": 594.10, "changePct": 0.72, "change5dPct": 1.65, "dayHigh": 599.80, "dayLow": 593.90, "sma20": 589.20, "rsi14": 60.4, "atr14": 6.40, "volRatio": 1.12, "trend": "上升趨勢"},
        {"symbol": "QQQ", "name": "Invesco Nasdaq 100 ETF", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 519.85, "prevClose": 514.20, "changePct": 1.10, "change5dPct": 2.40, "dayHigh": 521.40, "dayLow": 513.80, "sma20": 508.90, "rsi14": 62.8, "atr14": 7.80, "volRatio": 1.24, "trend": "上升趨勢"},
        {"symbol": "DIA", "name": "SPDR Dow Jones ETF", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 438.20, "prevClose": 437.10, "changePct": 0.25, "change5dPct": 0.55, "dayHigh": 439.90, "dayLow": 436.20, "sma20": 435.40, "rsi14": 54.1, "atr14": 4.20, "volRatio": 0.94, "trend": "上升趨勢"},
        {"symbol": "IWM", "name": "iShares Russell 2000 ETF", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 231.60, "prevClose": 232.90, "changePct": -0.56, "change5dPct": -0.80, "dayHigh": 233.50, "dayLow": 230.80, "sma20": 232.10, "rsi14": 47.6, "atr14": 3.55, "volRatio": 1.01, "trend": "偏弱整理"},
        {"symbol": "TLT", "name": "iShares 20+ Year Treasury Bond", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 91.45, "prevClose": 91.85, "changePct": -0.44, "change5dPct": -1.10, "dayHigh": 92.10, "dayLow": 91.20, "sma20": 92.30, "rsi14": 44.2, "atr14": 1.25, "volRatio": 0.98, "trend": "偏弱整理"},
        {"symbol": "GLD", "name": "SPDR Gold Shares", "type": "ETF", "categoryId": "macro", "categoryName": "大市 ETF", "price": 248.30, "prevClose": 246.70, "changePct": 0.65, "change5dPct": 1.85, "dayHigh": 249.10, "dayLow": 246.10, "sma20": 244.60, "rsi14": 59.3, "atr14": 3.10, "volRatio": 1.08, "trend": "上升趨勢"},
        {"symbol": "^VIX", "name": "CBOE Volatility Index", "type": "Index", "categoryId": "macro", "categoryName": "大市 ETF", "price": 15.20, "prevClose": 16.05, "changePct": -5.30, "change5dPct": -8.40, "dayHigh": 16.30, "dayLow": 15.05, "sma20": 16.80, "rsi14": 42.1, "atr14": 1.35, "volRatio": 1.0, "trend": "偏弱整理"},
        {"symbol": "NVDA", "name": "NVIDIA", "type": "Stock", "categoryId": "mag7", "categoryName": "Mag 7", "price": 141.80, "prevClose": 137.90, "changePct": 2.83, "change5dPct": 5.20, "dayHigh": 142.60, "dayLow": 138.10, "sma20": 136.40, "rsi14": 63.5, "atr14": 4.90, "volRatio": 1.42, "trend": "上升趨勢"},
        {"symbol": "AAPL", "name": "Apple", "type": "Stock", "categoryId": "mag7", "categoryName": "Mag 7", "price": 236.40, "prevClose": 234.90, "changePct": 0.64, "change5dPct": 1.45, "dayHigh": 237.20, "dayLow": 234.10, "sma20": 231.80, "rsi14": 58.2, "atr14": 3.80, "volRatio": 0.96, "trend": "上升趨勢"},
        {"symbol": "MSFT", "name": "Microsoft", "type": "Stock", "categoryId": "mag7", "categoryName": "Mag 7", "price": 431.20, "prevClose": 427.60, "changePct": 0.84, "change5dPct": 1.90, "dayHigh": 432.50, "dayLow": 426.90, "sma20": 422.50, "rsi14": 57.6, "atr14": 6.90, "volRatio": 1.05, "trend": "上升趨勢"},
        {"symbol": "META", "name": "Meta Platforms", "type": "Stock", "categoryId": "mag7", "categoryName": "Mag 7", "price": 604.50, "prevClose": 599.20, "changePct": 0.88, "change5dPct": 2.15, "dayHigh": 606.80, "dayLow": 598.10, "sma20": 590.30, "rsi14": 61.1, "atr14": 12.20, "volRatio": 1.02, "trend": "上升趨勢"},
        {"symbol": "TSLA", "name": "Tesla", "type": "Stock", "categoryId": "mag7", "categoryName": "Mag 7", "price": 342.10, "prevClose": 348.50, "changePct": -1.84, "change5dPct": -3.10, "dayHigh": 351.20, "dayLow": 340.00, "sma20": 345.60, "rsi14": 46.8, "atr14": 16.40, "volRatio": 1.28, "trend": "偏弱整理"},
        {"symbol": "SMH", "name": "VanEck Semiconductor ETF", "type": "ETF", "categoryId": "ai_semi", "categoryName": "AI / 晶片", "price": 258.90, "prevClose": 252.80, "changePct": 2.41, "change5dPct": 4.35, "dayHigh": 259.60, "dayLow": 253.20, "sma20": 248.70, "rsi14": 61.9, "atr14": 5.80, "volRatio": 1.33, "trend": "上升趨勢"},
        {"symbol": "AVGO", "name": "Broadcom", "type": "Stock", "categoryId": "ai_semi", "categoryName": "AI / 晶片", "price": 182.40, "prevClose": 178.20, "changePct": 2.36, "change5dPct": 4.80, "dayHigh": 183.10, "dayLow": 178.50, "sma20": 174.90, "rsi14": 62.4, "atr14": 5.20, "volRatio": 1.31, "trend": "上升趨勢"},
        {"symbol": "AMD", "name": "AMD", "type": "Stock", "categoryId": "ai_semi", "categoryName": "AI / 晶片", "price": 148.20, "prevClose": 146.90, "changePct": 0.89, "change5dPct": 1.10, "dayHigh": 149.80, "dayLow": 145.60, "sma20": 149.10, "rsi14": 49.4, "atr14": 4.85, "volRatio": 1.07, "trend": "偏弱整理"},
        {"symbol": "IBIT", "name": "iShares Bitcoin Trust ETF", "type": "ETF", "categoryId": "crypto", "categoryName": "Crypto 相關", "price": 56.80, "prevClose": 55.10, "changePct": 3.09, "change5dPct": 6.40, "dayHigh": 57.30, "dayLow": 55.20, "sma20": 53.90, "rsi14": 64.2, "atr14": 2.35, "volRatio": 1.38, "trend": "上升趨勢"},
        {"symbol": "COIN", "name": "Coinbase Global", "type": "Stock", "categoryId": "crypto", "categoryName": "Crypto 相關", "price": 298.60, "prevClose": 286.40, "changePct": 4.26, "change5dPct": 8.90, "dayHigh": 302.10, "dayLow": 287.20, "sma20": 278.40, "rsi14": 66.8, "atr14": 15.80, "volRatio": 1.54, "trend": "上升趨勢"},
        {"symbol": "MSTR", "name": "Strategy (MicroStrategy)", "type": "Stock", "categoryId": "crypto", "categoryName": "Crypto 相關", "price": 388.40, "prevClose": 374.10, "changePct": 3.82, "change5dPct": 7.10, "dayHigh": 394.00, "dayLow": 375.60, "sma20": 369.50, "rsi14": 63.1, "atr14": 24.50, "volRatio": 1.46, "trend": "上升趨勢"},
        {"symbol": "XLV", "name": "Health Care Select Sector SPDR", "type": "ETF", "categoryId": "healthcare", "categoryName": "醫療", "price": 146.30, "prevClose": 145.40, "changePct": 0.62, "change5dPct": 1.15, "dayHigh": 146.80, "dayLow": 145.10, "sma20": 144.80, "rsi14": 54.9, "atr14": 1.95, "volRatio": 1.01, "trend": "上升趨勢"},
        {"symbol": "LLY", "name": "Eli Lilly", "type": "Stock", "categoryId": "healthcare", "categoryName": "醫療", "price": 842.50, "prevClose": 826.40, "changePct": 1.95, "change5dPct": 3.60, "dayHigh": 845.90, "dayLow": 827.10, "sma20": 818.20, "rsi14": 59.8, "atr14": 21.40, "volRatio": 1.22, "trend": "上升趨勢"},
        {"symbol": "UNH", "name": "UnitedHealth Group", "type": "Stock", "categoryId": "healthcare", "categoryName": "醫療", "price": 568.20, "prevClose": 574.10, "changePct": -1.03, "change5dPct": -2.40, "dayHigh": 575.00, "dayLow": 566.30, "sma20": 578.40, "rsi14": 41.5, "atr14": 11.80, "volRatio": 1.18, "trend": "偏弱整理"},
        {"symbol": "XLF", "name": "Financial Select Sector SPDR", "type": "ETF", "categoryId": "sectors", "categoryName": "其他板塊", "price": 49.40, "prevClose": 49.15, "changePct": 0.51, "change5dPct": 0.90, "dayHigh": 49.65, "dayLow": 49.05, "sma20": 48.80, "rsi14": 56.2, "atr14": 0.65, "volRatio": 0.95, "trend": "上升趨勢"},
        {"symbol": "XLE", "name": "Energy Select Sector SPDR", "type": "ETF", "categoryId": "sectors", "categoryName": "其他板塊", "price": 89.20, "prevClose": 90.05, "changePct": -0.94, "change5dPct": -1.80, "dayHigh": 90.30, "dayLow": 88.90, "sma20": 90.40, "rsi14": 43.7, "atr14": 1.55, "volRatio": 1.04, "trend": "偏弱整理"},
        {"symbol": "XLI", "name": "Industrial Select Sector SPDR", "type": "ETF", "categoryId": "sectors", "categoryName": "其他板塊", "price": 138.75, "prevClose": 138.10, "changePct": 0.47, "change5dPct": 1.25, "dayHigh": 139.10, "dayLow": 137.80, "sma20": 137.20, "rsi14": 55.4, "atr14": 1.80, "volRatio": 0.97, "trend": "上升趨勢"},
    ]
    sample_news = [
        {"category": "Fed & 息率", "title": "市場觀望聯儲局後續減息節奏，10 年期美債息率於區間整固（範例資料）", "link": "https://finance.yahoo.com", "source": "Demo Feed", "published": hkt_str, "sentiment": "neutral", "urgent": True},
        {"category": "政治 & 外交", "title": "關注美國貿易關稅及半導體出口管制最新表態對板塊估值影響（範例資料）", "link": "https://finance.yahoo.com", "source": "Demo Feed", "published": hkt_str, "sentiment": "bearish", "urgent": False},
        {"category": "AI & 晶片", "title": "AI 數據中心資本開支持續擴張，半導體設備與 GPU 概念股領漲（範例資料）", "link": "https://finance.yahoo.com", "source": "Demo Feed", "published": hkt_str, "sentiment": "bullish", "urgent": False},
        {"category": "醫療保健", "title": "GLP-1 減重藥需求穩健，大型製藥龍頭獲機構維持偏多評級（範例資料）", "link": "https://finance.yahoo.com", "source": "Demo Feed", "published": hkt_str, "sentiment": "bullish", "urgent": False},
        {"category": "Crypto 相關", "title": "現貨比特幣 ETF 錄得淨流入，加密貨幣相關美股短線波幅擴大（範例資料）", "link": "https://finance.yahoo.com", "source": "Demo Feed", "published": hkt_str, "sentiment": "bullish", "urgent": False},
    ]
    alerts = detect_big_moves(sample_quotes, sample_news, {}, config.get("thresholds", {}))
    analysis = fallback_analysis(sample_quotes, sample_news, alerts)
    analysis["headline"] = "範例快照：GitHub Actions 啟動後將自動更新即時數據"
    analysis["riskWatch"] = "此為初始化範例資料（Seed Data）。當 repo 推上 GitHub 並加入 GEMINI_API_KEY 與 DISCORD_WEBHOOK_URL Secrets 後，執行 Workflow 即會自動抓數及啟用 Gemini AI 分析。"
    return {
        "updatedAtUtc": utc_str,
        "updatedAtHkt": hkt_str,
        "mode": "seed",
        "marketSession": session,
        "isSeedData": True,
        "quotes": sample_quotes,
        "news": sample_news,
        "alerts": alerts,
        "analysis": analysis,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="US Market Pulse fetcher & analyzer")
    parser.add_argument("--mode", choices=["auto", "check", "hourly", "daily"], default="auto")
    parser.add_argument("--force", action="store_true", help="Force full AI analysis & Discord report")
    parser.add_argument("--no-discord", action="store_true", help="Skip Discord webhook sending")
    parser.add_argument("--seed", action="store_true", help="Write sample seed data without external network calls")
    args = parser.parse_args()

    config = load_json(CONFIG_PATH, {"categories": [], "thresholds": {}})

    if args.seed:
        report = build_seed_report(config)
        save_json(LATEST_PATH, report)
        save_json(HISTORY_PATH, [{
            "updatedAtUtc": report["updatedAtUtc"],
            "updatedAtHkt": report["updatedAtHkt"],
            "mode": "seed",
            "sentiment": report["analysis"]["sentiment"],
            "sentimentLabel": report["analysis"]["sentimentLabel"],
            "headline": report["analysis"]["headline"],
            "summary": report["analysis"]["summary"],
            "spyChangePct": 0.72,
            "qqqChangePct": 1.10,
            "topSetup": report["analysis"]["shortTermSetups"][0]["symbol"] if report["analysis"]["shortTermSetups"] else "",
            "engine": report["analysis"]["engine"],
        }])
        save_json(STATE_PATH, {"lastPrices": {}, "lastFullUpdateUtc": "", "lastAlertUtc": ""})
        print("[info] Seed data written to data/latest.json and data/history.json")
        return 0

    utc_now = datetime.now(timezone.utc)
    utc_str, hkt_str = now_iso()
    session = get_us_market_session(utc_now)
    state = load_json(STATE_PATH, {"lastPrices": {}, "lastFullUpdateUtc": "", "lastAlertUtc": ""})

    print(f"[info] Fetching quotes & news (mode={args.mode}, session={session['status']})...")
    quotes = fetch_market_quotes(config)
    if not quotes:
        print("[error] No quotes fetched; aborting without overwriting latest.json.", file=sys.stderr)
        return 1
    news = fetch_news()
    prev_prices = state.get("lastPrices", {})
    thresholds = config.get("thresholds", {})
    alerts = detect_big_moves(quotes, news, prev_prices, thresholds)

    # Decide whether to run full analysis (Gemini) and/or Discord alert
    last_full_str = state.get("lastFullUpdateUtc", "")
    mins_since_full = 9999.0
    if last_full_str:
        try:
            last_full_dt = datetime.strptime(last_full_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            mins_since_full = (utc_now - last_full_dt).total_seconds() / 60.0
        except ValueError:
            pass

    last_alert_str = state.get("lastAlertUtc", "")
    mins_since_alert = 9999.0
    if last_alert_str:
        try:
            last_alert_dt = datetime.strptime(last_alert_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            mins_since_alert = (utc_now - last_alert_dt).total_seconds() / 60.0
        except ValueError:
            pass

    cooldown = float(thresholds.get("alertCooldownMinutes", 45))
    has_high_alert = any(a["severity"] == "high" for a in alerts)
    should_run_full = (
        args.force
        or args.mode in ("daily", "hourly")
        or mins_since_full >= 52
        or (has_high_alert and mins_since_alert >= cooldown)
    )

    if args.mode == "check" and not should_run_full:
        print(f"[info] No urgent big move & last full update was {mins_since_full:.1f}m ago. Updating prices only.")
        existing = load_json(LATEST_PATH, {})
        existing["updatedAtUtc"] = utc_str
        existing["updatedAtHkt"] = hkt_str
        existing["marketSession"] = session
        existing["quotes"] = quotes
        existing["news"] = news
        existing["alerts"] = alerts
        save_json(LATEST_PATH, existing)
        state["lastPrices"] = {q["symbol"]: q["price"] for q in quotes}
        save_json(STATE_PATH, state)
        return 0

    print("[info] Running AI analysis...")
    analysis = call_gemini_analysis(quotes, news, alerts, session) or fallback_analysis(quotes, news, alerts)

    dashboard_url = os.environ.get("DASHBOARD_URL", "").strip()
    report = {
        "updatedAtUtc": utc_str,
        "updatedAtHkt": hkt_str,
        "mode": args.mode,
        "marketSession": session,
        "isSeedData": False,
        "dashboardUrl": dashboard_url,
        "quotes": quotes,
        "news": news,
        "alerts": alerts,
        "analysis": analysis,
    }
    save_json(LATEST_PATH, report)

    by_sym = {q["symbol"]: q for q in quotes}
    history = load_json(HISTORY_PATH, [])
    history.insert(0, {
        "updatedAtUtc": utc_str,
        "updatedAtHkt": hkt_str,
        "mode": args.mode,
        "sentiment": analysis.get("sentiment", "neutral"),
        "sentimentLabel": analysis.get("sentimentLabel", "中性"),
        "headline": analysis.get("headline", ""),
        "summary": analysis.get("summary", ""),
        "spyChangePct": by_sym.get("SPY", {}).get("changePct", 0.0),
        "qqqChangePct": by_sym.get("QQQ", {}).get("changePct", 0.0),
        "topSetup": analysis["shortTermSetups"][0]["symbol"] if analysis.get("shortTermSetups") else "",
        "engine": analysis.get("engine", "rule-based"),
    })
    save_json(HISTORY_PATH, history[:60])

    state["lastPrices"] = {q["symbol"]: q["price"] for q in quotes}
    state["lastFullUpdateUtc"] = utc_str

    if not args.no_discord:
        is_urgent_push = (args.mode == "check" and has_high_alert)
        if args.mode in ("daily", "hourly") or args.force or (is_urgent_push and mins_since_alert >= cooldown):
            sent = send_discord(report, is_alert=is_urgent_push)
            if sent and is_urgent_push:
                state["lastAlertUtc"] = utc_str

    save_json(STATE_PATH, state)
    print(f"[info] Done! Engine={analysis.get('engine')} ({analysis.get('model')}), setups={len(analysis.get('shortTermSetups', []))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
