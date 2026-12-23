# US Market Pulse

自動化美股與 ETF 監察面板：**GitHub Pages**（前端儀表板）+ **GitHub Actions**（定時抓數與分析）+ **Gemini API**（AI 市況解讀）+ **Discord Webhook**（即時異動與每日報告推播）。

## 功能特色

- **多板塊監察清單**（可喺 `config/watchlist.json` 自由加減）：
  - 大市與宏觀 ETF：`SPY`, `QQQ`, `DIA`, `IWM`, `TLT`, `GLD`, `^VIX`
  - Mag 7：`AAPL`, `MSFT`, `NVDA`, `AMZN`, `GOOGL`, `META`, `TSLA`
  - AI / 半導體晶片：`SMH`, `SOXX`, `AMD`, `AVGO`, `TSM`, `MU`
  - Crypto 相關：`IBIT`, `COIN`, `MSTR`, `MARA`
  - 醫療保健：`XLV`, `LLY`, `UNH`, `NVO`, `ISRG`, `ABBV`
  - 其他板塊輪動：`XLF`, `XLE`, `XLI`, `XLK`, `XLC`, `XLP`
- **智能排程（`.github/workflows/market-pulse.yml`）**：
  - 美股開市時段每 15 分鐘輕量檢查異動，**遇大波動即刻觸發 Gemini AI 分析 + Discord 警報**
  - 常規每小時更新
  - 每日盤前簡報與收市後總結報告（含 Summary、短炒入手價 / Top Profit 止賺位 / 止蝕位 / 風險提示）
- **雙引擎分析**：
  - 已設定 `GEMINI_API_KEY` 時自動用 Gemini（預設 `gemini-3.5-flash-lite`）生成結構化繁體中文分析
  - 未設定 Key 或臨時超額時自動降級至量化規則版（SMA20 / RSI14 / ATR14）

## 設定步驟（推上 GitHub 後做一次就搞掂）

### 1. 開啟 GitHub Pages
1. 打開 Repo → **Settings** → **Pages**
2. **Source** 揀 `Deploy from a branch`，Branch 揀 `main` / `/ (root)`，撳 **Save**。
3. 等約 1 分鐘就會有你嘅專屬網址：`https://<你的用戶名>.github.io/us-market-pulse/`

### 2. 加入 GitHub Secrets（安全存放 Key，唔會公開）
打開 Repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**：

| Secret 名稱 | 用途 | 必填 |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | 啟用 Gemini AI 深度分析（Google AI Studio 申請） | 建議 |
| `DISCORD_WEBHOOK_URL` | 預設 Discord 推播頻道 Webhook URL | 建議 |
| `DISCORD_ALERT_WEBHOOK_URL` | （可選）分開推播「即時異動警報」去 `#urgent-alerts` | 可選 |
| `DISCORD_DAILY_WEBHOOK_URL` | （可選）分開推播「每日報告」去 `#daily-summary` | 可選 |

*(可選)* 想轉 Gemini 模型可以喺 **Variables** 分頁加 `GEMINI_MODEL`（例如 `gemini-3.5-flash-lite`）。

### 3. 測試第一次執行
1. 打開 Repo → **Actions** → 揀 **US Market Pulse** → 撳 **Run workflow**（揀 `daily` + `force: true`）。
2. 跑完之後，你的 Discord 就會收到第一份分析卡片，網頁亦會自動更新為最新即時數據！

## 本地測試

```bash
pip install -r scripts/requirements.txt
# 產生範例數據（無需連網）
python scripts/fetch_and_analyze.py --seed
# 預覽靜態網頁
python -m http.server 8000
```

> **免責聲明**：本專案之數據與 AI 分析僅供參考與研究用途，並不構成任何投資建議。
