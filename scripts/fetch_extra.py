"""個股頁「基本」分頁用的資料。

用法：
  python scripts/fetch_extra.py daily        公司基本資料＋重大訊息（證交所、櫃買中心開放資料，每次執行都跑）
  FINMIND_TOKEN=… python scripts/fetch_extra.py fin   季報（FinMind，分批輪流更新）

輸出：
  data/company.json         {代號: [董事長, 總部, 成立年, 網址, 已發行股數]}
  data/mops/<代號>.json      {"u": 更新日, "a": [[日期, 時間, 主旨, 類別, 說明], …]}，新的在前
  data/fin/<代號>.json       {"u": 檢查日, "v": 2,
                              "q": [[季底日, 營收, 毛利, 營業利益, 業外, 稅前, 所得稅, 稅後, EPS, 應收帳款, 存貨, 累計營業現金流,
                                     歸屬母公司淨利, 總資產, 權益總計, 歸屬母公司權益, 流動資產, 流動負債, 累計資本支出], …],
                              "dv": [[所屬年度, 現金股利, 股票股利, 發放次數], …]}
                             2016 年起；金額單位千元；營業現金流與資本支出為當年度累計（財報原樣），資本支出記正數
                             股利的所屬年度是盈餘年度（例如 114 年度盈餘在 2026 年發放，記為 2025）
                              "w": [[週最後交易日, 開, 高, 低, 收, 量(張)], …] 近 5 年週 K
                              "m": [[年月, 開, 高, 低, 收, 量(張)], …] 2016 年起月 K（技術分頁的長週期與本益比河流圖用）
開放資料的重大訊息只提供最近一個營業日，所以每天累積，不回補過去。
"""
import datetime as dt
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, QuotaExceeded, get, save, topic_codes  # noqa: E402
from fetch_market import OT, TW, fetch, num, roc  # noqa: E402

FIN_MIN = int(os.environ.get("FIN_MIN", "40"))  # 每次最多跑幾分鐘，避免超過排程時限
FIN_LITE = os.environ.get("FIN_LITE") == "1"  # 快速補：缺季報的股票先只抓損益表（每檔 1 次請求），之後再完整補
FIN_N = int(os.environ.get("FIN_N", "115"))  # 每次幾檔（每檔 5 次請求，FinMind 免費額度每小時 600 次）
MOPS_KEEP = 40
CAT_RULES = [
    ("澄清回應", r"澄清|媒體報導|報導|回應|說明.*新聞"),
    ("財務數據", r"營收|財務報告|財報|自結|盈餘|股利|配息|除息|除權|每股|損益|背書保證|資金貸與|財務預測"),
    ("重大事件", r"取得|處分|建廠|擴廠|廠房|投資|合併|收購|分割|訴訟|契約|簽訂|增資|減資|私募|公司債|設備|停工|災|罰|更名"),
    ("公司治理", r"董事|股東|法說|說明會|經理人|會計師|稽核|章程|審計委員|薪資報酬|發言人|庫藏股|主管"),
]


def cat_of(subject):
    for name, pat in CAT_RULES:
        if re.search(pat, subject):
            return name
    return "重大事件"


def hhmm(t):
    t = str(t).strip().zfill(6)
    return f"{t[:2]}:{t[2:4]}"


