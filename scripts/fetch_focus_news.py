"""「焦點」頁的產業焦點新聞：請 Claude 從當天新聞標題挑出重要的產業新聞，查證後寫成因果鏈與摘要。

用法：ANTHROPIC_API_KEY=… python scripts/fetch_focus_news.py
沒有 ANTHROPIC_API_KEY 就直接結束（不改任何檔案）。

候選新聞：data/news/*.json 最近 36 小時的個股新聞，加上幾個產業關鍵字的 Google 新聞。
輸出 data/focus_news.json：
  {"u": 更新時間, "days": {"YYYY-MM-DD": [{"t": 標題, "s": 來源, "d": 發布時間, "l": 連結,
                                         "c": [原因, 影響, 結果], "m": 摘要, "g": [題材或概念股 id]}, …]}}
保留最近 7 天。
"""
import datetime as dt
import email.utils
import glob
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_data import ROOT, save  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime.now(TZ)
OUT = os.path.join(ROOT, "data", "focus_news.json")
MODEL = "claude-opus-5-5"
PICK = 10
TOPICS = ["AI 伺服器 供應鏈", "半導體 台積電 產能", "散熱 液冷", "CoWoS 先進封裝", "記憶體 HBM 報價", "PCB 載板 漲價",
          "矽光子 CPO", "電力 重電 變壓器", "低軌衛星", "機器人 供應鏈"]
UA = {"User-Agent": "Mozilla/5.0 (penfa data bot)"}


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def groups():
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    th = json.loads(re.search(r"const THEMES=(\[.*?\]);</script>", html, re.S).group(1))
    m = re.search(r"const CONCEPTS=(\[.*?\]);</script>", html, re.S)
    cc = json.loads(m.group(1)) if m else []
    out = [(t["id"], t["name"]) for t in th]
    seen = {i for i, _ in out}
    out += [(c["id"], c["name"]) for c in cc if c["id"] not in seen]
    return out


def rss(q):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q + " when:2d", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
            root = ET.fromstring(r.read())
    except Exception as e:  # noqa: BLE001
        print("  RSS 失敗", q, e)
        return []
    out = []
    for it in root.iter("item"):
        t = (it.findtext("title") or "").strip()
        src = (it.findtext("source") or "").strip()
        if src and t.endswith(" - " + src):
            t = t[: -len(src) - 3]
        try:
            d = email.utils.parsedate_to_datetime(it.findtext("pubDate")).astimezone(TZ).strftime("%Y-%m-%d %H:%M")
        except Exception:
            continue
        out.append([d, t, src, (it.findtext("link") or "").strip()])
    return out


def candidates():
    since = (NOW - dt.timedelta(hours=36)).strftime("%Y-%m-%d %H:%M")
    rows = []
    for p in glob.glob(os.path.join(ROOT, "data", "news", "*.json")):
        for a in (jload(p, {}) or {}).get("a", []):
            if a[0] >= since:
                rows.append(a[:4])
    for q in TOPICS:
        rows += [a for a in rss(q) if a[0] >= since]
        time.sleep(4)
    seen, out = set(), []
    for a in sorted(rows, key=lambda x: x[0], reverse=True):
        key = re.sub(r"\W", "", a[1])[:40]
        if key in seen:
            continue
        seen.add(key)
        out.append(a)
    return out[:220]


SYSTEM = """你是台股產業研究助理，替一個題材股網站整理「產業焦點新聞」。讀者是台灣的散戶投資人。
寫作規則：
- 一律使用繁體中文（台灣用語），數字用阿拉伯數字。
- 只寫查證得到的事實；新聞沒寫的不要補。傳聞要寫明「報導引述」「傳出」。
- 不給買賣建議，不預測股價。
- 標題和摘要用自己的話重寫，不要照抄原文句子。"""


