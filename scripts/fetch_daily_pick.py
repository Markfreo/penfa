"""「每日焦點」題材頁：每天收盤、三大法人都出來後，挑一個題材和一家代表公司，請 Claude 對照新聞寫解析。

用法：ANTHROPIC_API_KEY=… python scripts/fetch_daily_pick.py
  - 程式先挑當天漲跌幅最大的 3 個題材（題材或概念股，至少 5 家有收盤），每個題材再篩 3 家候選公司。
  - 有 ANTHROPIC_API_KEY：Claude 用網路搜尋對照當天新聞，挑 1 個題材、1 家公司，寫標題、挑選理由與解析。
  - 沒有金鑰或 Claude 失敗：退回漲跌幅最大的題材與第一名候選，不寫解析（之後再跑會補上）。
  - 三大法人還沒出來（籌碼最新日不是收盤日）就不動作。
  - 當天已經有 Claude 解析就不重跑；加 --force 可強制重跑。

輸出 data/daily.json：{"u": 更新時間, "days": {"YYYY-MM-DD": {…}}}，保留最近 30 個交易日。
"""
import datetime as dt
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, save  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime.now(TZ)
D = os.path.join(ROOT, "data")
OUT = os.path.join(D, "daily.json")
MODEL = "claude-opus-5-5"
KEEP = 30


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def r2(x, n=2):
    return None if x is None else round(x, n)


def load_groups():
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    th = json.loads(re.search(r"const THEMES=(\[.*?\]);</script>", html, re.S).group(1))
    m = re.search(r"const CONCEPTS=(\[.*?\]);</script>", html, re.S)
    cc = json.loads(m.group(1)) if m else []
    g = {}
    for t in th:
        info = {}
        for tr in t["tiers"]:
            for s in tr["stocks"]:
                info.setdefault(s["code"], {"n": s["name"], "tier": tr["name"], "role": s.get("role", "")})
        g[t["id"]] = {"name": t["name"], "desc": t.get("desc", ""), "s": info, "theme": True}
    for c in cc:
        if c["id"] in g:
            continue
        g[c["id"]] = {"name": c["name"], "desc": "", "s": {x[0]: {"n": x[1], "tier": "", "role": ""} for x in c["s"]}, "theme": False}
    return g


def chip_last(j, day):
    """回傳 (外資, 投信, 自營) 當天買賣超張數，沒有當天資料回傳 None。"""
    rows = [r for r in (j or {}).get("d", []) if len(r) >= 14]
    if not rows or rows[-1][0] != day:
        return None
    r = rows[-1]
    return r[2], r[4], r[6]


def big_week(j):
    hs = (j or {}).get("h") or []
    if len(hs) < 2:
        return None
    return r2(hs[-1][2][14] - hs[-2][2][14])


def week_ret(code, c):
    j = jload(os.path.join(D, "stock", code + ".json"))
    if not j or len(j.get("d", [])) < 6:
        return None
    closes = [x[3] for x in j["d"]]
    # 歷史檔可能還沒補上今天：最後一根若不是今天收盤，就以今天收盤對 5 根前
    base = closes[-6] if abs(closes[-1] - c) < 1e-9 else closes[-5]
    return r2((c / base - 1) * 100) if base else None


def build(day, summ, chips, groups):
    ss = summ.get("stocks", {})

    def q(code):
        x = ss.get(code)
        if not x or x.get("d") != day or not x.get("c") or not x.get("pc"):
            return None
        return x

    stats = []
    for gid, g in groups.items():
        xs = [(c, q(c)) for c in g["s"]]
        xs = [(c, x) for c, x in xs if x]
        if len(xs) < 5:
            continue
        ps = [(x["c"] / x["pc"] - 1) * 100 for _, x in xs]
        m1 = [x["r1m"] for _, x in xs if x.get("r1m") is not None]
        tb = sum(1 for c, _ in xs if (chip_last(chips.get(c), day) or (0, 0, 0))[1] > 0)
        stats.append({"id": gid, "name": g["name"], "n": len(xs), "up": sum(p > 0 for p in ps), "dn": sum(p < 0 for p in ps),
                      "pct": r2(sum(ps) / len(ps)), "m1": r2(sum(m1) / len(m1)) if m1 else None, "tb": tb})
    stats.sort(key=lambda s: -abs(s["pct"]))
    # 同一群公司常同時出現在題材與概念股：挑前 3 個時，和已選的重疊過半就跳過
    top = []
    for s in stats:
        cs = set(groups[s["id"]]["s"])
        if any(len(cs & set(groups[t["id"]]["s"])) > len(cs) / 2 for t in top):
            continue
        top.append(s)
        if len(top) == 3:
            break

    def stock_row(gid, code):
        x = q(code)
        info = groups[gid]["s"][code]
        cl = chip_last(chips.get(code), day)
        return {"k": code, "n": info["n"], "tier": info["tier"], "role": info["role"],
                "pct": r2((x["c"] / x["pc"] - 1) * 100), "c": x["c"], "w1": week_ret(code, x["c"]),
                "amt": r2(x["c"] * (x.get("v") or 0) / 1e5, 1),
                "f": cl[0] if cl else None, "t": cl[1] if cl else None, "dl": cl[2] if cl else None,
                "h": big_week(chips.get(code))}

    for s in top:
        rows = [stock_row(s["id"], c) for c in groups[s["id"]]["s"] if q(c)]
        rows.sort(key=lambda r: -(r["pct"] or 0))
        s["peers"] = rows
        # 候選：至少一個法人買超，依成交金額排；不足 3 家用成交金額補
        buy = sorted([r for r in rows if any((r[k] or 0) > 0 for k in ("f", "t", "dl"))], key=lambda r: -(r["amt"] or 0))
        rest = sorted([r for r in rows if r not in buy], key=lambda r: -(r["amt"] or 0))
        s["cand"] = (buy + rest)[:3]
    return top


