"""全市場（上市、上櫃、ETF）每日資料：用證交所、櫃買中心的免費開放資料一次抓全部。

用法：FINMIND_TOKEN=你的token python scripts/fetch_market.py
1. 從證交所、櫃買中心開放資料抓：公司基本資料（產業別）、當日行情、本益比、最新月營收。
   → 寫 data/universe.json（代號、名稱、市場、類股），並更新 data/summary.json。
2. 用 FinMind 補歷史 K 線與月營收：沒有歷史檔的先補，再輪流更新超過 30 天沒更新的，
   每次最多 BACKFILL 檔（預設 240，每檔 2 次請求，不超過 FinMind 免費額度每小時 600 次）。
題材與概念股的 307 檔由 fetch_data.py 用 FinMind 每天完整更新，這裡不覆蓋它們。
"""
import csv
import datetime as dt
import io
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import (ROOT, PRICE_START, REV_START, QuotaExceeded, bars, codes_from_index,  # noqa: E402
                        get, last2, metrics, pct, save, topic_codes)

TW = "https://openapi.twse.com.tw/v1"
OT = "https://www.tpex.org.tw/openapi/v1"
BACKFILL = int(os.environ.get("BACKFILL", "240"))
REFRESH_DAYS = 30
# 開放資料只給產業代碼時的備用對照
IND = {"01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維", "05": "電機機械", "06": "電器電纜",
       "08": "玻璃陶瓷", "09": "造紙工業", "10": "鋼鐵工業", "11": "橡膠工業", "12": "汽車工業", "14": "建材營造",
       "15": "航運業", "16": "觀光餐旅", "17": "金融保險業", "18": "貿易百貨", "19": "綜合", "20": "其他",
       "21": "化學工業", "22": "生技醫療業", "23": "油電燃氣業", "24": "半導體業", "25": "電腦及週邊設備業",
       "26": "光電業", "27": "通信網路業", "28": "電子零組件業", "29": "電子通路業", "30": "資訊服務業",
       "31": "其他電子業", "32": "文化創意業", "33": "農業科技", "34": "電子商務", "35": "綠能環保",
       "36": "數位雲端", "37": "運動休閒", "38": "居家生活", "80": "管理股票", "91": "存託憑證"}


def fetch(url):
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (penfa data bot)", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except Exception as e:
            last = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{url} 讀取失敗：{last}")


def twse_day():
    """上市當日行情：開放資料 API 常常要到隔天才更新，證交所網站的同一份資料當天下午就有，兩邊取日期新的。"""
    api = []
    try:
        api = fetch(f"{TW}/exchangeReport/STOCK_DAY_ALL")
    except RuntimeError as e:
        print(f"::warning::{e}")
    web = []
    try:
        req = urllib.request.Request("https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data",
                                     headers={"User-Agent": "Mozilla/5.0 (penfa data bot)"})
        with urllib.request.urlopen(req, timeout=90) as r:
            rows = list(csv.reader(io.StringIO(r.read().decode("utf-8-sig"))))
        head = rows[0]
        if head[:2] == ["日期", "證券代號"]:
            keys = ["Date", "Code", "Name", "TradeVolume", "TradeValue", "OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice", "Change", "Transaction"]
            web = [dict(zip(keys, x)) for x in rows[1:] if len(x) >= 11]
    except Exception as e:  # noqa: BLE001
        print(f"::warning::證交所網站當日行情讀取失敗：{e}")
    da = max((str(x.get("Date", "")) for x in api), default="")
    dw = max((str(x.get("Date", "")) for x in web), default="")
    print(f"上市當日行情：開放資料 {roc(da) if da else '無'}、證交所網站 {roc(dw) if dw else '無'}")
    if not api and not web:
        raise RuntimeError("上市當日行情兩個來源都讀不到")
    return web if dw > da else api


def num(s):
    try:
        return float(str(s).replace(",", "").replace("+", "").strip())
    except (TypeError, ValueError):
        return None


def roc(s):
    """1151208 → 2026-12-08"""
    s = str(s).strip()
    return f"{int(s[:-4]) + 1911}-{s[-4:-2]}-{s[-2:]}" if len(s) >= 6 else None


def build_universe(src):
    """回傳 {代號: [名稱, 市場 L/O, 類股]}"""
    uni = {}
    for mk, co, rev, kc, kn, ki in (("L", src["twco"], src["twrev"], "公司代號", "公司簡稱", "產業別"),
                                     ("O", src["otco"], src["otrev"], "SecuritiesCompanyCode", "CompanyAbbreviation", "SecuritiesIndustryCode")):
        rn = {r["公司代號"]: r["產業別"] for r in rev}
        code2name = {}
        for c in co:
            if c[kc] in rn:
                code2name.setdefault(c[ki], {}).setdefault(rn[c[kc]], 0)
                code2name[c[ki]][rn[c[kc]]] += 1
        for c in co:
            ic = str(c[ki]).strip()
            names = code2name.get(ic)
            ind = max(names, key=names.get) if names else IND.get(ic, "其他")
            if ind == "金融業":
                ind = "金融保險業"
            uni[c[kc].strip()] = [c[kn].strip(), mk, ind]
    for d in src["twday"]:
        if d["Code"].startswith("00"):
            uni.setdefault(d["Code"], [d["Name"].strip(), "L", "ETF"])
    for d in src["otday"]:
        k = d["SecuritiesCompanyCode"].strip()
        if k.startswith("00"):
            uni.setdefault(k, [d["CompanyName"].strip(), "O", "ETF"])
    return uni


