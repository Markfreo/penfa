"""個股頁「籌碼」分頁用的資料（證交所、櫃買中心、集保結算所的免費公開資料）。

用法：
  python scripts/fetch_chip.py   補齊最近 CHIP_DAYS（預設 130）個交易日，已收錄的日子不重抓；
                                 每次最多新抓 CHIP_NEW（預設 25）天，第一次回補分幾次跑完

每個交易日抓 6 份全市場資料（上市、上櫃各 3 份）：三大法人買賣、融資融券餘額、借券賣出餘額。
另外抓集保股權分散表（每週一次，只提供最新一週，所以逐週累積）、
董監事持股餘額（每月）、內部人持股轉讓事前申報（每日，逐日累積）。

輸出 data/chip/<代號>.json：
  "u": 更新日
  "d": [[日期, 外資買進, 外資買賣超, 投信買進, 投信買賣超, 自營買進, 自營買賣超, 融資餘額, 融券餘額, 借券賣出餘額, 借券當日賣出, 借券當日還券, 外資持股, 外資持股比率%], …]
       單位：張；外資含外資自營商；自營商含自行買賣與避險；最近 CHIP_KEEP 個交易日
  "h": [[週資料日, [各級人數 ×15], [各級占比% ×15]], …]   集保股權分散 15 級，最近 26 週
  "ins": {"m": 資料年月, "p": [[姓名, 職稱, 目前持股(股), 選任時持股(股), 設質比例%], …]}
  "tr": [[申報日, 申報人身分, 姓名, 轉讓方式, 預定轉讓股數, 目前自有持股, 有效轉讓期間], …]  最近一年
data/chip/_dates.json：已完整收錄的交易日
"""
import csv
import datetime as dt
import glob
import io
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, save  # noqa: E402

D = os.path.join(ROOT, "data", "chip")
KEEP = int(os.environ.get("CHIP_KEEP", "130"))
DAYS = int(os.environ.get("CHIP_DAYS", "130"))
NEW = int(os.environ.get("CHIP_NEW", "20"))
H_KEEP = 26
UA = {"User-Agent": "Mozilla/5.0 (penfa data bot)", "Accept": "application/json,text/csv,*/*"}


def get(url, raw=False):
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                b = r.read()
            time.sleep(3.2)  # 證交所查太快會被暫時擋下
            if raw:
                return b
            return json.loads(b.decode("utf-8-sig"))
        except Exception as e:  # 網路錯誤就重試
            last = e
            time.sleep(5 * (attempt + 1))
    print(f"  ! 失敗 {url}：{last}", file=sys.stderr)
    return None


def n(s):
    s = str(s).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def lot(s):
    return round(n(s) / 1000)


PARTIAL = set()  # 只有三大法人、資券還沒公布的日子（不記入 _dates.json，下次重抓）