def news_for(top, groups):
    since = (NOW - dt.timedelta(hours=36)).strftime("%Y-%m-%d %H:%M")
    lines = []
    fn = jload(os.path.join(D, "focus_news.json"), {}) or {}
    days = fn.get("days", {})
    if days:
        ids = {s["id"] for s in top}
        for it in days[max(days)]:
            if set(it.get("g") or []) & ids:
                lines.append(f"- 產業焦點｜{it['d']}｜{it['s']}｜{it['t']}：{it['m']}")
    for s in top:
        for r in s["cand"]:
            j = jload(os.path.join(D, "news", r["k"] + ".json"), {}) or {}
            for a in j.get("a", [])[:30]:
                if a[0] >= since:
                    lines.append(f"- {r['n']}（{r['k']}）｜{a[0]}｜{a[2]}｜{a[1]}")
    return "\n".join(dict.fromkeys(lines))[:12000]


def fmt_inst(r):
    def z(v):
        return "—" if v is None else f"{v:+,}張"
    return f"外資 {z(r['f'])}、投信 {z(r['t'])}、自營 {z(r['dl'])}、千張大戶持股週增減 {r['h'] if r['h'] is not None else '—'} 百分點"


SYSTEM = """你是台股產業研究助理，替一個題材股網站寫「每日焦點」。讀者是台灣的散戶投資人。
寫作規則：
- 一律使用繁體中文（台灣用語），數字用阿拉伯數字。
- 只寫查證得到的事實；新聞沒寫的不要補。傳聞要寫明「報導引述」「傳出」。
- 不給買賣建議，不預測股價，不用「看好」「值得布局」這類字眼。
- 用自己的話寫，不要照抄新聞原句。"""

SCHEMA = {
    "type": "object",
    "properties": {
        "theme": {"type": "string", "description": "挑中的題材 id"},
        "stock": {"type": "string", "description": "挑中的公司代號，必須是該題材的候選之一"},
        "title": {"type": "string", "description": "標題，32 字內：當天事件＋題材家數漲跌，例如「三星買美國冷卻廠，液冷散熱 13 家僅 4 家上漲」"},
        "pick": {"type": "string", "description": "為什麼挑這家公司，80 字內"},
        "why": {"type": "string", "description": "今天市場為什麼在看這個題材，2～4 句，200 字內"},
        "chain": {"type": "string", "description": "牽動供應鏈哪一段、哪幾家在那一段，200 字內"},
        "risk": {"type": "string", "description": "限制與風險，150 字內"},
    },
    "required": ["theme", "stock", "title", "pick", "why", "chain", "risk"],
    "additionalProperties": False,
}