def quotes(src):
    """當日行情、本益比、最新月營收 → {代號: 欄位}"""
    q = {}
    for d in src["twday"]:
        c, ch = num(d["ClosingPrice"]), num(d["Change"])
        if c:
            q[d["Code"]] = {"o": num(d["OpeningPrice"]) or c, "h": num(d["HighestPrice"]) or c, "l": num(d["LowestPrice"]) or c, "c": c,
                            "v": round((num(d["TradeVolume"]) or 0) / 1000), "pc": round(c - ch, 4) if ch is not None else None, "d": roc(d["Date"])}
    for d in src["otday"]:
        c, ch = num(d["Close"]), num(d["Change"])
        if c:
            q[d["SecuritiesCompanyCode"].strip()] = {"o": num(d["Open"]) or c, "h": num(d["High"]) or c, "l": num(d["Low"]) or c, "c": c,
                                                     "v": round((num(d["TradingShares"]) or 0) / 1000), "pc": round(c - ch, 4) if ch is not None else None, "d": roc(d["Date"])}
    for d in src["twper"]:
        if d["Code"] in q:
            q[d["Code"]].update(per=num(d["PEratio"]) or None, pbr=num(d["PBratio"]) or None, dy=num(d["DividendYield"]))
    for d in src["otper"]:
        k = d["SecuritiesCompanyCode"].strip()
        if k in q:
            q[k].update(per=num(d["PriceEarningRatio"]) or None, pbr=num(d["PriceBookRatio"]) or None, dy=num(d["YieldRatio"]))
    for d in src["twrev"] + src["otrev"]:
        k = d["公司代號"].strip()
        ym = str(d["資料年月"]).strip()
        if k in q and len(ym) >= 4:
            v = num(d["營業收入-當月營收"])
            q[k].update(rev_m=f"{int(ym[:-2]) + 1911}/{ym[-2:]}", rev=round(v / 1e5, 2) if v else None,
                        rev_yoy=round(num(d["營業收入-去年同月增減(%)"]), 2) if num(d["營業收入-去年同月增減(%)"]) is not None else None,
                        rev_mom=round(num(d["營業收入-上月比較增減(%)"]), 2) if num(d["營業收入-上月比較增減(%)"]) is not None else None,
                        rev_ytd_yoy=round(num(d["累計營業收入-前期比較增減(%)"]), 2) if num(d["累計營業收入-前期比較增減(%)"]) is not None else None)
    return q


def load_hist(code):
    p = os.path.join(ROOT, "data", "stock", f"{code}.json")
    if not os.path.exists(p):
        return None
    return json.load(open(p, encoding="utf-8"))


def with_today(h, q):
    """歷史 K 線加上今天這根（只在記憶體裡，不寫回檔案），算指標用。"""
    b = list(zip(h["ds"], h["d"]))
    if q and q.get("d") and (not b or q["d"] > b[-1][0]):
        b.append((q["d"], [q["o"], q["h"], q["l"], q["c"], q["v"]]))
    return b


def backfill(code, etf):
    rows = get("TaiwanStockPrice", code, PRICE_START)
    time.sleep(0.4)
    if not rows:
        return None
    b = bars(rows)
    rev_rows = [] if etf else (get("TaiwanStockMonthRevenue", code, REV_START) or [])
    if not etf:
        time.sleep(0.4)
    rev = sorted({f"{r['revenue_year']}/{int(r['revenue_month']):02d}": round(r["revenue"] / 1e8, 2) for r in rev_rows if r.get("revenue")}.items())
    h = {"ds": [d for d, _ in b], "d": [x for _, x in b], "rev": [list(x) for x in rev], "updated": dt.date.today().isoformat()}
    save(os.path.join(ROOT, "data", "stock", f"{code}.json"), h)
    return h


