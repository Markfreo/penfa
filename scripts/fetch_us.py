"""抓美股題材成分股的日 K（Yahoo Finance），給題材排行、產業地圖的「美」切換用。

用法：python scripts/fetch_us.py
讀 data/us_topics.txt（題材與成分股清單），寫出：
  data/us_topics.json   題材清單（網頁讀這份）
  data/us/<代號>.json   每檔一年日 K：{"ds":[日期], "d":[[開,高,低,收,量]]}
  data/us_summary.json  每檔最新價、漲跌與近 1/3/6 月漲幅
"""
import concurrent.futures as cf
import datetime as dt
import json
import os
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "data")
UA = {"User-Agent": "Mozilla/5.0"}


def r2(x):
    return round(float(x), 2)


def load_topics():
    cats, topics, names, cur = [], [], {}, None
    for line in open(os.path.join(D, "us_topics.txt"), encoding="utf-8"):
        line = line.rstrip("\n")
        if not line.strip() or line.startswith("# "):
            continue
        if line.startswith("## "):
            cat, tid, name, desc = line[3:].split("|")
            if cat not in cats:
                cats.append(cat)
            cur = {"id": tid, "cat": cat, "name": name, "desc": desc, "s": []}
            topics.append(cur)
            continue
        head, role = line.split("｜", 1)
        tk, nm = head.split(" ", 1)
        names[tk] = nm
        cur["s"].append([tk, role])
    return {"c": cats, "t": topics, "n": names}


def yahoo(sym):
    q = urllib.parse.quote(sym)
    for i in range(4):
        host = ("query1", "query2")[i % 2]
        try:
            req = urllib.request.Request(
                f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range=1y&interval=1d", headers=UA)
            j = json.load(urllib.request.urlopen(req, timeout=20))
            r = j["chart"]["result"][0]
            off = r["meta"].get("gmtoffset", 0)
            qt = r["indicators"]["quote"][0]
            rows = {}
            for k, t in enumerate(r.get("timestamp") or []):
                c = qt["close"][k]
                if c is None:
                    continue
                o = qt["open"][k] if qt["open"][k] is not None else c
                h = max(qt["high"][k] or c, o, c)
                lo = min(qt["low"][k] or c, o, c)
                d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).strftime("%Y-%m-%d")
                rows[d] = [r2(o), r2(h), r2(lo), r2(c), int(qt["volume"][k] or 0)]
            if rows:
                return sorted(rows.items())
            return None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 + i * 3)
        except Exception:
            time.sleep(2 + i * 3)
    return None


def pct(a, b):
    return r2((a / b - 1) * 100) if b else None


def main():
    tp = load_topics()
    os.makedirs(os.path.join(D, "us"), exist_ok=True)
    json.dump(tp, open(os.path.join(D, "us_topics.json"), "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    tks = sorted(tp["n"])
    old = {}
    p = os.path.join(D, "us_summary.json")
    if os.path.exists(p):
        old = json.load(open(p, encoding="utf-8")).get("stocks", {})
    stocks, bad = {}, []

    def one(tk):
        time.sleep(0.15)
        return tk, yahoo(tk)

    with cf.ThreadPoolExecutor(6) as ex:
        for tk, rows in ex.map(one, tks):
            if not rows or len(rows) < 2:
                bad.append(tk)
                if tk in old:
                    stocks[tk] = old[tk]
                continue
            ds = [d for d, _ in rows]
            d = [x for _, x in rows]
            json.dump({"ds": ds, "d": d}, open(os.path.join(D, "us", tk + ".json"), "w"), separators=(",", ":"))
            c, pc = d[-1][3], d[-2][3]
            cl = [x[3] for x in d]
            stocks[tk] = {"o": d[-1][0], "h": d[-1][1], "l": d[-1][2], "c": c, "v": d[-1][4], "pc": pc,
                          "d": ds[-1], "pd": ds[-2],
                          "r1m": pct(c, cl[-22] if len(cl) > 22 else cl[0]),
                          "r3m": pct(c, cl[-64] if len(cl) > 64 else cl[0]),
                          "r6m": pct(c, cl[-127] if len(cl) > 127 else cl[0]),
                          "hi52": max(x[1] for x in d), "lo52": min(x[2] for x in d)}
    date = max((s["d"] for s in stocks.values()), default="")
    # 已下市、被併購的股票（最後交易日比全體最新日早 10 天以上）不列入
    if date:
        cut = (dt.date.fromisoformat(date) - dt.timedelta(days=10)).isoformat()
        for tk in [k for k, v in stocks.items() if v["d"] < cut]:
            bad.append(tk + "(停止交易)")
            del stocks[tk]
    json.dump({"date": date, "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "stocks": stocks}, open(p, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"美股 {len(stocks)}/{len(tks)} 檔，日期 {date}；抓不到：{' '.join(bad) or '無'}")


if __name__ == "__main__":
    main()