def ask_claude(day, top, groups):
    import anthropic

    client = anthropic.Anthropic()
    blocks = []
    for s in top:
        g = groups[s["id"]]
        cand = "\n".join(f"    - {r['n']}（{r['k']}）｜{r['tier'] or '—'}｜{r['role'] or '—'}｜收盤 {r['c']}，漲跌 {r['pct']:+.2f}%，近一週 {r['w1'] if r['w1'] is not None else '—'}%，"
                         f"成交 {r['amt']} 億｜{fmt_inst(r)}" for r in s["cand"])
        blocks.append(f"題材 id={s['id']}｜{s['name']}｜{g['desc']}\n  今天平均 {s['pct']:+.2f}%，{s['n']} 家中 {s['up']} 家上漲、{s['dn']} 家下跌；"
                      f"近一個月平均 {s['m1'] if s['m1'] is not None else '—'}%；投信買超 {s['tb']} 家\n  候選公司：\n{cand}")
    news = news_for(top, groups) or "（沒有預先抓到的新聞，請自己搜尋）"
    prompt = f"""今天是 {day}（台股收盤後）。程式依漲跌幅挑出 3 個候選題材，每個題材附 3 家候選公司（已篩過法人買超與成交金額）：

{chr(10).join(blocks)}

最近 36 小時相關新聞：
{news}

請用網路搜尋查證當天新聞，然後：
1. 從 3 個題材挑 1 個「今天最值得讀者知道」的：優先有明確新聞事件帶動的，不一定是漲跌最大的。
2. 從該題材的候選公司挑 1 家代表公司：優先和當天新聞直接相關、法人有買超、在題材裡是龍頭或關鍵環節的；逆勢上漲或抗跌也可以是理由。
3. 寫：標題、為什麼挑這家、今天市場為什麼在看這個題材、牽動供應鏈哪一段與哪幾家、限制與風險。

最後輸出一段整理筆記，依序寫：題材 id、公司代號、標題、挑選理由、為什麼是這個題材、供應鏈、風險。"""
    msgs = [{"role": "user", "content": prompt}]
    notes = None
    for _ in range(6):
        r = client.beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium"},
            tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 8}],
            messages=msgs,
        )
        print("  研究：stop_reason", r.stop_reason, "用量", r.usage.input_tokens, r.usage.output_tokens)
        if r.stop_reason == "pause_turn":
            msgs.append({"role": "assistant", "content": r.content})
            continue
        if r.stop_reason == "refusal":
            raise RuntimeError("模型拒絕這次請求")
        notes = "\n".join(b.text for b in r.content if b.type == "text")
        break
    if not notes:
        raise RuntimeError("研究步驟沒有完成")
    r = client.beta.messages.create(
        model=MODEL, max_tokens=8000, system=SYSTEM,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": "把下面的整理筆記轉成 JSON。theme 只能是："
                   + "、".join(s["id"] for s in top) + "；stock 必須是該題材候選公司的代號。\n\n" + notes}],
    )
    print("  整理：stop_reason", r.stop_reason, "用量", r.usage.input_tokens, r.usage.output_tokens)
    if r.stop_reason == "refusal":
        raise RuntimeError("模型拒絕這次請求")
    return json.loads(next(b.text for b in r.content if b.type == "text"))


def plain_title(s):
    n = s["n"]
    mv = "全數下跌" if s["dn"] == n else "全數上漲" if s["up"] == n else f"中 {s['up']} 家上漲"
    t = f"{s['name']} {n} 家{mv}"
    if s["m1"] is not None:
        t += f"，題材一個月{'漲' if s['m1'] >= 0 else '跌'} {abs(s['m1']):.2f}%"
    return t


def main():
    force = "--force" in sys.argv
    summ = jload(os.path.join(D, "summary.json"), {}) or {}
    day = summ.get("date")
    if not day:
        print("沒有收盤資料，跳過")
        return
    chips = {}
    for p in glob.glob(os.path.join(D, "chip", "*.json")):
        c = os.path.basename(p)[:-5]
        if not c.startswith("_") and not c.startswith("00"):
            chips[c] = jload(p)
    last_chip = max((j["d"][-1][0] for j in chips.values() if j and j.get("d")), default="")
    if last_chip != day:
        print(f"三大法人還沒出來（收盤 {day}、籌碼 {last_chip}），跳過")
        return
    old = jload(OUT, {}) or {}
    days = old.get("days", {})
    if days.get(day, {}).get("ai") and not force:
        print(day, "已經有 Claude 解析，跳過（要重跑加 --force）")
        return

    groups = load_groups()
    top = build(day, summ, chips, groups)
    if not top:
        print("沒有足夠的題材資料，跳過")
        return
    for s in top:
        print(f"候選題材 {s['name']} {s['pct']:+.2f}%｜候選公司 " + "、".join(r["n"] for r in s["cand"]))

    pick, ai = top[0], None
    stock = pick["cand"][0]
    title = plain_title(pick)
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            res = ask_claude(day, top, groups)
            s2 = next((s for s in top if s["id"] == res["theme"]), None)
            r2_ = s2 and next((r for r in s2["cand"] if r["k"] == res["stock"]), None)
            if s2 and r2_:
                pick, stock, title = s2, r2_, res["title"].strip()
                ai = {k: res[k].strip() for k in ("pick", "why", "chain", "risk")}
            else:
                print("Claude 回傳的題材或公司不在候選裡，改用程式挑選", res.get("theme"), res.get("stock"))
        except Exception as e:  # noqa: BLE001
            print("Claude 失敗，改用程式挑選：", e)
    else:
        print("沒有設定 ANTHROPIC_API_KEY，只用程式挑選")

    g = groups[pick["id"]]
    days[day] = {
        "g": pick["id"], "gn": pick["name"], "theme": g["theme"], "t": title,
        "th": {k: pick[k] for k in ("n", "up", "dn", "pct", "m1", "tb")},
        "s": stock, "cand": [r["k"] for r in pick["cand"]],
        "peers": pick["peers"], "ai": ai,
    }
    keep = sorted(days)[-KEEP:]
    save(OUT, {"u": NOW.strftime("%Y-%m-%d %H:%M"), "days": {d: days[d] for d in keep}})
    print("寫入", day, pick["name"], stock["n"], "Claude 解析" if ai else "（無解析）")


if __name__ == "__main__":
    main()