def main():
    src = {
        "twco": fetch(f"{TW}/opendata/t187ap03_L"), "twday": twse_day(),
        "twper": fetch(f"{TW}/exchangeReport/BWIBBU_ALL"), "twrev": fetch(f"{TW}/opendata/t187ap05_L"),
        "otco": fetch(f"{OT}/mopsfin_t187ap03_O"), "otday": fetch(f"{OT}/tpex_mainboard_daily_close_quotes"),
        "otper": fetch(f"{OT}/tpex_mainboard_peratio_analysis"), "otrev": fetch(f"{OT}/mopsfin_t187ap05_O"),
    }
    uni = build_universe(src)
    save(os.path.join(ROOT, "data", "universe.json"), {"generated": dt.date.today().isoformat(),
                                                       "s": [[k, *v] for k, v in sorted(uni.items())]})
    q = quotes(src)
    theme, extra = codes_from_index()
    core = set(theme) | set(extra)
    print(f"全市場 {len(uni)} 檔（題材與概念股 {len(core)} 檔另外更新），今日行情 {len(q)} 檔")

    sp = os.path.join(ROOT, "data", "summary.json")
    summary = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {"stocks": {}, "index": {}}
    stocks = summary.setdefault("stocks", {})

    # 1) 先補歷史：沒有歷史檔的優先，再來是太久沒更新的；成交金額大的先補
    today = dt.date.today()
    need, stale = [], []
    for k in uni:
        if k in core:
            continue
        h = load_hist(k)
        if h is None:
            need.append(k)
        elif (today - dt.date.fromisoformat(h.get("updated") or h["ds"][-1])).days > REFRESH_DAYS:
            stale.append(k)
    amt = lambda k: -(q.get(k, {}).get("c", 0) * q.get(k, {}).get("v", 0))  # noqa: E731
    pri = set(topic_codes())  # 題材股先補
    # 前一個交易日：所有歷史檔裡比今天行情日早的最近一天（只看題材股的話，題材股沒更新時會判錯）
    qd = max((v["d"] for v in q.values() if v.get("d")), default="")
    hist = {k: load_hist(k) for k in uni}
    prev_day = max([""] + [d for h in hist.values() if h for d in h["ds"][-5:] if d < qd])
    # 中間漏了交易日的（最後一天早於前一個交易日）：用 FinMind 重抓整段補回，3 天內重抓過的先不重抓
    gap = [k for k, h in hist.items() if h and k not in core and k not in need and h["ds"][-1] < prev_day
           and (today - dt.date.fromisoformat(h.get("updated") or "2000-01-01")).days >= 3]
    stale = [k for k in stale if k not in gap]
    todo = (sorted(need, key=lambda k: (k not in pri, amt(k))) + sorted(gap, key=amt) + sorted(stale, key=amt))[:BACKFILL]
    print(f"前一個交易日 {prev_day}；缺歷史 {len(need)} 檔、漏天 {len(gap)} 檔、需更新 {len(stale)} 檔，這次處理 {len(todo)} 檔")
    done = 0
    try:
        for i, k in enumerate(todo, 1):
            if backfill(k, uni[k][2] == "ETF"):
                done += 1
            if i % 40 == 0:
                print(f"  補歷史 {i}/{len(todo)}")
    except QuotaExceeded as e:
        print(f"::warning::FinMind 額度用完（{e}），補了 {done} 檔，剩下的明天繼續")

    # 2) 用今天的開放資料更新每一檔（題材與概念股除外），並把今天這根接到歷史檔
    #    只有歷史檔最後一天正好是前一個交易日才接，避免中間缺天；缺的等 30 天一次的完整更新補回
    ok = added = 0
    for k in uni:
        if k in core or k not in q:
            continue
        rec = dict(q[k])
        h = load_hist(k)
        if h:
            b = with_today(h, q[k])
            if len(b) >= 2:
                rec["pd"] = b[-2][0]
                if rec.get("pc") is None:
                    rec["pc"] = b[-2][1][3]
                m = metrics(b, h.get("rev") or [])
                for key in ("rev_m", "rev", "rev_yoy", "rev_mom", "rev_ytd_yoy"):
                    if rec.get(key) is not None:
                        m.pop(key, None)  # 月營收以開放資料的最新月份為準
                rec.update({k2: v for k2, v in m.items() if v is not None})
        if not rec.get("pc"):
            continue
        stocks[k] = rec
        ok += 1
        if h and prev_day and rec.get("d") == qd and h["ds"][-1] == prev_day:
            h["ds"].append(qd)
            h["d"].append([rec["o"], rec["h"], rec["l"], rec["c"], rec["v"]])
            if len(h["ds"]) > 400:
                h["ds"], h["d"] = h["ds"][-400:], h["d"][-400:]
            save(os.path.join(ROOT, "data", "stock", f"{k}.json"), h)
            added += 1
    # 題材與概念股平常由 fetch_data.py 用 FinMind 更新；額度用完時 K 線會停住，這裡用開放資料先接上今天這根
    #（同樣只在前一天剛好是前一個交易日時接；之後 FinMind 抓到時會整段覆蓋）
    core_added = 0
    for k in core:
        h = hist.get(k)
        r = q.get(k)
        if h and r and r.get("d") == qd and h["ds"][-1] == prev_day and r.get("c"):
            h["ds"].append(qd)
            h["d"].append([r.get("o") or r["c"], r.get("h") or r["c"], r.get("l") or r["c"], r["c"], r.get("v") or 0])
            save(os.path.join(ROOT, "data", "stock", f"{k}.json"), h)
            core_added += 1
    if core_added:
        print(f"題材與概念股 K 線用開放資料接上今天 {core_added} 檔")
    dates = [s["d"] for s in stocks.values() if s.get("d")]
    summary["date"] = max(dates) if dates else summary.get("date")
    summary["generated"] = dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
    save(sp, summary)
    print(f"完成：全市場更新 {ok} 檔，歷史接上今天 {added} 檔，補歷史 {done} 檔，資料日期 {summary['date']}")


if __name__ == "__main__":
    main()
