"""個股頁「新聞」分頁用的資料：從 Google 新聞 RSS 搜尋「公司簡稱 代號」，只存標題、來源、時間與原文連結。

用法：
  python scripts/fetch_news.py

輸出：
  data/news/<代號>.json   {"u": 更新時間, "a": [[台灣時間 YYYY-MM-DD HH:MM, 標題, 來源, 連結], …]}，新的在前

每次執行（每檔間隔 6 秒，被擋就等 90 秒重試，連續 3 次就停到下次）：題材 125 家超過 6 小時沒更新就重抓，其他股票依最久沒更新的順序輪流抓。
新抓到的與舊的合併，同標題同來源只留一則，保留近一年、最多 300 則。
不存新聞內文，連結指向原文。
"""
import datetime as dt
import email.utils
import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, codes_from_index, save, topic_codes  # noqa: E402

NEWS_MIN = float(os.environ.get("NEWS_MIN", "25"))  # 每次最多跑幾分鐘
GAP = float(os.environ.get("NEWS_GAP", "6"))  # 兩次請求間隔秒數（Google 對頻繁請求會回 429）
WAIT = 90  # 被擋時等幾秒再試
TRIES = 3  # 同一檔連續被擋幾次就停
KEEP = 300
KEEP_DAYS = 365
TZ = dt.timezone(dt.timedelta(hours=8))
URL = "https://news.google.com/rss/search?q={q}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"


class Blocked(Exception):
    pass


def fetch(name, code):
    q = urllib.parse.quote(f"{name} {code}")
    req = urllib.request.Request(URL.format(q=q), headers={"User-Agent": "Mozilla/5.0 (penfa news bot)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 429, 503):
            raise Blocked(f"HTTP {e.code}")
        raise
    body = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", body)  # 有些 RSS 夾帶 XML 不允許的控制字元
    out = []
    for it in ET.fromstring(body).iter("item"):
        title = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = it.findtext("pubDate")
        if not title or not link or not pub:
            continue
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3].strip()
        try:
            t = email.utils.parsedate_to_datetime(pub).astimezone(TZ)
        except (TypeError, ValueError):
            continue
        out.append([t.strftime("%Y-%m-%d %H:%M"), title, src or "未標示來源", link])
    return out


def merge(old, new, now):
    seen, out = set(), []
    cut = (now - dt.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    for a in sorted(new + old, key=lambda x: x[0], reverse=True):
        key = (a[1], a[2])
        if key in seen or a[0] < cut:
            continue
        seen.add(key)
        out.append(a)
    return out[:KEEP]


def main():
    d = os.path.join(ROOT, "data", "news")
    os.makedirs(d, exist_ok=True)
    uni = json.load(open(os.path.join(ROOT, "data", "universe.json"), encoding="utf-8"))["s"]
    names = {c: n for c, n, _, _ in uni}
    theme, _ = codes_from_index()
    now = dt.datetime.now(TZ)

    def age_h(c):
        p = os.path.join(d, f"{c}.json")
        if not os.path.exists(p):
            return 1e9
        try:
            u = json.load(open(p, encoding="utf-8")).get("u", "2000-01-01 00:00")
            return (now - dt.datetime.strptime(u, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)).total_seconds() / 3600
        except (ValueError, json.JSONDecodeError):
            return 1e9

    first = [c for c in theme if c in names and age_h(c) >= 6]
    rest = sorted((c for c in names if c not in set(theme)), key=age_h, reverse=True)
    rest = [c for c in rest if age_h(c) >= 20]
    pri = set(topic_codes())  # 題材股先排
    rest.sort(key=lambda c: c not in pri)
    todo = first + rest
    print(f"新聞：題材股 {len(first)} 檔、其他 {len(rest)} 檔待更新")
    ok = 0
    t0 = time.time()
    try:
        for c in todo:
            if time.time() - t0 > NEWS_MIN * 60:
                print(f"已跑 {NEWS_MIN:g} 分鐘，先停在這裡，下次繼續")
                break
            try:
                for k in range(TRIES):
                    try:
                        new = fetch(names[c], c)
                        break
                    except Blocked as e:
                        if k == TRIES - 1 or time.time() - t0 + WAIT > NEWS_MIN * 60:
                            raise
                        print(f"  {c} 被擋（{e}），等 {WAIT} 秒再試")
                        time.sleep(WAIT)
            except Blocked:
                raise
            except Exception as e:  # 單檔失敗就跳過
                print(f"  {c} 失敗：{e}")
                time.sleep(GAP)
                continue
            p = os.path.join(d, f"{c}.json")
            old = []
            if os.path.exists(p):
                try:
                    old = json.load(open(p, encoding="utf-8")).get("a", [])
                except json.JSONDecodeError:
                    pass
            save(p, {"u": now.strftime("%Y-%m-%d %H:%M"), "a": merge(old, new, now)})
            ok += 1
            if ok % 100 == 0:
                print(f"  已完成 {ok} 檔")
            time.sleep(GAP)
    except Blocked as e:
        print(f"::warning::Google 新聞暫時擋下請求（{e}），這次完成 {ok} 檔，下次繼續")
    print(f"新聞完成 {ok} 檔，目前共 {len(glob.glob(os.path.join(d, '*.json')))} 檔")


if __name__ == "__main__":
    main()