def research(client, cands, gl):
    lines = "\n".join(f"[{i}] {a[0]}｜{a[2]}｜{a[1]}" for i, a in enumerate(cands))
    tags = "、".join(n for _, n in gl)
    prompt = f"""以下是最近 36 小時的台股相關新聞標題（編號｜時間｜來源｜標題）：

{lines}

請挑出 {PICK} 則對台灣產業鏈最重要的新聞：
- 優先：影響整個產業或供應鏈的事件（大廠資本支出、訂單轉移、報價變化、新規、技術轉換、大型併購、政策）。
- 避免：單純個股漲跌、盤勢評論、法人目標價、同一事件重複報導（同事件只挑一則）。
- 每則用網路搜尋查證細節（數字、日期、主體），必要時讀原文。

最後輸出一段整理筆記，每則一段，格式：
編號：…
重點事實：（2～4 句，含關鍵數字）
因果鏈：原因 → 對產業的影響 → 可能的結果（三段，每段 40 字內）
相關題材：從這份清單挑 1～3 個最相關的：{tags}"""
    msgs = [{"role": "user", "content": prompt}]
    for _ in range(6):
        r = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "medium"},
            tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": 12}],
            messages=msgs,
        )
        print("  研究：stop_reason", r.stop_reason, "用量", r.usage.input_tokens, r.usage.output_tokens)
        if r.stop_reason == "pause_turn":
            msgs.append({"role": "assistant", "content": r.content})
            continue
        if r.stop_reason == "refusal":
            raise SystemExit("模型拒絕這次請求，今天不更新")
        return "\n".join(b.text for b in r.content if b.type == "text")
    raise SystemExit("研究步驟沒有完成")


SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "description": "候選新聞編號"},
                    "title": {"type": "string", "description": "重寫的標題，30 字內"},
                    "cause": {"type": "string"},
                    "impact": {"type": "string"},
                    "result": {"type": "string"},
                    "summary": {"type": "string", "description": "2～4 句事實摘要，150 字內"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "題材名稱，1～3 個"},
                },
                "required": ["id", "title", "cause", "impact", "result", "summary", "tags"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def structure(client, notes, gl):
    tags = "、".join(n for _, n in gl)
    r = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"把下面的整理筆記轉成 JSON，依重要性排序。tags 只能用這份清單裡的名稱：{tags}\n\n{notes}"}],
    )
    print("  整理：stop_reason", r.stop_reason, "用量", r.usage.input_tokens, r.usage.output_tokens)
    if r.stop_reason == "refusal":
        raise SystemExit("模型拒絕這次請求，今天不更新")
    text = next(b.text for b in r.content if b.type == "text")
    return json.loads(text)["items"]


def main():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("沒有設定 ANTHROPIC_API_KEY，跳過產業焦點新聞")
        return
    import anthropic

    client = anthropic.Anthropic()
    gl = groups()
    by_name = {n: i for i, n in gl}
    cands = candidates()
    print("候選新聞", len(cands))
    if len(cands) < 15:
        print("候選新聞太少，今天不更新")
        return
    notes = research(client, cands, gl)
    items = structure(client, notes, gl)
    out = []
    used = set()
    for it in items:
        i = it.get("id")
        if not isinstance(i, int) or not 0 <= i < len(cands) or i in used:
            continue
        used.add(i)
        a = cands[i]
        out.append({"t": it["title"].strip(), "s": a[2], "d": a[0], "l": a[3],
                    "c": [it["cause"].strip(), it["impact"].strip(), it["result"].strip()],
                    "m": it["summary"].strip(), "g": [by_name[t] for t in it["tags"] if t in by_name][:3]})
    if not out:
        print("沒有整理出新聞，今天不更新")
        return
    old = jload(OUT, {}) or {}
    days = old.get("days", {})
    days[NOW.strftime("%Y-%m-%d")] = out[:PICK]
    keep = sorted(days)[-7:]
    save(OUT, {"u": NOW.strftime("%Y-%m-%d %H:%M"), "days": {d: days[d] for d in keep}})
    print("寫入", len(out), "則")


if __name__ == "__main__":
    main()
