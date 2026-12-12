"""美股財務（SEC 財報）＋長期週 K、月 K，格式跟台股 data/fin/<代號>.json 一樣，給美股個股頁的基本、財務、技術分頁用。

用法：SEC_UA="名稱 聯絡Email" python scripts/fetch_us_fin.py [--max 120]（或環境變數 US_FIN_MAX）
  SEC 規定要附聯絡方式；GitHub Actions 從密鑰 SEC_UA 讀，不寫在程式裡。
輸出 data/usfin/<代號>.json（另寫 data/usfin_sum.json 給同題材比較用）：
  {"u": 檢查日, "v": 1, "cur": "USD",
   "q": [[季底日, 營收, 毛利, 營業利益, 業外, 稅前, 所得稅, 稅後, EPS, 應收帳款, 存貨, 累計營業現金流,
          歸屬母公司淨利, 總資產, 權益總計, 歸屬母公司權益, 流動資產, 流動負債, 累計資本支出], …]   金額單位千美元，2016 年起；季底日換成最近的日曆季底
          （營業現金流、資本支出跟台股一樣是「當年度累計」：按季底所在的日曆年累計）
   "dv": [[年度, 每股現金股利, 0, 次數], …], "sh": 流通股數,
   "w": [[週, 開, 高, 低, 收, 量(股)], …] 近 5 年, "m": [[年-月, 開, 高, 低, 收, 量], …] 2016 年起}
每次最多更新 --max 檔（沒有檔案的優先，其次最久沒更新的），SEC 每秒最多 10 次，這裡每檔間隔 0.3 秒。
沒有在 SEC 申報 10-Q 的外國公司（ADR 等）只更新週 K、月 K。
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "data")
OUT = os.path.join(D, "usfin")
SEC_UA = os.environ.get("SEC_UA", "").strip()
START = "2016-01-01"


def get(url, ua, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Encoding": "identity"})
            return json.load(urllib.request.urlopen(req, timeout=40))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3 + i * 5)
        except Exception:
            time.sleep(3 + i * 5)
    return None


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def facts_of(g, names, unit="USD"):
    """依優先順序合併多個科目（公司換科目名稱時接得起來），同一期間取順位最前、最後申報的那筆。"""
    best = {}
    for n in names:
        u = (g.get(n) or {}).get("units", {}).get(unit) or []
        mine = {}
        for x in u:
            if x.get("form", "").startswith(("10-Q", "10-K")):
                k = (x.get("start"), x["end"])
                if k not in mine or x.get("filed", "") >= mine[k].get("filed", ""):
                    mine[k] = x
        for k, x in mine.items():
            best.setdefault(k, x)
    return list(best.values())


def quarter_flow(entries, ends):
    """期間型科目（營收、淨利…）換算成每季單季值：有單季就用，沒有就用年初至今相減。"""
    by = {}
    for x in entries:
        if x.get("start"):
            by[(x["start"], x["end"])] = x["val"]
    out = {}
    for e in ends:
        cand = [(s, v) for (s, en), v in by.items() if en == e]
        q = [v for s, v in cand if 75 <= days(s, e) <= 105]
        if q:
            out[e] = q[0]
            continue
        for s, v in sorted(cand, key=lambda t: t[0]):
            if days(s, e) < 105:
                continue
            prev = [(en, pv) for (ss, en), pv in by.items() if ss == s and en < e and 75 <= days(en, e) <= 105]
            if prev:
                out[e] = v - prev[0][1]
                break
    return out


def cal_q(e):
    """財報季底日換成最近的日曆季底（例如 NVDA 10-25 → 09-30、AAPL 12-27 → 12-31），網頁才標得出第幾季。"""
    d = dt.date.fromisoformat(e)
    c = []
    for y in (d.year - 1, d.year, d.year + 1):
        for m, dd in ((3, 31), (6, 30), (9, 30), (12, 31)):
            c.append(dt.date(y, m, dd))
    return min(c, key=lambda x: abs((x - d).days)).isoformat()


def summary():
    """美股個股頁比較同題材用：{代號: [近四季 EPS, 最新季營收年增 %, 季別, 母公司權益(千美元), 去年每股股利, 流通股數]}"""
    out = {}
    for f in sorted(os.listdir(OUT)):
        if not f.endswith(".json"):
            continue
        try:
            j = json.load(open(os.path.join(OUT, f)))
        except Exception:
            continue
        q = j.get("q") or []
        eps4 = yoy = lab = eq = None
        if q:
            L = q[-1]
            lab = f"{L[0][:4]}Q{(int(L[0][5:7]) + 2) // 3}"
            l4 = q[-4:]
            if len(l4) == 4 and all(r[8] is not None for r in l4) and days(l4[0][0], l4[3][0]) <= 290:
                eps4 = round(sum(r[8] for r in l4), 2)
            P = next((r for r in q if r[0] == f"{int(L[0][:4]) - 1}{L[0][4:]}"), None)
            if P and P[1] and L[1] is not None and P[1] > 0:
                yoy = round((L[1] / P[1] - 1) * 100, 1)
            eq = L[15] if L[15] is not None else L[14]
        dv = [x for x in j.get("dv") or [] if x[3] >= 4]
        dps = dv[-1][1] if dv and dv[-1][0] >= dt.date.today().year - 1 else None
        out[f[:-5]] = [eps4, yoy, lab, eq, dps, j.get("sh")]
    json.dump(out, open(os.path.join(D, "usfin_sum.json"), "w"), separators=(",", ":"))


def instant(entries):
    return {x["end"]: x["val"] for x in sorted(entries, key=lambda x: x.get("filed", "")) if not x.get("start")}


def build_q(g):
    F = lambda *n: facts_of(g, n)
    rev = F("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax", "RevenuesNetOfInterestExpense", "InterestAndDividendIncomeOperating")
    ni = F("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic")
    # 季底日：營收或淨利的單季／累計期間結束日
    ends = sorted({x["end"] for x in rev + ni if x.get("start") and x["end"] >= START and days(x["start"], x["end"]) <= 380})
    if not ends:
        return []
    # 只留像季底的日期（相鄰至少 70 天）
    E = []
    for e in ends:
        if not E or days(E[-1], e) >= 70:
            E.append(e)
        else:
            E[-1] = e
    qf = lambda ents: quarter_flow(ents, E)
    R = qf(rev)
    cost = qf(F("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"))
    GP = qf(F("GrossProfit"))
    OP = qf(F("OperatingIncomeLoss"))
    PT = qf(F("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
              "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
              "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic"))
    TX = qf(F("IncomeTaxExpenseBenefit"))
    NIall = qf(F("ProfitLoss", "NetIncomeLoss"))
    NIp = qf(ni)
    EPS = quarter_flow(facts_of(g, ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "EarningsPerShareBasic"], "USD/shares"), E)
    OCF = qf(F("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"))
    CPX = qf(F("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"))
    I = lambda *n: instant(F(*n))
    AR, INV, TA = I("AccountsReceivableNetCurrent", "ReceivablesNetCurrent"), I("InventoryNet"), I("Assets")
    EQT = I("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity")
    EQP, CA, CL = I("StockholdersEquity"), I("AssetsCurrent"), I("LiabilitiesCurrent")
    k = lambda v: None if v is None else round(v / 1000)
    rows, cum, used = [], {}, set()
    for e in E:
        ce = cal_q(e)
        if ce in used:
            rows = [r for r in rows if r[0] != ce]
        used.add(ce)
        r = R.get(e)
        if r is None and NIp.get(e) is None:
            continue
        gp = GP.get(e)
        if gp is None and r is not None and cost.get(e) is not None:
            gp = r - cost[e]
        op, pt = OP.get(e), PT.get(e)
        y = ce[:4]
        c = cum.setdefault(y, [0, 0, False, False])
        if OCF.get(e) is not None:
            c[0] += OCF[e]; c[2] = True
        if CPX.get(e) is not None:
            c[1] += CPX[e]; c[3] = True
        eps = EPS.get(e)
        rows.append([ce, k(r), k(gp), k(op), k(pt - op) if pt is not None and op is not None else None, k(pt), k(TX.get(e)),
                     k(NIall.get(e) if NIall.get(e) is not None else NIp.get(e)), round(eps, 2) if eps is not None else None,
                     k(AR.get(e)), k(INV.get(e)), k(c[0]) if c[2] else None, k(NIp.get(e)), k(TA.get(e)), k(EQT.get(e)),
                     k(EQP.get(e)), k(CA.get(e)), k(CL.get(e)), k(abs(c[1])) if c[3] else None])
    return rows


def dividends(g):
    ents = facts_of(g, ["CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"], "USD/shares")
    yr = {}
    for x in ents:
        if not x.get("start"):
            continue
        n = days(x["start"], x["end"])
        y = int(x["end"][:4])
        if 340 <= n <= 380:
            yr[("A", y)] = x["val"]
        elif 75 <= n <= 105:
            a = yr.setdefault(("Q", y), [0.0, 0])
            a[0] += x["val"]; a[1] += 1
    out = {}
    for (t, y), v in yr.items():
        if t == "Q":
            out.setdefault(y, [y, round(v[0], 4), 0.0, v[1]])
    for (t, y), v in yr.items():
        if t == "A" and (y not in out or out[y][3] < 4):
            out[y] = [y, round(v, 4), 0.0, 4]
    return [out[y] for y in sorted(out) if y >= 2015]


def bars(tk, rng, iv, key):
    q = urllib.parse.quote(tk)
    j = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?range={rng}&interval={iv}", "Mozilla/5.0")
    try:
        r = j["chart"]["result"][0]
        off = r["meta"].get("gmtoffset", 0)
        qt = r["indicators"]["quote"][0]
        out = {}
        for i, t in enumerate(r.get("timestamp") or []):
            c = qt["close"][i]
            if c is None:
                continue
            o = qt["open"][i] if qt["open"][i] is not None else c
            d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).strftime("%Y-%m-%d")
            out[key(d)] = [key(d), round(o, 2), round(max(qt["high"][i] or c, o, c), 2), round(min(qt["low"][i] or c, o, c), 2), round(c, 2), int(qt["volume"][i] or 0)]
        return [out[x] for x in sorted(out)]
    except Exception:
        return []


def main():
    mx = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else int(os.environ.get("US_FIN_MAX", "120"))
    tks = sorted(json.load(open(os.path.join(D, "us_topics.json"), encoding="utf-8"))["n"])
    os.makedirs(OUT, exist_ok=True)
    cik = {}
    if SEC_UA:
        m = get("https://www.sec.gov/files/company_tickers.json", SEC_UA) or {}
        cik = {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in m.values()}
    else:
        print("沒有 SEC_UA，只更新週 K、月 K")
    age = {}
    for tk in tks:
        p = os.path.join(OUT, tk + ".json")
        age[tk] = json.load(open(p)).get("u", "") if os.path.exists(p) else ""
    todo = sorted(tks, key=lambda t: age[t])[:mx]
    if "--only" in sys.argv:
        todo = sys.argv[sys.argv.index("--only") + 1].split(",")
    today = dt.date.today().isoformat()
    n_ok = n_fin = 0
    for tk in todo:
        p = os.path.join(OUT, tk + ".json")
        old = json.load(open(p)) if os.path.exists(p) else {}
        o = {"u": today, "v": 1, "cur": "USD", "q": old.get("q", []), "dv": old.get("dv", []), "sh": old.get("sh")}
        c = cik.get(tk.replace(".", "-")) or cik.get(tk.split(".")[0])
        if c:
            j = get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c}.json", SEC_UA)
            time.sleep(0.3)
            if j and "us-gaap" in j.get("facts", {}):
                g = j["facts"]["us-gaap"]
                q = build_q(g)
                if q:
                    o["q"], o["dv"] = q, dividends(g)
                    n_fin += 1
                sh = (j["facts"].get("dei", {}).get("EntityCommonStockSharesOutstanding") or {}).get("units", {}).get("shares")
                if sh:
                    o["sh"] = sorted(sh, key=lambda x: x["end"])[-1]["val"]
        o["w"] = bars(tk, "5y", "1wk", lambda d: d) or old.get("w", [])
        o["m"] = bars(tk, "10y", "1mo", lambda d: d[:7]) or old.get("m", [])
        o["m"] = [x for x in o["m"] if x[0] >= START[:7]]
        json.dump(o, open(p, "w"), separators=(",", ":"))
        n_ok += 1
    summary()
    print(f"美股財務：更新 {n_ok} 檔，其中有 SEC 季報 {n_fin} 檔")


if __name__ == "__main__":
    main()
