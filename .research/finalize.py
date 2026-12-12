"""美股研究：檢查 data/usres、data/usdeep 每個檔案，壞的移到 .research/bad/，重建 _list.json，印出下一批待做代號。

用法：python3 .research/finalize.py [下一批數量，預設 30]
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES, DEEP, BAD = (os.path.join(ROOT, p) for p in ("data/usres", "data/usdeep", ".research/bad"))


def ok_res(j):
    c = j.get("calls")
    return isinstance(c, list) and c and all(k in c[0] for k in ("d", "q", "t", "src")) and isinstance(c[0]["src"], list)


def ok_deep(j):
    d = j.get("_")
    return isinstance(d, dict) and d.get("sum") and isinstance(d.get("pos"), list)


def check(folder, fn):
    good = []
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".json") or f.startswith("_"):
            continue
        p = os.path.join(folder, f)
        try:
            j = json.load(open(p, encoding="utf-8"))
            if not fn(j):
                raise ValueError("缺欄位")
            good.append(f[:-5])
        except Exception as e:
            os.makedirs(BAD, exist_ok=True)
            shutil.move(p, os.path.join(BAD, os.path.basename(folder) + "_" + f))
            print(f"  壞檔 {folder}/{f}：{e}")
    json.dump(good, open(os.path.join(folder, "_list.json"), "w"), separators=(",", ":"))
    return set(good)


r, d = check(RES, ok_res), check(DEEP, ok_deep)
q = [x.strip() for x in open(os.path.join(ROOT, ".research/queue.txt")) if x.strip()]
skip = set()
sp = os.path.join(ROOT, ".research/skip.txt")
if os.path.exists(sp):
    skip = {x.strip() for x in open(sp) if x.strip()}
done = r & d
todo = [x for x in q if x not in done and x not in skip]
n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
print(f"完成 {len(done)}/{len(q)} 家（法說 {len(r)}、深度 {len(d)}），略過 {len(skip)}，剩 {len(todo)}")
print("NEXT " + ",".join(todo[:n]))
