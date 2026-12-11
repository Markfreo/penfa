"""「焦點」頁用的每日彙整。

用法：python scripts/fetch_focus.py
只讀 repo 裡已抓好的資料（data/stock、data/chip、data/fin、data/mops、summary.json），
另外抓：國際指數（Yahoo Finance）、停資停券預告、暫停交易、除權息預告、股東會公告、內部人轉讓申報（證交所、櫃買中心開放資料）。

輸出 data/focus.json：
  u   產生時間（台灣時間）
  idx 指數卡片 [[代號, 名稱, 收盤, 漲跌, 漲跌幅%, 日期], …]
  k   指數日 K {代號: [[日期, 開, 高, 低, 收], …]}（近一年）
  mr  融資維持率估算 {d, v, pv, lo, mid, n}
  th  題材與概念股的法人買賣超 {d, f: {id: 張}, t: {id: 張}}
  rk  市場數據排行 {d, hd, f_buy, f_sell, t_buy, t_sell, m_inc, m_dec, s_inc, s_dec, up, dn, amt, big}
  ev  市場事件 {d, mops, short, ins, halt, agm}
  sc  條件選股 {d, rev, epsq, n, s: {條件: [[代號, 指標], …]}, ev: {條件: {代號: 日期}}}
任何一塊抓不到就沿用上一次的內容。
"""
import datetime as dt
import glob
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, save  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime.now(TZ)
TODAY = NOW.date()
D = os.path.join(ROOT, "data")
OUT = os.path.join(D, "focus.json")
UA = {"User-Agent": "Mozilla/5.0 (penfa data bot)", "Accept": "application/json,*/*"}
TW = "https://openapi.twse.com.tw/v1"
OT = "https://www.tpex.org.tw/openapi/v1"


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def http(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8-sig"))
        except Exception as e:  # noqa: BLE001
            print("  失敗", url, e)
            time.sleep(3 * (i + 1))
    return None


def roc(s):
    s = re.sub(r"\D", "", str(s or ""))
    if len(s) == 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    if len(s) == 7:
        return f"{int(s[:3]) + 1911}-{s[3:5]}-{s[5:]}"
    return ""


def num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except Exception:
        return None


def r2(x, n=2):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(x, n)


# ---------------------------------------------------------------- 指數
CARDS = [("^TWII", "台灣加權"), ("TSM", "台積電 ADR"), ("^SOX", "費城半導體"), ("^GSPC", "S&P 500"),
         ("^N225", "日經 225"), ("^KS11", "KOSPI"), ("^IXIC", "那斯達克"), ("^DJI", "道瓊工業"),
         ("TWD=X", "美元兌台幣"), ("^VIX", "VIX 恐慌指數"), ("CL=F", "WTI 原油"), ("DX-Y.NYB", "美元指數")]
KSYM = ["^TWII", "^GSPC", "^N225", "^KS11"]


def yahoo(sym, rng):
    q = urllib.parse.quote(sym)
    for host in ("query1", "query2"):
        j = http(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range={rng}&interval=1d", tries=2)
        try:
            r = j["chart"]["result"][0]
            ts, qt = r["timestamp"], r["indicators"]["quote"][0]
            off = r["meta"].get("gmtoffset", 0)
            rows = []
            for i, t in enumerate(ts):
                o, h, l, c = qt["open"][i], qt["high"][i], qt["low"][i], qt["close"][i]
                if c is None:
                    continue
                d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).strftime("%Y-%m-%d")
                o = o if o is not None else c
                rows.append([d, r2(o), r2(max(h or c, o, c)), r2(min(l or c, o, c)), r2(c)])
            # Yahoo 有時當天日 K 的收盤是空的，最新價只放在 meta：補成當天這根
            meta = r["meta"]
            mp, mt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
            if mp and mt:
                md = dt.datetime.fromtimestamp(mt + off, dt.timezone.utc).strftime("%Y-%m-%d")
                if not rows or md > rows[-1][0]:
                    hi, lo = meta.get("regularMarketDayHigh") or mp, meta.get("regularMarketDayLow") or mp
                    rows.append([md, r2(rows[-1][4] if rows else mp), r2(max(hi, mp)), r2(min(lo, mp)), r2(mp)])
            # 同一天重複（盤中）只留最後一筆
            out = {}
            for x in rows:
                out[x[0]] = x
            return [out[k] for k in sorted(out)]
        except Exception:
            continue
    return None


def indices(old):
    cards, ks = [], {}
    for sym, name in CARDS:
        rows = yahoo(sym, "1y" if sym in KSYM else "1mo")
        if not rows or len(rows) < 2:
            prev = next((c for c in old.get("idx", []) if c[0] == sym), None)
            if prev:
                cards.append(prev)
            if sym in KSYM and sym in old.get("k", {}):
                ks[sym] = old["k"][sym]
            continue
        a, b = rows[-1], rows[-2]
        cards.append([sym, name, a[4], r2(a[4] - b[4]), r2((a[4] / b[4] - 1) * 100), a[0]])
        if sym in KSYM:
            ks[sym] = rows
        time.sleep(1)
    return cards, ks


# ---------------------------------------------------------------- 讀本地資料
def load_all():
    uni = jload(os.path.join(D, "universe.json"), {"s": []})["s"]
    names = {c: n for c, n, *_ in uni}
    summ = jload(os.path.join(D, "summary.json"), {"stocks": {}})
    stocks, chips = {}, {}
    for p in glob.glob(os.path.join(D, "stock", "*.json")):
        c = os.path.basename(p)[:-5]
        j = jload(p)
        if j and j.get("ds"):
            stocks[c] = j
    for p in glob.glob(os.path.join(D, "chip", "*.json")):
        c = os.path.basename(p)[:-5]
        if c.startswith("_"):
            continue
        j = jload(p)
        if j:
            chips[c] = j
    return names, summ, stocks, chips


def themes_from_index():
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    th = json.loads(re.search(r"const THEMES=(\[.*?\]);</script>", html, re.S).group(1))
    m = re.search(r"const CONCEPTS=(\[.*?\]);</script>", html, re.S)
    cc = json.loads(m.group(1)) if m else []
    groups = {}
    for t in th:
        groups[t["id"]] = sorted({s["code"] for tr in t["tiers"] for s in tr["stocks"]})
    for c in cc:
        groups.setdefault(c["id"], sorted({x[0] for x in c["s"]}))
    return groups


# ---------------------------------------------------------------- 指標
def sma(a, n, i=None):
    i = len(a) - 1 if i is None else i
    if i + 1 < n:
        return None
    s = a[i + 1 - n:i + 1]
    return sum(s) / n


def sma_series(a, n):
    out, s = [None] * len(a), 0.0
    for i, x in enumerate(a):
        s += x
        if i >= n:
            s -= a[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema_series(a, n):
    out, k, e = [], 2 / (n + 1), None
    for x in a:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def kd_series(h, l, c, n=9):
    K, Dd, k, d = [], [], 50.0, 50.0
    for i in range(len(c)):
        lo, hi = min(l[max(0, i - n + 1):i + 1]), max(h[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi == lo else (c[i] - lo) / (hi - lo) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        K.append(k)
        Dd.append(d)
    return K, Dd


def rsi_series(c, n=14):
    out = [None] * len(c)
    if len(c) <= n:
        return out
    g = sum(max(c[i] - c[i - 1], 0) for i in range(1, n + 1)) / n
    ls = sum(max(c[i - 1] - c[i], 0) for i in range(1, n + 1)) / n
    out[n] = 100 if ls == 0 else 100 - 100 / (1 + g / ls)
    for i in range(n + 1, len(c)):
        ch = c[i] - c[i - 1]
        g = (g * (n - 1) + max(ch, 0)) / n
        ls = (ls * (n - 1) + max(-ch, 0)) / n
        out[i] = 100 if ls == 0 else 100 - 100 / (1 + g / ls)
    return out


def bb_series(c, n=20, k=2):
    up, lo, bw = [None] * len(c), [None] * len(c), [None] * len(c)
    for i in range(n - 1, len(c)):
        s = c[i + 1 - n:i + 1]
        m = sum(s) / n
        sd = math.sqrt(sum((x - m) ** 2 for x in s) / n)
        up[i], lo[i] = m + k * sd, m - k * sd
        bw[i] = (2 * k * sd) / m if m else None
    return up, lo, bw


def dmi_series(h, l, c, n=14):
    L = len(c)
    pdi, mdi, adx = [None] * L, [None] * L, [None] * L
    if L < 2 * n + 2:
        return pdi, mdi, adx
    tr, pdm, mdm = [0.0] * L, [0.0] * L, [0.0] * L
    for i in range(1, L):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm[i] = up if up > dn and up > 0 else 0.0
        mdm[i] = dn if dn > up and dn > 0 else 0.0
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr, ap, am = sum(tr[1:n + 1]), sum(pdm[1:n + 1]), sum(mdm[1:n + 1])
    dx = [None] * L
    for i in range(n, L):
        if i > n:
            atr = atr - atr / n + tr[i]
            ap = ap - ap / n + pdm[i]
            am = am - am / n + mdm[i]
        if atr <= 0:
            continue
        p, m = 100 * ap / atr, 100 * am / atr
        pdi[i], mdi[i] = p, m
        dx[i] = 0 if p + m == 0 else 100 * abs(p - m) / (p + m)
    first = [x for x in dx[n:2 * n] if x is not None]
    if len(first) < n:
        return pdi, mdi, adx
    a = sum(first) / n
    adx[2 * n - 1] = a
    for i in range(2 * n, L):
        if dx[i] is None:
            continue
        a = (a * (n - 1) + dx[i]) / n
        adx[i] = a
    return pdi, mdi, adx


def cross(a, b, up=True):
    if len(a) < 2 or None in (a[-1], a[-2], b[-1], b[-2]):
        return False
    return (a[-2] <= b[-2] and a[-1] > b[-1]) if up else (a[-2] >= b[-2] and a[-1] < b[-1])


def pct(a, b):
    return None if not b else (a / b - 1) * 100


# ---------------------------------------------------------------- 條件選股
def tech(code, j, last_date):
    """回傳 {條件: 指標}，只算最後一根是 last_date 的股票。"""
    if j["ds"][-1] != last_date or len(j["d"]) < 61:
        return None, None
    o = [x[0] for x in j["d"]]
    h = [x[1] for x in j["d"]]
    l = [x[2] for x in j["d"]]
    c = [x[3] for x in j["d"]]
    v = [x[4] for x in j["d"]]
    n = len(c)
    ma = {k: sma_series(c, k) for k in (5, 10, 20, 60, 240)}
    dif = [a - b for a, b in zip(ema_series(c, 12), ema_series(c, 26))]
    sig = ema_series(dif, 9)
    K, Dd = kd_series(h, l, c)
    rsi = rsi_series(c)
    bu, bl, bw = bb_series(c)
    pdi, mdi, adx = dmi_series(h, l, c)
    v20 = sum(v[-21:-1]) / 20 if n >= 21 else None
    vr = v[-1] / v20 if v20 else None
    cc = c[-1]
    res = {}

    def bias(base):
        return pct(cc, base) if base else None

    if cross(dif, sig):
        res["macd_turn_positive"] = vr
    if cross(dif, sig, False):
        res["macd_turn_negative"] = vr
    if cross(K, Dd) and Dd[-2] < 30:
        res["kd_low_turn_up"] = K[-1]
    if cross(K, Dd, False) and Dd[-2] >= 70:
        res["kd_high_turn_down"] = K[-1]
    for k, up_id, dn_id in ((20, "ma20_reclaim", "ma20_lost"), (60, "ma60_reclaim", "ma60_lost"), (240, "ma240_reclaim", "ma240_lost")):
        if cross(c, ma[k]):
            res[up_id] = bias(ma[k][-1])
        if cross(c, ma[k], False):
            res[dn_id] = bias(ma[k][-1])

    def stacked(i, order):
        vals = [ma[k][i] for k in order]
        return None not in vals and all(vals[x] > vals[x + 1] for x in range(len(vals) - 1))

    if ma[240][-1] is not None:
        bull = stacked(-1, (5, 20, 60, 240))
        if bull:
            res["ma_bull_aligned"] = bias(ma[240][-1])
            if not stacked(-2, (5, 20, 60, 240)):
                res["ma_bull_align_start"] = bias(ma[240][-1])
        if stacked(-1, (240, 60, 20, 5)):
            res["ma_bear_aligned"] = bias(ma[240][-1])
    if vr and vr >= 1.5 and cc >= max(c[-20:]):
        res["volume_breakout"] = vr
    for w, hid, lid in ((60, "high_60d", "low_60d"), (240, "high_240d", "low_240d")):
        if n >= w + 1:
            if cc >= max(c[-w:]):
                res[hid] = pct(cc, c[-w - 1])
            if cc <= min(c[-w:]):
                res[lid] = pct(cc, c[-w - 1])
    if cross(c, bu):
        res["bb_upper_break"] = bias(bu[-1])
    if cross(c, bl, False):
        res["bb_lower_break"] = bias(bl[-1])
    if rsi[-2] is not None and rsi[-1] is not None:
        if rsi[-2] < 30 <= rsi[-1]:
            res["rsi_oversold_rebound"] = rsi[-2]
        if rsi[-2] >= 70 > rsi[-1]:
            res["rsi_overbought_drop"] = rsi[-2]
    # 回後買上漲：近 20 日高點比 60 日低點高 15% 以上，之後回檔 5～20%，仍在季線上，今天上漲 2% 以上且收盤站上昨天高點
    if n >= 61 and ma[60][-1]:
        hi20 = max(c[-21:-1])
        lo60 = min(c[-61:-1])
        pull = (min(c[-6:-1]) / hi20 - 1) if hi20 else 0
        if hi20 >= lo60 * 1.15 and -0.20 <= pull <= -0.05 and cc > ma[60][-1] and cc / c[-2] - 1 >= 0.02 and cc > h[-2]:
            res["pullback_buy"] = pct(cc, c[-2])
    # 盤整突破：前 20 日收盤區間在 12% 內，今天收盤突破區間高點且量增 1.3 倍
    if n >= 22:
        rh, rl = max(c[-21:-1]), min(c[-21:-1])
        if rl and rh / rl - 1 <= 0.12 and cc > rh and vr and vr >= 1.3:
            res["range_breakout"] = pct(cc, rh)
    if cross(pdi, mdi) and adx[-1] is not None and adx[-1] > 25 and ma[20][-1] and cc > ma[20][-1]:
        res["dmi_golden_above_ma20"] = adx[-1]
    rngp = (cc - l[-1]) / (h[-1] - l[-1]) if h[-1] > l[-1] else None
    if vr and vr >= 2 and rngp is not None:
        if rngp >= 0.67 and cc / c[-2] - 1 >= 0.04:
            res["volume_spike_strong"] = vr
        if rngp <= 0.33 and cc < o[-1]:
            res["volume_spike_weak"] = vr
    bws = [x for x in bw[-100:] if x is not None]
    if len(bws) >= 100 and bw[-1] <= min(bws):
        res["band_narrowest"] = bw[-1] * 100
    mm = [ma[k][-1] for k in (5, 10, 20, 60)]
    if None not in mm and min(mm) > 0 and (max(mm) / min(mm) - 1) <= 0.02:
        res["ma_converged"] = (max(mm) / min(mm) - 1) * 100
    v5 = sum(v[-5:]) / 5
    if v20 and v5 >= 5 and v20 >= 15 and v5 / v20 <= 0.6:
        hi, lo = max(c[-20:]), min(c[-20:])
        if hi > lo and (cc - lo) / (hi - lo) <= 0.35:
            res["volume_dry_up"] = v5 / v20 * 100

    def score(i):
        def ret(k):
            return c[i] / c[i - k] - 1 if n + i - k >= 0 and c[i - k] else None
        parts = [(0.4, ret(63)), (0.2, ret(126)), (0.2, ret(189)), (0.2, ret(252))]
        if parts[0][1] is None or parts[1][1] is None:
            return None
        w = sum(a for a, b in parts if b is not None)
        return sum(a * b for a, b in parts if b is not None) / w

    return res, (score(-1), score(-2), v20 or 0)


def chip_rows(j, last_n=None):
    rows = [r for r in j.get("d", []) if len(r) >= 14]
    return rows[-last_n:] if last_n else rows


def chip_cond(code, j, closes, last_chip):
    rows = chip_rows(j)
    if not rows or rows[-1][0] != last_chip:
        return {}, None
    f = [r[2] for r in rows]
    t = [r[4] for r in rows]
    d = [r[6] for r in rows]
    # 資券、借券、外資持股可能晚一天才補上（欄位是 None），只用有值的那幾天
    mrows = [r for r in rows if r[7] is not None and r[8] is not None]
    mb = [r[7] for r in mrows]
    sb = [r[8] for r in mrows]
    sbl = [r[9] for r in rows if r[9] is not None]
    fr = [r[13] for r in rows if r[13] is not None]
    res = {}

    def streak(a, days, tot, buy):
        s = a[-days:]
        if len(s) < days:
            return None
        ok = all(x > 0 for x in s) if buy else all(x < 0 for x in s)
        tt = sum(s)
        return tt if ok and (tt >= tot if buy else tt <= -tot) else None

    x = streak(t, 3, 300, True)
    if x is not None:
        res["trust_buy_streak"] = x
    x = streak(t, 3, 300, False)
    if x is not None:
        res["trust_sell_streak"] = x
    x = streak(f, 5, 1000, True)
    if x is not None:
        res["foreign_buy_streak"] = x
    x = streak(f, 5, 1000, False)
    if x is not None:
        res["foreign_sell_streak"] = x
    if len(t) >= 4 and t[-1] >= 100 and sum(t[-4:-1]) < 0:
        res["trust_turn_buy"] = t[-1]
    if min(f[-1], t[-1], d[-1]) >= 100:
        res["all_inst_buy"] = f[-1] + t[-1] + d[-1]
    if max(f[-1], t[-1], d[-1]) <= -100:
        res["all_inst_sell"] = f[-1] + t[-1] + d[-1]

    def blocks(a, tot, buy):
        if len(a) < 15:
            return None
        bs = [sum(a[-15:-10]), sum(a[-10:-5]), sum(a[-5:])]
        s = sum(bs)
        if buy and all(b > 0 for b in bs) and s >= tot:
            return s
        if not buy and all(b < 0 for b in bs) and s <= -tot:
            return s
        return None

    for a, tot, bid, sid in ((f, 3000, "foreign_accumulate", "foreign_distribute"), (t, 900, "trust_accumulate", "trust_distribute")):
        x = blocks(a, tot, True)
        if x is not None:
            res[bid] = x
        x = blocks(a, tot, False)
        if x is not None:
            res[sid] = x
    dates = [r[0] for r in mrows]
    cl = [closes.get(dd) for dd in dates]

    def chg(a, k):
        return a[-1] / a[-1 - k] - 1 if len(a) > k and a[-1 - k] else None

    m5 = chg(mb, 5)
    c5 = chg(cl, 5) if None not in cl[-6:] else None
    c3 = chg(cl, 3) if None not in cl[-4:] else None
    if m5 is not None and m5 <= -0.05 and c5 is not None and c5 >= 0:
        res["margin_down_price_firm"] = m5 * 100
    if mb and mb[-1] >= 500:
        win = [(s / m) for s, m in zip(sb[-20:], mb[-20:]) if m]
        if win and len(win) >= 5 and win[-1] >= max(win) and win[-1] > 0:
            res["short_ratio_high"] = win[-1] * 100
    if len(fr) >= 6 and fr[-1] > max(fr[:-1]) and not (fr[-2] >= max(fr[:-2])):
        res["foreign_ratio_up"] = fr[-1]
    s5 = chg(sbl, 5)
    if s5 is not None and s5 >= 0.3 and sbl[-1] >= 200:
        res["sbl_surge"] = s5 * 100
    if m5 is not None and m5 >= 0.2 and mb[-1] >= 1000:
        res["margin_surge"] = m5 * 100
    # 融資維持率估算：成本用融資增加那幾天的收盤價加權（沒有增加就用期間均價），維持率＝收盤 ÷（成本 × 0.6）
    mr = None
    pairs = [(mb[i] - mb[i - 1], cl[i]) for i in range(1, len(mb)) if cl[i] and mb[i] > mb[i - 1]]
    known = [x for x in cl if x]
    if mb and mb[-1] > 0 and known:
        cost = sum(a * b for a, b in pairs) / sum(a for a, b in pairs) if pairs else sum(known) / len(known)
        # 籌碼歷史不到 60 天時，不足的部分用近 60 日均價補（融資成本通常分散在更長的期間）
        if len(mb) < 60:
            px = [v for _, v in sorted(closes.items())[-60:]]
            if px:
                ma60 = sum(px) / len(px)
                cost = (cost * len(mb) + ma60 * (60 - len(mb))) / 60
        series = [x / (cost * 0.6) * 100 if x else None for x in cl]
        mr = series[-1]
        if mr is not None and mr < 140 and mb[-1] >= 1000:
            res["margin_ratio_low"] = mr
        low5 = [x for x in series[-5:] if x is not None]
        if low5 and min(low5) < 130 and m5 is not None and m5 <= -0.05 and c3 is not None and c3 >= 0:
            res["margin_washout"] = m5 * 100
        mr = (mr, mb[-1], cost, series[-2] if len(series) >= 2 else None)
    # 集保：大戶（千張以上）人數、散戶（50 張以下）人數，連兩週
    hs = j.get("h") or []
    if len(hs) >= 3:
        big = [x[1][14] for x in hs[-3:]]
        ret = [sum(x[1][:8]) for x in hs[-3:]]
        db = [big[1] - big[0], big[2] - big[1]]
        dr = [ret[1] - ret[0], ret[2] - ret[1]]
        if all(x > 0 for x in db) and sum(db) >= 3 and all(x < 0 for x in dr):
            res["big_up_retail_down"] = sum(db)
        if all(x < 0 for x in db) and sum(db) <= -3 and all(x > 0 for x in dr):
            res["big_down_retail_up"] = sum(db)
    return res, mr


def fundamentals(summ, stocks, mops_conf):
    res = {}
    # 月營收：只看全市場最新的月份
    latest = max((j["rev"][-1][0] for j in stocks.values() if j.get("rev")), default="")
    for code, j in stocks.items():
        rv = j.get("rev") or []
        if len(rv) < 13 or rv[-1][0] != latest:
            continue
        m = {a: b for a, b in rv}
        months = [a for a, _ in rv]

        def yoy(ym):
            y, mm = ym.split("/")
            prev = m.get(f"{int(y) - 1}/{mm}")
            return (m[ym] / prev - 1) * 100 if prev and prev > 0 else None

        y0 = yoy(latest)
        last12 = [b for _, b in rv[-12:]]
        if len(last12) == 12 and y0 is not None:
            if rv[-1][1] >= max(last12):
                res.setdefault("revenue_high_12m", {})[code] = y0
            if rv[-1][1] <= min(last12):
                res.setdefault("revenue_low_12m", {})[code] = y0
        if y0 is not None:
            if y0 >= 20:
                res.setdefault("revenue_yoy_20", {})[code] = y0
            if y0 <= -20:
                res.setdefault("revenue_yoy_down_20", {})[code] = y0
        ys = [yoy(x) for x in months[-3:]]
        if None not in ys:
            if all(x > 0 for x in ys):
                res.setdefault("revenue_yoy_3m", {})[code] = y0
            if all(x < 0 for x in ys):
                res.setdefault("revenue_yoy_down_3m", {})[code] = y0
    # 季報：只看全市場最新的一季
    fins = {}
    for p in glob.glob(os.path.join(D, "fin", "*.json")):
        j = jload(p)
        if j and j.get("q"):
            fins[os.path.basename(p)[:-5]] = j["q"]
    epsq = max((q[-1][0] for q in fins.values()), default="")
    for code, q in fins.items():
        if q[-1][0] != epsq or len(q) < 5:
            continue
        cur, prev, ly = q[-1], q[-2], q[-5]
        e, ep, ey = cur[8], prev[8], ly[8]
        if e is None or ey is None:
            continue
        if e > ey and e > 0:
            res.setdefault("eps_yoy_up", {})[code] = e
        if ey > 0 and e < ey:
            res.setdefault("eps_yoy_down", {})[code] = (e / ey - 1) * 100
        last8 = [x[8] for x in q[-8:] if x[8] is not None]
        if len(last8) >= 8 and e > 0 and e >= max(last8):
            res.setdefault("eps_record_high", {})[code] = e
        if ep is not None and e > 0 and ep < 0:
            res.setdefault("eps_turnaround", {})[code] = e
        if ep is not None and e < 0 and ep > 0:
            res.setdefault("eps_turn_loss", {})[code] = e

        def mg(r):
            if not r[1] or None in (r[2], r[3], r[7]):
                return None
            return [r[2] / r[1] * 100, r[3] / r[1] * 100, r[7] / r[1] * 100]

        a, b = mg(cur), mg(ly)
        if a and b:
            dd = [x - y for x, y in zip(a, b)]
            if all(x > 0 for x in dd):
                res.setdefault("margins_all_up", {})[code] = dd[1]
            if all(x < 0 for x in dd):
                res.setdefault("margins_all_down", {})[code] = dd[1]
    for code, x in summ.get("stocks", {}).items():
        if x.get("dy") and x["dy"] >= 5 and not code.startswith("00"):
            res.setdefault("dividend_yield_high", {})[code] = x["dy"]
    return res, latest, epsq


# ---------------------------------------------------------------- 事件
def week_range(d, nxt=False):
    mon = d - dt.timedelta(days=d.weekday())
    if nxt:
        mon += dt.timedelta(days=7)
    return mon, mon + dt.timedelta(days=4)


def events(names, chips, old):
    ev = {}
    # 除權息預告
    exd = []
    for r in http(f"{TW}/exchangeReport/TWT48U_ALL") or []:
        exd.append([str(r.get("Code", "")).strip(), roc(r.get("Date")), str(r.get("Exdividend", "")).strip(), num(r.get("CashDividend"))])
    for r in http(f"{OT}/tpex_exright_prepost") or []:
        exd.append([str(r.get("SecuritiesCompanyCode", "")).strip(), roc(r.get("ExRrightsExDividendDate")),
                    str(r.get("ExRrightsExDividend", "")).replace("除", "").strip(), num(r.get("CashDividend"))])
    ev["exd"] = [x for x in exd if x[0] and x[1]] or old.get("ev", {}).get("exd", [])
    # 停券（融券回補）
    sh = []
    for r in http(f"{TW}/exchangeReport/BFI84U") or []:
        sh.append([str(r.get("Code", "")).strip(), str(r.get("Name", "")).strip(), roc(r.get("StartDate")), roc(r.get("EndDate")), str(r.get("Reason", "")).strip()])
    for r in http(f"{OT}/tpex_margin_trading_term") or []:
        sh.append([str(r.get("SecuritiesCompanyCode", "")).strip(), str(r.get("CompanyName", "")).strip(), roc(r.get("ShortSaleSuspensionStartDate")),
                   roc(r.get("ShortSaleSuspensionEndDate")), str(r.get("Reason", "")).strip()])
    out = []
    for c, n, a, b, why in sh:
        if not c or not a or b < TODAY.isoformat():
            continue
        rows = chip_rows(chips.get(c, {}))
        sb = rows[-1][8] if rows else None
        mb = rows[-1][7] if rows else None
        out.append([c, n or names.get(c, ""), a, b, why or "—", sb, r2(sb / mb * 100, 1) if sb and mb else None])
    out.sort(key=lambda x: (x[2], -(x[5] or 0)))
    ev["short"] = out if sh else old.get("ev", {}).get("short", [])
    # 暫停交易
    halt = []
    for r in http(f"{TW}/exchangeReport/TWTAWU") or []:
        c = str(r.get("Code", "")).strip()
        if c:
            halt.append([c, str(r.get("Name", "")).strip(), roc(r.get("TradingHaltDate")), roc(r.get("TradingResumptionDate")), "暫停交易"])
    for r in http(f"{OT}/tpex_spendi_today") or []:
        c = str(r.get("SecuritiesCompanyCode", "")).strip()
        if c:
            halt.append([c, str(r.get("CompanyName", "")).strip(), roc(r.get("暫停交易")) or roc(r.get("Date")), roc(r.get("恢復交易")), "暫停交易"])
    ev["halt"] = halt
    # 股東會：未來 30 天內開會
    agm = []
    lim = (TODAY + dt.timedelta(days=30)).isoformat()
    for r in http(f"{TW}/opendata/t187ap38_L") or []:
        d = roc(r.get("股東常(臨時)會日期-日期"))
        if d and TODAY.isoformat() <= d <= lim:
            agm.append([str(r.get("公司代號", "")).strip(), str(r.get("公司名稱", "")).strip(), d, str(r.get("股東常(臨時)會日期-常或臨時", "")).strip()])
    agm = sorted({(a[0], a[2]): a for a in agm}.values(), key=lambda x: x[2])
    ev["agm"] = agm or old.get("ev", {}).get("agm", [])
    # 內部人轉讓申報（最近 7 天出表）
    ins = []
    since = (TODAY - dt.timedelta(days=7)).isoformat()
    for c, j in chips.items():
        for t in j.get("tr") or []:
            if t[0] >= since:
                ins.append([c, names.get(c, ""), *t])
    ins.sort(key=lambda x: (x[2], x[6]), reverse=True)
    ev["ins"] = ins[:300]
    # 重大訊息：最新一個公告日（含法說會日期）
    allm, conf = [], {}
    for p in glob.glob(os.path.join(D, "mops", "*.json")):
        c = os.path.basename(p)[:-5]
        j = jload(p, {})
        for a in j.get("a", []):
            allm.append([c, names.get(c, ""), *a])
            if "法說" in a[2] or "法人說明會" in a[2]:
                m = re.search(r"召開法人說明會之日期[：:]\s*(\d{2,3})/(\d{1,2})/(\d{1,2})", a[4] or "")
                if m:
                    d = f"{int(m.group(1)) + 1911}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                    conf.setdefault(c, set()).add(d)
    lastd = max((x[2] for x in allm), default="")
    ev["mops"] = sorted([x for x in allm if x[2] == lastd], key=lambda x: x[3], reverse=True)
    ev["md"] = lastd
    return ev, conf


# ---------------------------------------------------------------- 主程式
def topics_from_index():
    """96 個細分題材（index.html 的 TOPICS），id 前面加 tp:，跟網頁的寫法一樣"""
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    t = json.loads(re.search(r"const TOPICS=(\{.*?\});", html, re.S).group(1))
    return {"tp:" + x["id"]: sorted({c for c, *_ in x["s"]}) for x in t["t"]}


def main():
    old = jload(OUT, {}) or {}
    names, summ, stocks, chips = load_all()
    groups = themes_from_index()
    out = {"u": NOW.strftime("%Y-%m-%d %H:%M")}

    if os.environ.get("FOCUS_NO_IDX"):
        out["idx"], out["k"] = old.get("idx", []), old.get("k", {})
    else:
        print("指數…")
        out["idx"], out["k"] = indices(old)

    # 最新交易日：K 線檔裡最多的最後日期中最大的那天
    last_date = max((j["ds"][-1] for j in stocks.values()), default="")
    chip_dates = [chip_rows(j)[-1][0] for j in chips.values() if chip_rows(j)]
    last_chip = max(chip_dates, default="")
    # 有的股票資券還沒公布（只先存三大法人，資券欄位是 None），排行與選股以有完整資料的那天為準
    print("最新收盤日", last_date, "最新籌碼日", last_chip)

    # 題材股的歷史檔若還停在前一天、summary 已有今天收盤，就在記憶體裡補上今天這根
    for code, x in summ.get("stocks", {}).items():
        j = stocks.get(code)
        if j and x.get("d") and x["d"] > j["ds"][-1] and x.get("pd") == j["ds"][-1] and x.get("c"):
            j["ds"].append(x["d"])
            j["d"].append([x.get("o") or x["c"], x.get("h") or x["c"], x.get("l") or x["c"], x["c"], x.get("v") or 0])
    last_date = max((j["ds"][-1] for j in stocks.values()), default="")
    # 流動性：近 20 日平均成交量 500 張以上的上市櫃普通股（ETF、特別股除外）
    liquid = {c for c, j in stocks.items() if re.fullmatch(r"[1-9]\d{3}", c) and len(j["d"]) >= 20
              and sum(x[4] for x in j["d"][-20:]) / 20 >= 500}
    print("最新收盤日（補上今天後）", last_date, "流動性母體", len(liquid))

    closes = {}
    for code, j in stocks.items():
        closes[code] = dict(zip(j["ds"], (x[3] for x in j["d"])))

    # ---- 技術面（流動性夠的上市櫃普通股）
    tech_res, rs_raw = {}, {}
    for code, j in stocks.items():
        if code not in liquid:
            continue
        r, sc = tech(code, j, last_date)
        if r is None:
            continue
        tech_res[code] = r
        rs_raw[code] = sc
    # RS：加權報酬在全部候選股的百分位（1～99）
    def ranks(idx):
        xs = sorted((v[idx], k) for k, v in rs_raw.items() if v[idx] is not None)
        n = len(xs)
        return {k: max(1, min(99, round((i + 1) / n * 99))) for i, (_, k) in enumerate(xs)} if n else {}
    rs1, rs2 = ranks(0), ranks(1)
    for k, r in tech_res.items():
        a, b = rs1.get(k), rs2.get(k)
        if a is not None:
            if a >= 90:
                r["rs_leader"] = a
            if a < 10:
                r["rs_laggard"] = a
            if b is not None and a >= 80 > b:
                r["rs_turn_strong"] = a

    # ---- 籌碼面（條件只算選股母體；融資維持率算全市場）
    last_mg = max((x[0] for j in chips.values() for x in chip_rows(j)[-3:] if x[7] is not None), default="")
    chip_res = {}
    num_, den_, pnum, pden, lo, mid, cnt = 0, 0, 0, 0, 0, 0, 0
    for code, j in chips.items():
        if code.startswith("00"):
            continue
        r, mr = chip_cond(code, j, closes.get(code, {}), last_chip)
        if code in tech_res:
            chip_res[code] = r
        if not mr or mr[0] is None:
            continue
        ratio, bal, cost, prev = mr
        if bal < 1:
            continue
        cnt += 1
        num_ += ratio * cost * 0.6 * bal
        den_ += cost * 0.6 * bal
        if prev is not None:
            pnum += prev * cost * 0.6 * bal
            pden += cost * 0.6 * bal
        if bal >= 100:
            if ratio < 130:
                lo += 1
            elif ratio < 150:
                mid += 1
    out["mr"] = {"d": last_mg, "v": r2(num_ / den_, 1) if den_ else None, "pv": r2(pnum / pden, 1) if pden else None,
                 "lo": lo, "mid": mid, "n": cnt} if den_ else old.get("mr")

    # ---- 基本面與事件
    print("事件…")
    ev, conf = events(names, chips, old)
    fund, rev_m, epsq = fundamentals(summ, stocks, conf)
    ev_dates = {}
    tw0, tw1 = week_range(TODAY)
    nw0, nw1 = week_range(TODAY, True)
    for c, d, kind, cash in ev.pop("exd"):
        if c.startswith("00"):
            continue
        dd = dt.date.fromisoformat(d)
        key = "exdiv_this_week" if tw0 <= dd <= tw1 and dd >= TODAY else "exdiv_next_week" if nw0 <= dd <= nw1 else None
        if key:
            ev_dates.setdefault(key, {})[c] = d
            fund.setdefault(key, {})[c] = cash
    for c, ds in conf.items():
        for d in ds:
            dd = dt.date.fromisoformat(d)
            if nw0 <= dd <= nw1:
                ev_dates.setdefault("conference_next_week", {})[c] = d
                fund.setdefault("conference_next_week", {})[c] = None

    # ---- 合併條件結果
    S = {}
    for src in (tech_res, chip_res):
        for code, r in src.items():
            for k, v in r.items():
                S.setdefault(k, []).append([code, r2(v)])
    for k, m in fund.items():
        for code, v in m.items():
            if code in liquid:
                S.setdefault(k, []).append([code, r2(v)])
    for k in [k for k in ev_dates]:
        ev_dates[k] = {c: d for c, d in ev_dates[k].items() if c in liquid}
    for k, arr in S.items():
        asc = k in ("rs_laggard", "low_60d", "low_240d", "band_narrowest", "ma_converged", "volume_dry_up", "margin_ratio_low",
                    "revenue_low_12m", "revenue_yoy_down_20", "revenue_yoy_down_3m", "eps_yoy_down", "eps_turn_loss", "margins_all_down",
                    "trust_sell_streak", "foreign_sell_streak", "all_inst_sell", "foreign_distribute", "trust_distribute",
                    "margin_down_price_firm", "margin_washout", "big_down_retail_up", "ma20_lost", "ma60_lost", "ma240_lost", "bb_lower_break",
                    "kd_high_turn_down", "macd_turn_negative")
        arr.sort(key=lambda x: (x[1] is None, x[1] if asc else -(x[1] or 0)))
    fn = len(glob.glob(os.path.join(D, "fin", "*.json")))
    hw = max((len(j.get("h") or []) for j in chips.values()), default=0)
    out["sc"] = {"d": last_date, "cd": last_chip, "rev": rev_m, "epsq": epsq, "n": len(tech_res), "fn": fn, "hw": hw, "s": S, "ev": ev_dates}

    # ---- 題材法人
    f_by, t_by = {}, {}
    for gid, codes in groups.items():
        fs = ts = 0
        for c in codes:
            rows = chip_rows(chips.get(c, {}))
            if rows and rows[-1][0] == last_chip:
                fs += rows[-1][2]
                ts += rows[-1][4]
        f_by[gid], t_by[gid] = fs, ts
    out["th"] = {"d": last_chip, "f": f_by, "t": t_by}

    # ---- 題材籌碼排行：題材內「近 5 個交易日合計買超」的公司比例，比全市場高多少（大戶：千張大戶持股比本週增加）
    hd0 = max((j["h"][-1][0] for j in chips.values() if len(j.get("h") or []) >= 2), default="")
    buyer = {"f": {}, "t": {}, "h": {}}
    for code, j in chips.items():
        if not re.fullmatch(r"[1-9]\d{3}", code):
            continue
        rows = chip_rows(j)
        if len(rows) >= 5 and rows[-1][0] == last_chip:
            buyer["f"][code] = sum(r[2] for r in rows[-5:]) > 0
            buyer["t"][code] = sum(r[4] for r in rows[-5:]) > 0
        hs = j.get("h") or []
        if len(hs) >= 2 and hs[-1][0] == hd0:
            buyer["h"][code] = hs[-1][2][14] > hs[-2][2][14]
    # 每檔股票近 5 個交易日外資、投信合計買賣超（張），題材頁的成分股用
    ci = {}
    for code, j in chips.items():
        rows = chip_rows(j)
        if len(rows) >= 5 and rows[-1][0] == last_chip and re.fullmatch(r"[1-9]\d{3}", code):
            ci[code] = [sum(r[2] for r in rows[-5:]), sum(r[4] for r in rows[-5:])]
    out["ci"] = {"d": last_chip, "s": ci}
    tgroups = topics_from_index()
    tc = {"d": last_chip, "hd": hd0, "m": {}, "g": {}, "x": {}}
    for k, m in buyer.items():
        tc["m"][k] = r2(sum(m.values()) / len(m) * 100, 1) if m else None
        rows, skip = [], 0
        for gid, codes in tgroups.items():
            have = [c for c in codes if c in m]
            if len(have) < 8:
                skip += 1
                continue
            b = sum(m[c] for c in have)
            rows.append([gid, b, len(have), r2(b / len(have) * 100, 1)])
        rows.sort(key=lambda x: (-x[3], -x[2]))
        tc["g"][k], tc["x"][k] = rows, skip
    out["tc"] = tc

    # ---- 條件選股清單用的近 25 日收盤（小 K 線）
    sp = {}
    for arr in S.values():
        for code, _ in arr:
            if code not in sp and code in stocks:
                sp[code] = [x[3] for x in stocks[code]["d"][-25:]]
    for m in ev_dates.values():
        for code in m:
            if code not in sp and code in stocks:
                sp[code] = [x[3] for x in stocks[code]["d"][-25:]]
    out["sp"] = sp

    # ---- 市場數據排行
    rk = {"d": last_chip, "md": last_mg}
    lst = []
    for code, j in chips.items():
        rows = chip_rows(j)
        if not rows or rows[-1][0] != last_chip or code.startswith("00"):
            continue
        r = rows[-1]
        mr_ = [x for x in rows if x[7] is not None and x[8] is not None]
        dm = ds = None
        if len(mr_) >= 2 and mr_[-1][0] == last_mg:
            dm, ds = mr_[-1][7] - mr_[-2][7], mr_[-1][8] - mr_[-2][8]
        lst.append((code, r[2], r[4], dm, ds))

    def top(idx, rev=True, n=20):
        xs = [(x[0], x[idx]) for x in lst if x[idx] is not None and (x[idx] > 0 if rev else x[idx] < 0)]
        xs.sort(key=lambda y: -y[1] if rev else y[1])
        return [list(x) for x in xs[:n]]

    rk["f_buy"], rk["f_sell"] = top(1), top(1, False)
    rk["t_buy"], rk["t_sell"] = top(2), top(2, False)
    rk["m_inc"], rk["m_dec"] = top(3), top(3, False)
    rk["s_inc"], rk["s_dec"] = top(4), top(4, False)
    ss = summ.get("stocks", {})
    sd = max((x.get("d", "") for x in ss.values()), default="")
    pl = []
    for code, x in ss.items():
        if code.startswith("00") or x.get("d") != sd or not x.get("pc") or not x.get("c"):
            continue
        pl.append((code, (x["c"] / x["pc"] - 1) * 100, x.get("v") or 0, x["c"] * (x.get("v") or 0) / 1e5))
    rk["pd"] = sd
    rk["up"] = [[c, r2(p), v] for c, p, v, _ in sorted([y for y in pl if y[2] >= 500], key=lambda y: -y[1])[:20]]
    rk["dn"] = [[c, r2(p), v] for c, p, v, _ in sorted([y for y in pl if y[2] >= 500], key=lambda y: y[1])[:20]]
    rk["amt"] = [[c, r2(a, 1), r2(p)] for c, p, v, a in sorted(pl, key=lambda y: -y[3])[:20]]
    big = []
    hd = ""
    for code, j in chips.items():
        hs = j.get("h") or []
        if len(hs) >= 2 and not code.startswith("00"):
            hd = max(hd, hs[-1][0])
    for code, j in chips.items():
        hs = j.get("h") or []
        if len(hs) >= 2 and hs[-1][0] == hd and not code.startswith("00"):
            a, b = hs[-1][2][14], hs[-2][2][14]
            big.append([code, r2(a - b), r2(a), hs[-1][1][14] - hs[-2][1][14]])
    big.sort(key=lambda y: -(y[1] or 0))
    rk["hd"] = hd
    rk["big"] = big[:20]
    rk["big_dn"] = sorted(big, key=lambda y: y[1] or 0)[:20]
    out["rk"] = rk

    # ---- 強勢股：日／週／月（1、5、20 個交易日）漲幅前 100 名，普通股，最後一天成交 100 張以上
    st = {"dt": last_date}
    for key, nd in (("d", 1), ("w", 5), ("m", 20)):
        arr = []
        for code, j in stocks.items():
            if not re.fullmatch(r"[1-9]\d{3}", code) or j["ds"][-1] != last_date or len(j["d"]) <= nd:
                continue
            c0, c1, v = j["d"][-1 - nd][3], j["d"][-1][3], j["d"][-1][4]
            if c0 and c1 and (v or 0) >= 100:
                arr.append([code, r2((c1 / c0 - 1) * 100, 1)])
        arr.sort(key=lambda x: -x[1])
        st[key] = arr[:100]
        if nd == 5 and len(stocks.get("2330", {}).get("ds", [])) > 5:
            st["wf"] = stocks["2330"]["ds"][-6]
        if nd == 20 and len(stocks.get("2330", {}).get("ds", [])) > 20:
            st["mf"] = stocks["2330"]["ds"][-21]
    out["st"] = st

    # ---- 大戶進出：持股 200／400／800／1000 張以上的大戶，持股比例 1～4 週變化（集保每週資料）
    lv = {"200": 10, "400": 11, "800": 13, "1000": 14}
    hds = sorted({h[0] for j in chips.values() for h in (j.get("h") or [])})
    bh = {"ds": hds[-5:], "g": {}}
    for w in range(1, 5):
        if len(hds) < w + 1:
            continue
        d1, d0 = hds[-1], hds[-1 - w]
        for th, i in lv.items():
            arr = []
            for code, j in chips.items():
                if not re.fullmatch(r"[1-9]\d{3}", code):
                    continue
                hm = {h[0]: h for h in (j.get("h") or [])}
                if d1 not in hm or d0 not in hm:
                    continue
                a, b = sum(hm[d1][2][i:]), sum(hm[d0][2][i:])
                rows = chip_rows(j)
                tot = rows[-1][12] / rows[-1][13] * 100 if rows and rows[-1][13] else 0
                arr.append([code, r2(a - b), r2(b), r2(a), round((a - b) / 100 * tot)])
            arr.sort(key=lambda x: -x[1])
            bh["g"][f"{th}_{w}"] = {"up": [x for x in arr[:50] if x[1] > 0],
                                    "dn": [x for x in sorted(arr, key=lambda x: x[1])[:50] if x[1] < 0]}
    out["bh"] = bh
    out["ev"] = ev
    save(OUT, out)
    print("條件數", len(S), "選股母體", len(tech_res), {k: len(v) for k, v in S.items()})


if __name__ == "__main__":
    main()