def daily():
    os.makedirs(os.path.join(ROOT, "data", "mops"), exist_ok=True)
    # 1) 公司基本資料
    comp = {}
    for d in fetch(f"{TW}/opendata/t187ap03_L"):
        y = str(d.get("成立日期", "")).strip()
        comp[d["公司代號"].strip()] = [d.get("董事長", "").strip(), d.get("住址", "").strip(), y[:4] if len(y) == 8 else "",
                                    d.get("網址", "").strip(), int(num(d.get("已發行普通股數或TDR原股發行股數")) or 0)]
    for d in fetch(f"{OT}/mopsfin_t187ap03_O"):
        y = str(d.get("DateOfIncorporation", "")).strip()
        comp[d["SecuritiesCompanyCode"].strip()] = [d.get("Chairman", "").strip(), d.get("Address", "").strip(), y[:4] if len(y) == 8 else "",
                                                 d.get("WebAddress", "").strip(), int(num(d.get("IssueShares")) or 0)]
    save(os.path.join(ROOT, "data", "company.json"), comp)

    # 2) 重大訊息：累積到每檔的檔案
    rows = []
    for d in fetch(f"{TW}/opendata/t187ap04_L"):
        rows.append((d["公司代號"].strip(), d.get("發言日期"), d.get("發言時間"), d.get("主旨 ") or d.get("主旨") or "", d.get("說明", "")))
    for d in fetch(f"{OT}/mopsfin_t187ap04_O"):
        rows.append((d["SecuritiesCompanyCode"].strip(), d.get("發言日期"), d.get("發言時間"), d.get("主旨", ""), d.get("說明", "")))
    by = {}
    for code, day, tm, subj, body in rows:
        day = roc(day)
        if not day:
            continue
        subj = re.sub(r"\s+", " ", str(subj)).strip()
        body = re.sub(r"[ \t]*\r?\n", "\n", str(body)).strip()
        by.setdefault(code, []).append([day, hhmm(tm), subj, cat_of(subj), body])
    today = dt.date.today().isoformat()
    cut = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    for code, new in by.items():
        p = os.path.join(ROOT, "data", "mops", f"{code}.json")
        old = json.load(open(p, encoding="utf-8"))["a"] if os.path.exists(p) else []
        seen, out = set(), []
        for a in sorted(new + old, key=lambda a: (a[0], a[1]), reverse=True):
            key = (a[0], a[1], a[2])
            if key in seen or a[0] < cut:
                continue
            seen.add(key)
            out.append(a)
        save(p, {"u": today, "a": out[:MOPS_KEEP]})
    print(f"公司基本資料 {len(comp)} 家；重大訊息 {len(rows)} 則（{len(by)} 家）")


FIN_V = 3
FIN_START = "2016-01-01"


def fin_one(code, start, lite=False, have=None):
    # have：快速補留下的季報列（已有損益表），完整補時不再重抓損益表，省一次請求
    inc = [] if have else get("TaiwanStockFinancialStatements", code, start)
    if inc is None:
        return None
    if lite:
        bal = cf = dv = px = []
    else:
        bal = get("TaiwanStockBalanceSheet", code, start) or []
        cf = get("TaiwanStockCashFlowsStatement", code, start) or []
        dv = get("TaiwanStockDividend", code, start) or []
        px = get("TaiwanStockPrice", code, start) or []
    q = {r[0]: list(r) for r in (have or [])}
    for rows, keys in ((inc, {"Revenue": 1, "GrossProfit": 2, "OperatingIncome": 3, "TotalNonoperatingIncomeAndExpense": 4,
                              "PreTaxIncome": 5, "TAX": 6, "IncomeAfterTaxes": 7, "EPS": 8,
                              "EquityAttributableToOwnersOfParent": 12}),
                       (bal, {"AccountsReceivableNet": 9, "Inventories": 10, "TotalAssets": 13, "Equity": 14,
                              "EquityAttributableToOwnersOfParent": 15, "CurrentAssets": 16, "CurrentLiabilities": 17}),
                       (cf, {"CashFlowsFromOperatingActivities": 11, "PropertyAndPlantAndEquipment": 18})):
        for r in rows:
            i = keys.get(r["type"])
            if i is None:
                continue
            row = q.setdefault(r["date"], [r["date"]] + [None] * 18)
            v = r["value"]
            row[i] = round(v, 2) if i == 8 else abs(round(v / 1000)) if i == 18 else round(v / 1000)
    return [q[k] for k in sorted(q)], dividends(dv), *long_bars(px)


def long_bars(rows):
    """日 K 合成週 K（近 5 年）與月 K（全部）。"""
    w, m = {}, {}
    cut = (dt.date.today() - dt.timedelta(days=5 * 366)).isoformat()
    for r in sorted(rows, key=lambda r: r["date"]):
        c = r.get("close")
        if not c:
            continue
        d = r["date"]
        o, h, l, v = r.get("open") or c, r.get("max") or c, r.get("min") or c, round((r.get("Trading_Volume") or 0) / 1000)
        y, wk, _ = dt.date.fromisoformat(d).isocalendar()
        for bag, key, keep in ((w, (y, wk), d >= cut), (m, d[:7], True)):
            if not keep:
                continue
            b = bag.get(key)
            if b is None:
                bag[key] = [d, o, h, l, c, v]
            else:
                b[0], b[2], b[3], b[4], b[5] = d, max(b[2], h), min(b[3], l), c, b[5] + v
    mm = [[k] + b[1:] for k, b in sorted(m.items())]
    return [w[k] for k in sorted(w)], mm