def day(d):
    """回傳 {代號: [外資買, 外資賣, 投信買, 投信賣, 自營買, 自營賣, 融資, 融券, 借券餘額, 借券賣出, 借券還券]}；
    沒開市回傳 {}，資料還沒出來或抓失敗回傳 None。"""
    ymd, slash = d.strftime("%Y%m%d"), d.strftime("%Y/%m/%d")
    tw = "https://www.twse.com.tw/rwd/zh"
    ot = "https://www.tpex.org.tw/www/zh-tw"
    t86 = get(f"{tw}/fund/T86?date={ymd}&selectType=ALLBUT0999&response=json")
    if t86 is None:
        return None
    if t86.get("stat") != "OK" or not t86.get("data"):
        # 沒開市或還沒公布；過去的日子再用融資融券確認一次，兩份都沒有才當作沒開市
        if d >= dt.date.today():
            return None
        mg0 = get(f"{tw}/marginTrading/MI_MARGN?date={ymd}&selectType=ALL&response=json")
        if mg0 is None:
            return None
        return {} if mg0.get("stat") != "OK" else None
    rows = {}
    for r in t86["data"]:
        c = r[0].strip()
        rows[c] = [lot(n(r[2]) + n(r[5])), lot(n(r[4]) + n(r[7])), lot(r[8]), lot(r[10]),
                   lot(n(r[12]) + n(r[15])), lot(r[11]), None, None, None, None, None, None, None]
    o3 = get(f"{ot}/insti/dailyTrade?type=Daily&sect=EW&date={slash}&response=json")
    mg = get(f"{tw}/marginTrading/MI_MARGN?date={ymd}&selectType=ALL&response=json")
    sb = get(f"{tw}/marginTrading/TWT93U?date={ymd}&response=json")
    om = get(f"{ot}/margin/balance?date={slash}&response=json")
    osb = get(f"{ot}/margin/sbl?date={slash}&response=json")
    try:
        o3d = o3["tables"][0]["data"]
    except Exception:
        return None
    if not o3d:
        return None
    try:
        mgd = [t for t in mg["tables"] if "代號" in (t.get("fields") or [])][0]["data"]
        sbd = sb["data"]
        omd = om["tables"][0]["data"]
        osd = osb["tables"][0]["data"]
    except Exception:
        mgd = sbd = omd = osd = None
    if not (mgd and sbd and omd and osd):
        # 三大法人通常下午就公布，融資融券、借券要到晚上；當天先存法人，資券留空，下次再補
        if d < dt.date.today():
            return None
        mgd = sbd = omd = osd = []
        PARTIAL.add(d.isoformat())
    for r in o3d:
        rows[r[0].strip()] = [lot(r[8]), lot(r[10]), lot(r[11]), lot(r[13]), lot(r[20]), lot(r[22]), None, None, None, None, None, None, None]
    for data, im, is_ in ((mgd, 6, 12), (omd, 6, 14)):
        for r in data:
            x = rows.get(r[0].strip())
            if x:
                x[6], x[7] = round(n(r[im])), round(n(r[is_]))
    for data in (sbd, osd):
        for r in data:
            x = rows.get(r[0].strip())
            if x:
                x[8], x[9], x[10] = lot(r[12]), lot(r[9]), lot(r[10])
    # 外資持股（非必要，抓不到就留空）
    qf = get(f"{tw}/fund/MI_QFIIS?date={ymd}&selectType=ALLBUT0999&response=json") or {}
    oq = get(f"{ot}/insti/qfii?date={slash}&response=json") or {}
    try:
        oqd = oq["tables"][0]["data"]
    except Exception:
        oqd = []
    for c, sh, pc in [(r[0], r[5], r[7]) for r in qf.get("data") or []] + [(r[1], r[5], r[7]) for r in oqd]:
        x = rows.get(str(c).strip())
        if x:
            x[11], x[12] = lot(sh), round(n(str(pc).replace("%", "")), 2)
    return rows


def tdcc():
    b = get("https://opendata.tdcc.com.tw/getOD.ashx?id=1-5", raw=True)
    if not b:
        return None, {}
    out, date = {}, None
    for r in csv.reader(io.StringIO(b.decode("utf-8-sig"))):
        if len(r) < 6 or not r[2].strip().isdigit():
            continue
        lv = int(r[2])
        if not 1 <= lv <= 15:
            continue
        date = r[0].strip()
        a = out.setdefault(r[1].strip(), [[0] * 15, [0.0] * 15])
        a[0][lv - 1] = int(n(r[3]))
        a[1][lv - 1] = round(n(r[5]), 2)
    if date and len(date) == 8:
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    return date, out


def roc(s):
    s = str(s).strip()
    if len(s) == 7 and s.isdigit():
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    return s


def insiders():
    by = {}
    m = None
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap11_L", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap11_O"):
        for r in get(url) or []:
            c = str(r.get("公司代號", "")).strip()
            name = str(r.get("姓名", "")).strip()
            if not c or not name:
                continue
            m = m or str(r.get("資料年月", "")).strip()
            el = next((v for k, v in r.items() if k.strip() == "選任時持股"), 0)
            p = by.setdefault(c, {}).setdefault(name, [name, [], 0, 0, 0.0])
            t = str(r.get("職稱", "")).strip()
            if t and t not in p[1]:
                p[1].append(t)
            p[2] = max(p[2], int(n(r.get("目前持股", 0))))
            p[3] = max(p[3], int(n(el)))
            p[4] = max(p[4], n(str(r.get("設質股數佔持股比例", "0")).replace("%", "")))
    if m and len(m) == 5:
        m = f"{int(m[:3]) + 1911}-{m[3:]}"
    return m, {c: [[p[0], "／".join(p[1]), p[2], p[3], p[4]] for p in v.values()] for c, v in by.items()}


