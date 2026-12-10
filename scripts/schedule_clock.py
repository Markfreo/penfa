"""排程時鐘：GitHub 的 schedule 常常延遲或直接略過，這裡在 Actions 裡常駐，照 update-data.yml 的排程時間觸發。

用法（在 GitHub Actions 裡跑，需要 GH_TOKEN）：python scripts/schedule_clock.py
- 讀 .github/workflows/update-data.yml 裡沒被註解的 `- cron:` 行（暫停中的排程開頭有 #，不會觸發）。
- 每 2 分鐘檢查一次：排程時間到了的 60 分鐘內，如果還沒有同一個排程的執行（標題「排程 <cron>」），就用 workflow_dispatch 觸發，帶 sched=<cron>。
- 同時有多個時鐘時，較舊的自己結束，只留最新的一個。
- 跑到 CLOCK_MIN 分鐘就結束，由工作流程最後一步再開下一個。
"""
import datetime as dt
import json
import os
import re
import subprocess
import time

REPO = os.environ.get("GITHUB_REPOSITORY", "")
RUN_ID = int(os.environ.get("GITHUB_RUN_ID", "0"))
CLOCK_MIN = float(os.environ.get("CLOCK_MIN", "330"))
WINDOW = 60  # 排程時間過後幾分鐘內還會補觸發
WF = ".github/workflows/update-data.yml"


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode:
        print("gh 失敗：", " ".join(args), r.stderr.strip()[:300])
        return None
    return r.stdout


def crons():
    out = []
    for line in open(WF, encoding="utf-8"):
        m = re.match(r'^\s*- cron: "([^"]+)"', line)
        if m:
            out.append(m.group(1))
    return out


def expand(field, lo, hi):
    vals = set()
    for part in field.split(","):
        if part == "*":
            vals.update(range(lo, hi + 1))
        elif "/" in part:
            base, step = part.split("/")
            a, b = (lo, hi) if base == "*" else map(int, base.split("-"))
            vals.update(range(a, b + 1, int(step)))
        elif "-" in part:
            a, b = map(int, part.split("-"))
            vals.update(range(a, b + 1))
        else:
            vals.add(int(part))
    return vals


def due(cron, now, window=WINDOW):
    """cron 在 now 之前 window 分鐘內的觸發時間（UTC），沒有就回傳 None。"""
    mi, ho, dom, mo, dow = cron.split()
    for back in range(0, window + 1):
        t = (now - dt.timedelta(minutes=back)).replace(second=0, microsecond=0)
        if (t.minute in expand(mi, 0, 59) and t.hour in expand(ho, 0, 23) and t.day in expand(dom, 1, 31)
                and t.month in expand(mo, 1, 12) and (t.isoweekday() % 7) in expand(dow, 0, 6)):
            return t
    return None


def runs(workflow, since, status=None):
    q = f"repos/{REPO}/actions/workflows/{workflow}/runs?per_page=100&created=>={since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    if status:
        q += f"&status={status}"
    s = gh("api", q)
    return json.loads(s)["workflow_runs"] if s else []


def newer_clock_exists():
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)
    for st in ("in_progress", "queued"):
        for r in runs("clock.yml", since, st):
            if r["id"] > RUN_ID:
                return True
    return False


def main():
    t0 = time.time()
    last_try = {}
    while time.time() - t0 < CLOCK_MIN * 60:
        if newer_clock_exists():
            print("已有較新的時鐘在跑，這個先結束")
            open("/tmp/clock_yield", "w").write("1")
            return
        now = dt.datetime.now(dt.timezone.utc)
        for c in crons():
            t = due(c, now)
            if t is None:
                continue
            title = f"排程 {c}"
            done = any(r["display_title"] == title and r.get("conclusion") != "cancelled"
                       for r in runs("update-data.yml", t - dt.timedelta(minutes=2)))
            if done:
                continue
            key = (c, t)
            if time.time() - last_try.get(key, 0) < 240:
                continue
            last_try[key] = time.time()
            tw = (t + dt.timedelta(hours=8)).strftime("%m-%d %H:%M")
            print(f"{now:%H:%M}Z 觸發 {title}（台灣 {tw} 的排程）")
            gh("workflow", "run", "update-data.yml", "--ref", "main", "-f", f"sched={c}")
        time.sleep(120)
    print("時間到，交給下一個時鐘")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "late":
        # GitHub 的 schedule 遲到超過 90 分鐘就不算數（時鐘會在正確時間觸發），印出 1 表示遲到
        print(0 if due(sys.argv[2], dt.datetime.now(dt.timezone.utc), 90) else 1)
    else:
        main()