def dividends(rows):
    by = {}
    for r in rows:
        m = re.match(r"(\d+)年", str(r.get("year", "")))
        if not m:
            continue
        cash = (r.get("CashEarningsDistribution") or 0) + (r.get("CashStatutorySurplus") or 0)
        stock = (r.get("StockEarningsDistribution") or 0) + (r.get("StockStatutorySurplus") or 0)
        if cash <= 0 and stock <= 0:
            continue
        y = int(m.group(1)) + 1911
        a = by.setdefault(y, [y, 0.0, 0.0, 0])
        a[1] += cash
        a[2] += stock
        a[3] += 1
    return [[y, round(c, 4), round(s, 4), n] for y, c, s, n in (by[k] for k in sorted(by))]


def stale_days(today):
    # 財報公布期（3–5、8、11 月）每 5 天重抓一次，其他時間 30 天
    return 5 if today.month in (3, 4, 5, 8, 11) else 30


def fin():
    d = os.path.join(ROOT, "data", "fin")
    os.makedirs(d, exist_ok=True)
    uni = json.load(open(os.path.join(ROOT, "data", "universe.json"), encoding="utf-8"))["s"]
    codes = [c for c, _, _, ind in uni if ind != "ETF" and not c.startswith("00")]
    today = dt.date.today()
    lim = stale_days(today)
    need, stale = [], []
    for c in codes:
        p = os.path.join(d, f"{c}.json")
        if not os.path.exists(p):
            need.append(c)
            continue
        j = json.load(open(p, encoding="utf-8"))
        if j.get("v") != FIN_V:
            need.append(c)
            continue
        u = j.get("u", "2000-01-01")
        age = 9999 if j.get("lite") else (today - dt.date.fromisoformat(u)).days  # 快速補的檔案優先完整重抓
        if age >= lim:
            stale.append((age, c))
    pri = set(topic_codes())  # 題材股先補
    need.sort(key=lambda c: c not in pri)
    if FIN_LITE:
        todo = need
    elif os.environ.get("FIN_ONLY_LITE") == "1":
        # 只有損益表的檔案依近 20 日成交值由大到小補，常看的股票先完整
        def amt(c):
            try:
                k = json.load(open(os.path.join(ROOT, "data", "stock", f"{c}.json"), encoding="utf-8"))["d"][-20:]
                return sum(x[3] * x[4] for x in k)
            except Exception:
                return 0
        todo = need + sorted((c for a, c in stale if a == 9999), key=lambda c: -amt(c))
    else:
        todo = need + [c for _, c in sorted(stale, reverse=True)]
    todo = todo[:FIN_N]
    print(f"季報：缺 {len(need)} 檔、需更新 {len(stale)} 檔，這次處理 {len(todo)} 檔")
    ok = 0
    t0 = time.time()
    try:
        for i, c in enumerate(todo, 1):
            if time.time() - t0 > FIN_MIN * 60:
                print(f"已跑 {FIN_MIN} 分鐘，先停在這裡，下次繼續")
                break
            have = None
            if not FIN_LITE:
                p = os.path.join(d, f"{c}.json")
                if os.path.exists(p):
                    j0 = json.load(open(p, encoding="utf-8"))
                    if j0.get("lite") and j0.get("q"):
                        have = j0["q"]
            r = fin_one(c, FIN_START, FIN_LITE, have)
            if r is None:
                continue
            o = {"u": today.isoformat(), "v": FIN_V, "q": r[0], "dv": r[1], "w": r[2], "m": r[3]}
            if FIN_LITE:
                o["lite"] = 1
            save(os.path.join(d, f"{c}.json"), o)
            ok += 1
            if i % 40 == 0:
                print(f"  {i}/{len(todo)}")
    except QuotaExceeded as e:
        print(f"::warning::FinMind 額度用完（{e}），這次完成 {ok} 檔，下次繼續")
    print(f"季報完成 {ok} 檔，目前共 {len(glob.glob(os.path.join(d, '*.json')))} 檔")
    if os.environ.get("FIN_LEFT"):  # 補季報流程用：還缺幾檔
        def lacking(c):
            p = os.path.join(d, f"{c}.json")
            if not os.path.exists(p):
                return True
            return not FIN_LITE and bool(json.load(open(p, encoding="utf-8")).get("lite"))
        left = len([c for c in codes if lacking(c)])
        open(os.environ["FIN_LEFT"], "w").write(str(left))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "daily"
    (fin if mode == "fin" else daily)()