def transfers():
    out = {}
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap12_L", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap12_O"):
        for r in get(url) or []:
            c = str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip()
            if not c:
                continue
            out.setdefault(c, []).append([roc(r.get("出表日期") or r.get("Date")), str(r.get("申報人身分") or r.get("申請人身分") or "").strip(),
                                          str(r.get("姓名", "")).strip(), str(r.get("預定轉讓方式及股數-轉讓方式", "")).strip(),
                                          int(n(r.get("預定轉讓總股數-自有持股", 0))), int(n(r.get("目前持有股數-自有持股", 0))),
                                          "~".join(roc(x) for x in str(r.get("有效轉讓期間", "")).split("~"))])
    return out


def main():
    os.makedirs(D, exist_ok=True)
    uni = json.load(open(os.path.join(ROOT, "data", "universe.json"), encoding="utf-8"))["s"]
    codes = {c for c, *_ in uni}
    pdates = os.path.join(D, "_dates.json")
    done = set(json.load(open(pdates)) if os.path.exists(pdates) else [])
    files = {}

    def F(c):
        if c not in files:
            p = os.path.join(D, f"{c}.json")
            files[c] = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"d": []}
        return files[c]

    today = dt.date.today()
    got, new, d, tries = 0, 0, today, 0
    want = DAYS
    while got < want and new < NEW and tries < want * 2 + 10:
        tries += 1
        if d.weekday() < 5 and d.isoformat() not in done:
            rows = day(d)
            new += 1
            if rows is None:
                print(f"{d} 資料還沒齊或抓取失敗，這次先停，下次再試")
                if d < today:
                    break
            elif not rows:
                print(f"{d} 沒有開市")
                done.add(d.isoformat())
            else:
                ds = d.isoformat()
                for c, x in rows.items():
                    if c not in codes:
                        continue
                    j = F(c)
                    j["d"] = [r for r in j["d"] if r[0] != ds] + [[ds] + x]
                if ds in PARTIAL:
                    print(f"{d} 先收錄三大法人 {len(rows)} 檔，融資融券與借券還沒公布，下次補")
                else:
                    done.add(ds)
                    print(f"{d} 收錄 {len(rows)} 檔")
                got += 1
        elif d.isoformat() in done and d.weekday() < 5:
            got += 1
        d -= dt.timedelta(days=1)

    hd, H = tdcc()
    if hd:
        for c, (cnt, pc) in H.items():
            if c in codes:
                j = F(c)
                j["h"] = [r for r in j.get("h", []) if r[0] != hd] + [[hd, cnt, pc]]
        print(f"集保股權分散 {hd}：{len(H)} 檔")
    else:
        print("::warning::集保股權分散表沒抓到")

    m, I = insiders()
    for c, p in I.items():
        if c in codes:
            F(c)["ins"] = {"m": m, "p": sorted(p, key=lambda x: -x[2])}
    print(f"董監事持股 {m}：{len(I)} 家")
    T = transfers()
    cut = (today - dt.timedelta(days=366)).isoformat()
    for c, rows in T.items():
        if c in codes:
            j = F(c)
            old = [r for r in j.get("tr", []) if r[0] >= cut]
            j["tr"] = old + [r for r in rows if r not in old]
    print(f"內部人申報轉讓：{sum(len(v) for v in T.values())} 筆")

    for c, j in files.items():
        j["d"] = sorted(j["d"])[-KEEP:]
        if "h" in j:
            j["h"] = sorted(j["h"])[-H_KEEP:]
        j["u"] = today.isoformat()
        save(os.path.join(D, f"{c}.json"), j)
    save(pdates, sorted(done)[-400:])
    print(f"籌碼完成：寫入 {len(files)} 檔，目前共 {len(glob.glob(os.path.join(D, '*.json'))) - 1} 檔")


if __name__ == "__main__":
    main()
