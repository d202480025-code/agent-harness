#!/usr/bin/env python3
"""巡检第一步：纯脚本检查，不调模型。

用法：python3 check.py <工作目录> [配置文件]
  工作目录里是 patrol.sh 刚克隆的各仓库（目录名 = 仓库名）。
  配置文件默认 $AGENT_HOME/patrol/config.json，格式见 examples/config/patrol.example.json。

输出一段 JSON 到 stdout：
  anoms   异常，要叫模型处理
  acted   脚本自己处理掉的（例如重启了一次停掉的领任务计划任务）
  stale   可能过期的项目状态 / 安排行（只列，不叫模型）
  tails   验收后挂着的小尾巴（只列，不叫模型）
  machines、last_push、counts  小结用

检查项：
  1. 本机定时任务（launchd / systemd 用户单元）上次退出码非 0、熔断已触发
  2. 各机自动领任务是否还活着；Windows 计划任务停了超过阈值又没有 PAUSE 的，脚本自己重启一次，下一轮还停着才算异常
  3. 任务板里"进行中"太久没有新提交（后台类任务阈值更长；执行方是交互窗口或负责人的不算）
  4. 各机最近一次推送时间（只记录，按提交作者匹配）
  5. 任务进程已跑超过阈值、任务板上还是"待领取"（卡在领取之前，例如 git 克隆卡住）
  6. 状态文件开头的时间比决策日志里提到这个项目的最新条目还旧
  7. "已验收（待……）"的卡，和前提都已验收却仍"未开始"的卡
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

W = Path(sys.argv[1])
AGENT_HOME = Path(os.path.expanduser(os.environ.get("AGENT_HOME", "~/agent-harness")))
CFG_PATH = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(os.environ.get("PATROL_CONFIG", AGENT_HOME / "patrol/config.json"))
CFG = json.loads(CFG_PATH.read_text(encoding="utf-8"))


def _tz(name):
    if ZoneInfo:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return timezone.utc


TZ = _tz(CFG.get("timezone", "UTC"))
NOW = datetime.now(TZ)
OWNER = CFG.get("owner_label", "负责人")          # 任务板里代表负责人的写法
CONTEXT = CFG.get("context_repo", "context")      # 规则/决策/任务板仓库
REPOS = CFG.get("repos", [CONTEXT])
JOB_PREFIX = CFG.get("job_prefix", "com.example.harness.")
SELF_JOB = CFG.get("self_job", JOB_PREFIX + "patrol")
BREAKER_DIR = Path(os.path.expanduser(CFG.get("breaker_dir", str(AGENT_HOME / "state/breaker"))))
STALE_MIN = CFG.get("poll_stale_min", 20)
OVERDUE_H = CFG.get("overdue_hours", 4)
BG_OVERDUE_H = CFG.get("background_overdue_hours", 24)
STUCK_CLAIM_H = CFG.get("stuck_claim_hours", 1)
TAIL_H = CFG.get("tail_hours", 1)
MEMO = AGENT_HOME / "patrol/check-state.json"

anoms, acted, stale, tails = [], [], [], []
try:
    memo = json.loads(MEMO.read_text())
except (OSError, ValueError):
    memo = {}
restarted_before = set(memo.get("restarted", []))
restarted_now = []


def run(cmd, timeout=40):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "").replace("\r", "")
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return 124, ""


def ssh(host, cmd, timeout=40):
    return run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd], timeout)


# ---------- 1. 本机定时任务 ----------
if sys.platform == "darwin":
    rc, out = run(["launchctl", "list"])
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[2].startswith(JOB_PREFIX) and parts[0] == "-" and parts[1] not in ("0", "-"):
            if parts[2] == SELF_JOB:
                continue  # 自己上一轮的退出码由熔断和日志管
            anoms.append(f"本机定时任务 {parts[2]} 上次退出码 {parts[1]}")
else:
    unit_glob = CFG.get("systemd_unit_glob", "harness-*")
    rc, out = run(["systemctl", "--user", "list-units", "--failed", "--plain", "--no-legend", unit_glob])
    for line in out.splitlines():
        if line.strip():
            anoms.append(f"本机 systemd 单元失败：{line.split()[0]}")
for t in sorted(BREAKER_DIR.glob("*.tripped")):
    anoms.append(f"熔断已停：{t.stem}（{t.read_text().strip()[:160]}）")

# ---------- 2. 各机自动领任务 ----------
# machines 每项：{"name", "host"(ssh 别名；本机写 null), "os": "linux"|"windows", "base"(运行目录), "task"(Windows 计划任务名)}
machines = {}
WIN_INFO = ('powershell -NoProfile -Command "$i=Get-ScheduledTaskInfo {task}; '
            '$i.LastRunTime.ToString(\\"s\\"); $i.LastTaskResult; Test-Path {base}\\PAUSE"')
for m in CFG.get("machines", []):
    name, host, base = m["name"], m.get("host"), m.get("base", "~/agent-harness")
    if host is None:
        machines[name] = "暂停中（有 PAUSE）" if Path(os.path.expanduser(base), "PAUSE").exists() else "见本机定时任务"
        continue
    if m.get("os") == "windows":
        task = m.get("task", "agent-harness-poll")
        wbase = m.get("base", "$env:USERPROFILE\\agent-harness")
        rc, out = ssh(host, WIN_INFO.format(task=task, base=wbase))
        v = out.split()
        if rc != 0 or len(v) < 3:
            machines[name] = "连不上"
            anoms.append(f"{name}（ssh {host}）连不上")
            continue
        if v[2] == "True":
            machines[name] = "暂停中（有 PAUSE，不动）"
            continue
        try:
            age = max(0.0, (NOW.replace(tzinfo=None) - datetime.fromisoformat(v[0])).total_seconds() / 60)
        except ValueError:
            age = float("inf")
        if age <= STALE_MIN and v[1] == "0":
            machines[name] = f"正常（{age:.0f} 分钟前跑过）"
            continue
        what = f"{age:.0f} 分钟没跑" if age > STALE_MIN else f"上次结果 {v[1]}"
        if name in restarted_before:
            machines[name] = f"异常：{what}，上一轮重启过仍不好"
            anoms.append(f"{name} 自动领任务{what}，上一轮已重启一次仍不好")
        else:
            ssh(host, f'powershell -NoProfile -Command "Start-ScheduledTask {task}"')
            restarted_now.append(name)
            machines[name] = f"{what}，脚本已重启一次"
            acted.append(f"{name} 自动领任务{what}，已重启一次（Start-ScheduledTask）")
    else:
        log = m.get("poll_log", f"{base}/logs/cron.log")
        rc, out = ssh(host, f'[ -e {base}/PAUSE ] && echo P; echo $(( $(date +%s) - $(stat -c %Y {log}) ))')
        v = out.split()
        if rc != 0 or not v:
            machines[name] = "连不上"
            anoms.append(f"{name}（ssh {host}）连不上")
        elif v[0] == "P":
            machines[name] = "暂停中（有 PAUSE，不动）"
        elif int(v[-1]) > STALE_MIN * 60:
            machines[name] = f"异常：领任务日志 {int(v[-1]) // 60} 分钟没动"
            anoms.append(f"{name} 自动领任务日志 {int(v[-1]) // 60} 分钟没动")
        else:
            machines[name] = f"正常（{int(v[-1]) // 60} 分钟前跑过）"


# ---------- 3. 任务板 ----------
def rows(text):
    hdr = None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            hdr = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if hdr is None:
            if "编号" in cells and "状态" in cells:
                hdr = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        yield dict(zip(hdr, cells)), line


def last_commit(repo, path):
    rc, out = run(["git", "-C", str(repo), "log", "-1", "--format=%ct", "--", path])
    return int(out.strip()) if out.strip() else None


def blame_time(repo, rel, n):
    rc, out = run(["git", "-C", str(repo), "blame", "--porcelain", "-L", f"{n},{n}", "--", rel])
    m = re.search(r"^committer-time (\d+)", out, re.M)
    return datetime.fromtimestamp(int(m.group(1)), TZ) if m else None


counts = {}
status_of = {}  # 编号 -> 状态，第 5 节用
for repo in (W / r for r in REPOS):
    if not repo.exists():
        continue
    for board in sorted(repo.rglob("*任务板*.md")):
        if ".git" in board.parts or "归档" in board.parts:
            continue
        rel = board.relative_to(repo).as_posix()
        area = board.parent.relative_to(repo).as_posix() if board.parent != repo else board.stem
        for row, line in rows(board.read_text(encoding="utf-8")):
            st, ex = row.get("状态", ""), row.get("执行方", "")
            tid = re.sub(r"[*`]", "", row.get("编号", "")).strip()
            if tid:
                status_of[tid] = st
            for k in ("卡住", "待验收", "待领取"):
                if st.startswith(k):
                    counts[f"{area} {k}"] = counts.get(f"{area} {k}", 0) + 1
            if not st.startswith("进行中") or "窗口" in ex or OWNER in ex:
                continue  # 交互窗口和负责人自己的长期任务不按小时算
            m = re.search(r"\]\(([^)]+\.md)\)", line)
            try:
                path = (board.parent / m.group(1)).resolve().relative_to(repo.resolve()).as_posix() if m else rel
            except ValueError:
                path = rel
            ts = max(filter(None, [last_commit(repo, path), last_commit(repo, rel)]), default=None)
            if ts is None:
                continue
            hours = (time.time() - ts) / 3600
            limit = BG_OVERDUE_H if "后台" in st else OVERDUE_H
            if hours > limit:
                anoms.append(f"{repo.name}/{rel} 的 {tid}（{ex}）「{st[:40]}」{hours:.0f} 小时没有新提交")

# ---------- 4. 各机最近一次推送（按提交作者名/邮箱匹配） ----------
tags = {m["name"]: m.get("author_pattern", re.escape(m["name"])) for m in CFG.get("machines", [])}
last_push = {}
for repo in (W / r for r in REPOS):
    if not repo.exists():
        continue
    rc, out = run(["git", "-C", str(repo), "log", "--since=7 days ago", "--format=%ct\t%an %ae"])
    for line in out.splitlines():
        if "\t" not in line:
            continue
        ts, who = line.split("\t", 1)
        for name, pat in tags.items():
            if re.search(pat, who) and int(ts) > last_push.get(name, 0):
                last_push[name] = int(ts)
push_txt = {n: datetime.fromtimestamp(t, TZ).strftime("%m-%d %H:%M") for n, t in last_push.items()}

# ---------- 5. 任务进程跑了很久、任务板上还是"待领取" ----------
# 各机 running/<编号>.pid 第三列是日志路径，文件名 <编号>-YYYYmmdd-HHMMSS.log 是起进程的时间（该机本地时间）。
LIN_RUN = ('cd {b}/running 2>/dev/null || exit 0; date +%Y%m%d-%H%M%S; '
           'for f in *.pid; do [ -e "$f" ] || continue; set -- $(cat "$f"); ps -p "$1" >/dev/null 2>&1 && echo "${{f%.pid}} $3"; done')
WIN_RUN = ('powershell -NoProfile -Command "(Get-Date).ToString(\\"yyyyMMdd-HHmmss\\"); '
           'Get-ChildItem {b}\\running\\*.pid -ErrorAction SilentlyContinue | ForEach-Object {{ '
           '$v=(Get-Content $_.FullName -Raw).Trim() -split \\" \\"; if (Get-Process -Id $v[0] -ErrorAction SilentlyContinue) '
           '{{ $_.BaseName + \\" \\" + $v[2] }} }}"')


def running_on(name, host, cmd):
    rc, out = run(["bash", "-c", cmd]) if host is None else ssh(host, cmd)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    if rc != 0 or not lines:
        return
    try:
        here = datetime.strptime(lines[0], "%Y%m%d-%H%M%S")
    except ValueError:
        return
    for line in lines[1:]:
        tid, _, logf = line.partition(" ")
        m = re.search(r"-(\d{8}-\d{6})\.log$", logf.replace("\\", "/"))
        if not m:
            continue
        hours = (here - datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")).total_seconds() / 3600
        st = status_of.get(tid, "")
        if hours > STUCK_CLAIM_H and st.startswith("待领取"):
            anoms.append(f"{name} 上 {tid} 的任务进程已跑 {hours:.1f} 小时，任务板上还是「{st[:30]}」，可能卡在领取前（如 git 克隆）")


for m in CFG.get("machines", []):
    name, host = m["name"], m.get("host")
    if machines.get(name, "").startswith("连不上"):
        continue
    if m.get("os") == "windows":
        running_on(name, host, WIN_RUN.format(b=m.get("base", "$env:USERPROFILE\\agent-harness")))
    else:
        base = m.get("base", "~/agent-harness")
        running_on(name, host, LIN_RUN.format(b=os.path.expanduser(base) if host is None else base))

# ---------- 6. 可能过期的项目状态 ----------
# 状态文件开头的时间，比决策日志里提到这个项目的最新条目还旧，就列出来。只列，不叫模型。
TS = re.compile(r"(\d{4}-\d\d-\d\d)(?:[T ](\d\d:\d\d)(?::\d\d)?(?:\s*(?:UTC)?([+-]\d\d):?(\d\d)?)?)?")


def parse_ts(text):
    best = None
    for m in TS.finditer(text):
        d, hm, tzh, tzm = m.groups()
        try:
            if hm:
                tz = timezone(timedelta(hours=int(tzh), minutes=int(tzm or 0) * (1 if int(tzh) >= 0 else -1))) if tzh else TZ
                t = datetime.fromisoformat(f"{d}T{hm}").replace(tzinfo=tz)
            else:
                t = datetime.fromisoformat(f"{d}T23:59").replace(tzinfo=TZ)  # 只有日期的按当天最晚算，宁可少报
        except ValueError:
            continue
        best = t if best is None or t > best else best
    return best


def head_lines(path):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines()[1:21]:
        if line.startswith("## ") or line.startswith("<!--"):
            break
        out.append(line)
    return out


MC = W / CONTEXT
src_file = MC / CFG.get("sources_path", "状态/看板来源.md")
dlog_rel = CFG.get("decision_log", "决策日志.md")
dlines = (MC / dlog_rel).read_text(encoding="utf-8").splitlines() if (MC / dlog_rel).exists() else []
entries = []  # (标题, 正文, 标题行号)
for i, line in enumerate(dlines):
    if line.startswith("## 20"):
        entries.append([line[3:].strip(), "", i + 1])
    elif entries:
        entries[-1][1] += line + "\n"
if src_file.exists():
    for t_row, _ in rows(src_file.read_text(encoding="utf-8").replace("| 分区 | 项目 | 来源 |", "| 编号 | 项目 | 来源 | 状态 |", 1)):
        proj, src = t_row.get("项目", ""), t_row.get("来源", "")
        if ":" not in src:
            continue
        repo_name, rel = src.split(":", 1)
        f = W / repo_name / rel
        if not f.exists():
            continue
        head = head_lines(f)
        upd = [l for l in head if l.lstrip("- ").startswith("更新")]
        st_time = parse_ts("\n".join(upd or head))
        if st_time is None:
            continue
        keys = {k for k in {proj.strip(), Path(rel).parent.name} if k and k != "状态"}
        hit = None
        for title, body, ln in entries:
            if any(k in title for k in keys) or rel in body:
                hit = (title, ln)
        if not hit:
            continue
        log_time = blame_time(MC, dlog_rel, hit[1])
        if log_time and log_time > st_time:
            stale.append(f"{proj}（{src}）：状态写到 {st_time.astimezone(TZ):%m-%d %H:%M}，"
                         f"决策日志 {log_time:%m-%d %H:%M} 有新条目「{hit[0][:40]}」")

# ---------- 6b. 安排表里可能过期的行（可选，配置 arrangements_file） ----------
# 表格第一列是事项名；某一行最后一次改动比决策日志里提到它的最新条目还早，就列出来。
# 只看条目标题（## 行，或 "- 20xx" 条目第一个冒号前），只看正文误报太多。
arr = CFG.get("arrangements_file")
if arr and (MC / arr).exists():
    try:
        arr_lines = (MC / arr).read_text(encoding="utf-8").splitlines()
        dl_items = []  # (条目第一行行号, 条目全文)
        for i, line in enumerate(dlines):
            if line.startswith("## 20") or re.match(r"- 20\d\d-\d\d-\d\d", line):
                dl_items.append([i + 1, line + "\n"])
            elif dl_items:
                dl_items[-1][1] += line + "\n"
        arr_name = Path(arr).stem
        for n, line in enumerate(arr_lines, 1):
            if not line.startswith("| ") or line.startswith(("| 事项", "| ---")):
                continue
            item = line.strip("| ").split("|")[0].strip()
            key = re.split(r"[（(]", item)[0].strip()
            if len(key) < 2:
                continue
            hits = [ln for ln, body in dl_items
                    if key in re.split(r"[：:]", body.split("\n", 1)[0], 1)[0]
                    or re.search(re.escape(arr_name) + "[^。\n]{0,30}" + re.escape(key), body)]
            if not hits:
                continue
            row_t = blame_time(MC, arr, n)
            newest = max(((blame_time(MC, dlog_rel, ln), ln) for ln in hits[-3:]),
                         key=lambda x: x[0] or datetime.min.replace(tzinfo=timezone.utc))
            if row_t and newest[0] and newest[0] > row_t:
                first = dlines[newest[1] - 1].lstrip("#- ").strip()
                stale.append(f"{arr_name}「{item}」：这一行最后改在 {row_t:%m-%d %H:%M}，"
                             f"决策日志 {newest[0]:%m-%d %H:%M} 有提到它的新条目「{first[:40]}」")
    except Exception as e:  # 这一项出错不影响别的检查
        stale.append(f"安排表检查出错：{e}")

# ---------- 7. 挂着的小尾巴 ----------
# 配置 tail_boards 里的任务板："已验收（待……）"的卡，和前提都已验收却仍"未开始"的卡；这一行最后改动超过阈值才算。
IDRE = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Za-z0-9]+)+\b")
SKIP_RE = re.compile("卡住|暂停|等" + re.escape(OWNER))
for spec in CFG.get("tail_boards", []):
    repo_name, rel = spec.split(":", 1)
    repo = W / repo_name
    f = repo / rel
    if not f.exists():
        continue
    lines = f.read_text(encoding="utf-8").splitlines()
    parsed, hdr = [], None
    for n, line in enumerate(lines, 1):
        if not line.lstrip().startswith("|"):
            hdr = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if hdr is None:
            hdr = cells if ("编号" in cells and "状态" in cells) else None
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        r = dict(zip(hdr, cells))
        r["_n"], r["_id"] = n, re.sub(r"[*`]", "", r.get("编号", "")).strip()
        parsed.append(r)
    st_by = {r["_id"]: r.get("状态", "") for r in parsed}
    for r in parsed:
        st = r.get("状态", "")
        if SKIP_RE.search(st):
            continue
        kind = None
        if re.match(r"已验收\s*[（(]\s*待", st):
            kind = "验收后待补"
        elif st.startswith("未开始"):
            deps = set(IDRE.findall(r.get("依赖", "") + " " + st)) - {r["_id"]}
            if deps and all(st_by.get(d, "").startswith("已验收") for d in deps):
                kind = "前提已齐没派（" + "、".join(sorted(deps)) + " 都已验收）"
        if not kind:
            continue
        t = blame_time(repo, rel, r["_n"])
        if not t:
            continue
        hours = (NOW - t).total_seconds() / 3600
        if hours > TAIL_H:
            tails.append(f"{repo_name}:{rel} {r['_id']}：{kind}，已挂 {hours:.0f} 小时（「{st[:50]}」）")

MEMO.parent.mkdir(parents=True, exist_ok=True)
MEMO.write_text(json.dumps({"time": NOW.isoformat(timespec="seconds"), "restarted": restarted_now}, ensure_ascii=False))
print(json.dumps({"time": NOW.strftime("%Y-%m-%d %H:%M"), "anoms": anoms, "acted": acted,
                  "machines": machines, "last_push": push_txt, "counts": counts,
                  "stale": stale, "tails": tails}, ensure_ascii=False, indent=1))
