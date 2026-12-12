#!/usr/bin/env python3
"""每天最后一轮巡检没叫模型时，由脚本写巡检小结。用法：summary.py check.json patrol.log
第二行"- 结论："可以被其他流程（例如早报）原样引用。"""
import json
import re
import sys
from datetime import datetime, timedelta

c = json.load(open(sys.argv[1], encoding="utf-8"))
since = datetime.now() - timedelta(hours=24)
calls = 0
for line in open(sys.argv[2], encoding="utf-8", errors="replace"):
    m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) .*叫模型，", line)
    if m and datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") >= since:
        calls += 1

a = c["anoms"]
concl = "各机自动领任务都在跑，没有异常。" if not a else f"有 {len(a)} 项异常还在（见下），{'已叫模型看过' if calls else '还没人处理'}。"
out = [f"- 最近一次：{c['time']} [巡检脚本 实测，未用模型]",
       f"- 结论：{concl}过去 24 小时叫模型 {calls} 次。"]
if a:
    out.append("- 异常：")
    out += [f"  - {x}" for x in a]
if c["acted"]:
    out.append("- 脚本自己处理的：" + "；".join(c["acted"]))
for key, title in (("stale", "可能过期的项目状态"), ("tails", "挂着的小尾巴")):
    if c.get(key):
        out.append(f"- {title}（{len(c[key])}）：")
        out += [f"  - {x}" for x in c[key]]
out.append("- 各机自动领任务：" + "；".join(f"{k} {v}" for k, v in c["machines"].items()))
if c["last_push"]:
    out.append("- 各机最近一次推送：" + "；".join(f"{k} {v}" for k, v in c["last_push"].items()))
out.append("- 计数：" + "；".join(f"{k} {v}" for k, v in sorted(c["counts"].items())))
print("\n".join(out))
