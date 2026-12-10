"""每天收盤後從 FinMind 抓日 K、月營收與本益比，寫進 data/。

用法：FINMIND_TOKEN=你的token python scripts/fetch_data.py [1|2|all]
  1   ：題材的 125 家＋大盤指數（index.html 裡的 THEMES）
  2   ：只在概念股分類裡的股票（index.html 裡的 CONCEPTS）
  all ：兩批一起（本機測試用；正式跑會超過 FinMind 免費額度每小時 600 次）
FinMind 免費額度每小時 600 次，所以分兩批、間隔約兩小時各跑一次。
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = os.environ.get("FINMIND_API", "https://api.finmindtrade.com/api/v4/data")
TOKEN = os.environ.get("FINMIND_TOKEN", "")
TODAY = dt.date.today()
PRICE_START = (TODAY - dt.timedelta(days=400)).isoformat()
REV_START = dt.date(TODAY.year - 3, 1, 1).isoformat()
INDEX = {"TAIEX": "TAIEX", "TPEX": "TPEx"}


def codes_from_index():
    """回傳 (題材股, 只在概念股裡的股票)。"""
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    themes = json.loads(re.search(r"const THEMES=(\[.*?\]);</script>", html, re.S).group(1))
    theme = {s["code"] for t in themes for tr in t["tiers"] for s in tr["stocks"]}
    m = re.search(r"const CONCEPTS=(\[.*?\]);</script>", html, re.S)
    concept = {c for x in json.loads(m.group(1)) for c, _ in x["s"]} if m else set()
    return sorted(theme), sorted(concept - theme)


def topic_codes():
    """產業地圖 96 個細題材的成分股（index.html 裡的 TOPICS）。"""
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    m = re.search(r"const TOPICS=(\{.*?\});</script>", html, re.S)
    return sorted({c for t in json.loads(m.group(1))["t"] for c, _ in t["s"]}) if m else []


class QuotaExceeded(Exception):
    pass


def get(dataset, data_id, start):
    q = urllib.parse.urlencode({"dataset": dataset, "data_id": data_id, "start_date": start})
    headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(f"{API}?{q}", headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.load(r)
            if j.get("status") == 200:
                return j.get("data", [])
            if j.get("status") == 402:
                raise QuotaExceeded(j.get("msg"))
            last = j.get("msg")
        except QuotaExceeded:
            raise
        except urllib.error.HTTPError as e:  # 額度用完時 FinMind 直接回 HTTP 402，不要當成網路錯誤重試
            if e.code in (402, 429):
                raise QuotaExceeded(f"HTTP {e.code}")
            last = e
        except Exception as e:  # 網路錯誤就重試
            last = e
        time.sleep(3 * (attempt + 1))
    print(f"  ! {dataset} {data_id} 失敗：{last}", file=sys.stderr)
    return None


def bars(rows, lot=True):
    out = []
    for r in rows:
        if not r.get("close"):
            continue
        v = r.get("Trading_Volume", 0) or 0
        out.append((r["date"], [r["open"], r["max"], r["min"], r["close"], round(v / 1000) if lot else round(v / 1e8, 1)]))
    return out


def pct(a, b):
    return round((a / b - 1) * 100, 2) if a and b else None


def metrics(b, rev):
    """依日 K 與月營收算出個股頁要用的指標。"""
    c = [x[3] for _, x in b]
    last = c[-1]
    out = {}
    for key, n in (("r1m", 21), ("r3m", 63), ("r6m", 126)):
        out[key] = pct(last, c[-1 - n]) if len(c) > n else None
    hl = [x for _, x in b][-250:]
    hi, lo = max(x[1] for x in hl), min(x[2] for x in hl)
    out.update(hi52=hi, lo52=lo)
    for key, n in (("ma20", 20), ("ma60", 60)):
        out[key] = round(sum(c[-n:]) / n, 2) if len(c) >= n else None
    if rev:
        m = dict(rev)
        keys = [k for k, _ in rev]
        ym = keys[-1]
        y, mo = map(int, ym.split("/"))
        prev_y = f"{y - 1}/{mo:02d}"
        out["rev_m"] = ym
        out["rev"] = m[ym]
        out["rev_yoy"] = pct(m[ym], m.get(prev_y))
        out["rev_mom"] = pct(m[ym], m[keys[-2]]) if len(keys) > 1 else None
        ytd = [m[f"{y}/{i:02d}"] for i in range(1, mo + 1) if f"{y}/{i:02d}" in m]
        ytd0 = [m[f"{y - 1}/{i:02d}"] for i in range(1, mo + 1) if f"{y - 1}/{i:02d}" in m]
        out["rev_ytd_yoy"] = pct(sum(ytd), sum(ytd0)) if len(ytd) == len(ytd0) == mo else None
        yoys = []
        for k in keys[-6:]:
            yy, mm = map(int, k.split("/"))
            yoys.append(pct(m[k], m.get(f"{yy - 1}/{mm:02d}")))
        out["rev_yoys"] = yoys
    return out


def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def main(batch):
    theme, extra = codes_from_index()
    codes = {"1": theme, "2": extra}.get(batch, theme + extra)
    print(f"第 {batch} 批：共 {len(codes)} 檔，股價自 {PRICE_START}，營收自 {REV_START}")
    old = {}
    sp = os.path.join(ROOT, "data", "summary.json")
    if os.path.exists(sp):
        old = json.load(open(sp, encoding="utf-8"))
    # 先沿用上一次的資料，這一批抓到的再覆蓋；其他批（含全市場）的股票就不會被洗掉
    summary = {"date": None, "generated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z",
               "stocks": dict(old.get("stocks", {})),
               "index": old.get("index", {})}

    ok = 0
    quota = None
    try:
        ok = fetch_codes(codes, summary)
        if batch != "2":
            fetch_index(summary)
    except QuotaExceeded as e:
        quota = e
        ok = sum(1 for k in codes if summary["stocks"].get(k, {}).get("d") == TODAY.isoformat())

    dates = [s["d"] for s in summary["stocks"].values() if s.get("d")]
    summary["date"] = max(dates) if dates else old.get("date")
    save(sp, summary)
    print(f"完成：{ok}/{len(codes)} 檔有今天的資料，資料日期 {summary['date']}")
    if quota:
        print(f"::warning::FinMind 額度用完（{quota}），沒抓到的股票先沿用上一次的資料")
    elif ok == 0 and codes:
        sys.exit("一檔都沒抓到，請檢查 FINMIND_TOKEN 是否正確")


def last2(b):
    (pd, p), (d, x) = b[-2], b[-1]
    return {"o": x[0], "h": x[1], "l": x[2], "c": x[3], "v": x[4], "pc": p[3], "pd": pd, "d": d}


def fetch_codes(codes, summary):
    ok = 0
    for i, code in enumerate(codes, 1):
        rows = get("TaiwanStockPrice", code, PRICE_START)
        time.sleep(0.4)
        if not rows:
            continue
        b = bars(rows)
        etf = code.startswith("00")  # ETF 沒有月營收與本益比，省下額度
        rev_rows = [] if etf else (get("TaiwanStockMonthRevenue", code, REV_START) or [])
        if not etf:
            time.sleep(0.4)
        rev = sorted({f"{r['revenue_year']}/{int(r['revenue_month']):02d}": round(r["revenue"] / 1e8, 2) for r in rev_rows if r.get("revenue")}.items())
        save(os.path.join(ROOT, "data", "stock", f"{code}.json"), {"ds": [d for d, _ in b], "d": [x for _, x in b], "rev": [list(x) for x in rev]})
        if len(b) >= 2:
            rec = last2(b)
            rec.update(metrics(b, rev))
            per = None if etf else get("TaiwanStockPER", code, (TODAY - dt.timedelta(days=14)).isoformat())
            if not etf:
                time.sleep(0.4)
            if per:
                p = per[-1]
                rec.update(per=p.get("PER") or None, pbr=p.get("PBR") or None, dy=p.get("dividend_yield"))
            summary["stocks"][code] = rec
            ok += 1
        if i % 20 == 0:
            print(f"  {i}/{len(codes)}")
    return ok


def fetch_index(summary):
    for key, did in INDEX.items():
        rows = get("TaiwanStockPrice", did, (TODAY - dt.timedelta(days=20)).isoformat())
        if rows:
            b = bars(rows, lot=False)
            if len(b) >= 2:
                summary["index"][key] = last2(b)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "all")
