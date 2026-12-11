#!/usr/bin/env python3
"""
抓全市場（上市）每日三大法人買賣金額與信用交易統計，給焦點頁「市場數據」的三大法人、資券變化卡片與走勢圖用。

資料來源（證交所，免費、免金鑰）：
  三大法人買賣金額統計表 BFI82U
  融資融券彙總 MI_MARGN（信用交易統計）

輸出 data/market.json：
  inst：[[日期, 外資買, 外資賣, 投信買, 投信賣, 自營買, 自營賣, 避險買, 避險賣, 外資自營買, 外資自營賣], ...]（億元）
  mg：  [[日期, 融資買, 融資賣, 融資償還, 融資餘額, 融券買, 融券賣, 融券償還, 融券餘額, 金額買, 金額賣, 金額償還, 金額餘額], ...]
        （融資、融券單位為張；金額單位為億元）
最多保留 260 個交易日。交易日取自台積電（2330）的 K 線檔；缺哪天補哪天，第一次跑會補滿一年。

用法：python scripts/fetch_market_totals.py [--max 每次最多補幾天]
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "data")
OUT = os.path.join(D, "market.json")
UA = {"User-Agent": "Mozilla/5.0 (penfa data bot)"}
KEEP = 260


def get(url):
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                b = r.read()
            time.sleep(3.2)  # 證交所查太快會被暫時擋下
            return json.loads(b.decode("utf-8-sig"))
        except Exception as e:  # 網路錯誤就重試
            last = e
            time.sleep(5 * (attempt + 1))
    print(f"  ! 失敗 {url}：{last}", file=sys.stderr)
    return None


def n(s):
    try:
        return float(str(s).replace(",", "").strip())
    except ValueError:
        return 0.0


def yi(s):
    return round(n(s) / 1e8, 2)


def inst(day):
    j = get(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate={day.replace('-', '')}&response=json")
    if not j or j.get("stat") != "OK" or not j.get("data"):
        return None
    m = {}
    for r in j["data"]:
        name = r[0]
        k = ("dh" if name.startswith("自營商") and "避險" in name else "d" if name.startswith("自營商") else
             "ff" if name.startswith("外資自營商") else "f" if name.startswith("外資") else "t" if name.startswith("投信") else None)
        if k:
            m[k] = (yi(r[1]), yi(r[2]))
    if "f" not in m:
        return None
    z = (0.0, 0.0)
    return [day, *m.get("f", z), *m.get("t", z), *m.get("d", z), *m.get("dh", z), *m.get("ff", z)]


def margin(day):
    j = get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={day.replace('-', '')}&selectType=MS&response=json")
    if not j or j.get("stat") != "OK":
        return None
    rows = {}
    for t in j.get("tables") or []:
        if "信用交易統計" in (t.get("title") or ""):
            for r in t.get("data") or []:
                rows[r[0]] = r
    a, b, c = rows.get("融資(交易單位)"), rows.get("融券(交易單位)"), rows.get("融資金額(仟元)")
    if not (a and b and c):
        return None
    lot = lambda r: [int(n(r[1])), int(n(r[2])), int(n(r[3])), int(n(r[5]))]
    amt = lambda r: [round(n(x) / 1e5, 2) for x in (r[1], r[2], r[3], r[5])]  # 仟元 → 億元
    return [day, *lot(a), *lot(b), *amt(c)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=400)
    a = ap.parse_args()
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        old = {}
    ds = json.load(open(os.path.join(D, "stock", "2330.json"), encoding="utf-8"))["ds"][-KEEP:]
    inst_m = {r[0]: r for r in old.get("inst", [])}
    mg_m = {r[0]: r for r in old.get("mg", [])}
    todo = [d for d in reversed(ds) if d not in inst_m or d not in mg_m][: a.max]
    print(f"交易日 {len(ds)} 天，要補 {len(todo)} 天")
    for i, d in enumerate(todo, 1):
        if d not in inst_m:
            r = inst(d)
            if r:
                inst_m[d] = r
        if d not in mg_m:
            r = margin(d)
            if r:
                mg_m[d] = r
        if i % 20 == 0:
            print(f"  {i}/{len(todo)} {d}")
            save(ds, inst_m, mg_m)
    save(ds, inst_m, mg_m)


def save(ds, inst_m, mg_m):
    keep = set(ds)
    out = {
        "u": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "inst": sorted((r for d, r in inst_m.items() if d in keep), key=lambda r: r[0]),
        "mg": sorted((r for d, r in mg_m.items() if d in keep), key=lambda r: r[0]),
    }
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    print(f"已存 {len(out['inst'])} 天法人、{len(out['mg'])} 天資券")


if __name__ == "__main__":
    main()
