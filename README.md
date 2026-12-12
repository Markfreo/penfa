# 噴發漲漲不停

台股題材研究網站：先看今日最強題材，再點進上中下游產業鏈，最後追到個股的角色、查證說明、K 線與月營收。

- 題材資料：15 個題材、125 家公司，2026-12-08 依公開新聞、法說會與月營收報導查證。
- 收盤價與月營收：每個交易日台灣時間 15:23 由 GitHub Actions 從 [FinMind](https://finmindtrade.com/) 自動抓取，存在 `data/`。
- 還沒有資料時，網站會自動改用示範數據。

僅供研究參考，不構成投資建議。

## 檔案

| 路徑 | 用途 |
|---|---|
| `index.html` | 整個網站（題材名單寫在裡面的 `THEMES`） |
| `scripts/fetch_data.py` | 從 FinMind 抓日 K 與月營收 |
| `.github/workflows/update-data.yml` | 每個交易日收盤後自動執行抓資料 |
| `scripts/fetch_daily_pick.py` | 每日焦點題材：程式篩 3 個題材、各 3 家公司，Claude 對照新聞挑 1 個並寫解析（平日 19:07、21:17 執行） |
| `scripts/fetch_market_totals.py` | 全市場（上市）三大法人買賣金額與信用交易統計，保留一年，給焦點頁「市場數據」的三大法人、資券變化卡片與走勢圖（跟籌碼一起跑，輸出 `data/market.json`） |
| `scripts/fetch_us.py` | 美股題材成分股（清單在 `data/us_topics.txt`）一年日 K，來源 Yahoo Finance，給題材排行、產業地圖的「美股」切換與美股個股頁（每個交易日台北時間 06:13 跑，輸出 `data/us/`、`data/us_summary.json`、`data/us_topics.json`） |
| `scripts/fetch_us_fin.py` | 美股財報（美國證管會 SEC XBRL，2016 年起每季）＋長期週、月 K，格式同台股 `data/fin/`；輸出 `data/usfin/`、`data/usfin_sum.json`。SEC 要求附聯絡方式，從 GitHub 密鑰 `SEC_UA` 讀取，每天輪流更新 120 檔 |
| `scripts/fetch_us_news.py` | 美股個股新聞（Google 新聞 RSS，繁中），輸出 `data/usnews/`，依最久沒更新輪流抓 |
| `data/daily.json` | 每日焦點題材，保留最近 30 個交易日 |
| `data/summary.json` | 每家公司最新兩天的收盤資料 |
| `data/stock/<代號>.json` | 每家公司約一年的日 K 與三年月營收 |

## 設定

1. Settings → Secrets and variables → Actions → 新增 `FINMIND_TOKEN`。
2. Settings → Pages → Source 選 `Deploy from a branch`，Branch 選 `main`、資料夾 `/ (root)`。
3. Actions → 「每日更新收盤資料」→ Run workflow，手動跑第一次。
