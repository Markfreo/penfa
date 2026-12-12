"""美股個股頁「新聞」分頁：Google 新聞 RSS（繁中）搜尋「公司名 代號」，格式同台股 data/news。

用法：python scripts/fetch_us_news.py
輸出：data/usnews/<代號>.json   {"u": 更新時間, "a": [[台灣時間, 標題, 來源, 連結], …]}，新的在前
依最久沒更新的順序輪流抓（超過 20 小時才重抓），每次最多跑 NEWS_MIN 分鐘。
"""
import datetime as dt
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, save  # noqa: E402
from fetch_news import GAP, NEWS_MIN, TRIES, TZ, WAIT, Blocked, fetch, merge  # noqa: E402


def main():
    d = os.path.join(ROOT, "data", "usnews")
    os.makedirs(d, exist_ok=True)
    names = json.load(open(os.path.join(ROOT, "data", "us_topics.json"), encoding="utf-8"))["n"]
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

    todo = sorted((c for c in names if age_h(c) >= 20), key=age_h, reverse=True)
    print(f"美股新聞：{len(todo)} 檔待更新")
    ok, t0 = 0, time.time()
    try:
        for c in todo:
            if time.time() - t0 > NEWS_MIN * 60:
                print(f"已跑 {NEWS_MIN:g} 分鐘，先停在這裡，下次繼續")
                break
            q = c.split(".")[0]
            try:
                for k in range(TRIES):
                    try:
                        new = fetch(names[c], q)
                        break
                    except Blocked as e:
                        if k == TRIES - 1 or time.time() - t0 + WAIT > NEWS_MIN * 60:
                            raise
                        print(f"  {c} 被擋（{e}），等 {WAIT} 秒再試")
                        time.sleep(WAIT)
            except Blocked:
                raise
            except Exception as e:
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
            time.sleep(GAP)
    except Blocked as e:
        print(f"::warning::Google 新聞暫時擋下請求（{e}），這次完成 {ok} 檔，下次繼續")
    print(f"美股新聞完成 {ok} 檔，目前共 {len(glob.glob(os.path.join(d, '*.json')))} 檔")


if __name__ == "__main__":
    main()
