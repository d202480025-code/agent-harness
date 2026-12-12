#!/usr/bin/env python3
"""叫醒器：任务板或交接文件出现新变化时，把消息转给桌面 App 里正在开着的交互窗口。

由 launchd 定时调用（默认每 10 分钟）。先用纯脚本看三类变化，没有变化就退出，不调模型、不花额度：
  a. 交接文件的「收件」一节（默认「## 给本机」）出现新行 → 叫醒收件窗口。
  b. 任务板里状态以「待领取」开头、执行方写了「窗口」或「交互」的行 → 叫醒执行方对应的窗口。
  c. 配了 owner 的任务板上，状态以「已验收（待」或「待验收」开头、叫醒器看到它已满 age_s 秒的行 → 叫醒该板负责窗口。
真要叫醒时才调一次无头 `claude -p`，只放行 ListAgents、SendMessage 两个工具，由它把正文转给目标会话；
目标正忙或找不到就跳过，busy_wait_s 秒内不再为它调模型。
同一件事（同一行、同一状态）最多叫 max_wakes 次，间隔至少 retry_s 秒；叫满还没动，就在交接文件的
「升级」一节（默认「## 给主控」）写一行，之后不再管。状态里带 skip_pattern 的行不碰。

用法：
  wake.py [--config 路径]          正常一轮
  wake.py --dry [--config 路径]    只打印要叫谁，不调模型、不改状态
配置默认 $AGENT_HOME/wake/config.json（AGENT_HOME 默认 ~/agent-harness），见 examples/config/wake.example.json。
只用标准库，Python 3.8 起。凭据不进文件：git 走本机已有的认证，claude 走本机默认登录。
"""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DRY = "--dry" in sys.argv
AGENT_HOME = Path(os.environ.get("AGENT_HOME", Path.home() / "agent-harness")).expanduser()


def _opt(flag, default):
    if flag in sys.argv:
        return sys.argv[sys.argv.index(flag) + 1]
    return default


CFG_F = Path(_opt("--config", os.environ.get("AGENT_WAKE_CONFIG", AGENT_HOME / "wake" / "config.json"))).expanduser()
BASE = AGENT_HOME / "wake"
STATE_F, REPOS = BASE / "state.json", BASE / "repos"
LOG_F = Path(os.environ.get("AGENT_LOG_DIR", AGENT_HOME / "logs")).expanduser() / "wake.log"

DEFAULTS = {
    "github_owner": "your-org",
    "remote": "https://github.com/{owner}/{repo}.git",
    "model": "sonnet",
    "context_repo": "context",
    "handoff_file": "状态/主控交接.md",
    "inbox_section": "给本机",
    "escalate_section": "给主控",
    "inbox_window": None,
    "boards": [],
    "windows": {},
    "skip_pattern": "暂停|卡住|等负责人|搁置",
    "max_wakes": 2,
    "retry_s": 3600,
    "age_s": 3600,
    "busy_wait_s": 1800,
    "pause_file": "PAUSE",
}


def log(msg):
    LOG_F.parent.mkdir(parents=True, exist_ok=True)
    line = f"{dt.datetime.now():%F %T} {msg}"
    with open(LOG_F, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if DRY or sys.stdout.isatty():
        print(line)


def load_cfg():
    if not CFG_F.exists():
        raise SystemExit(f"找不到配置 {CFG_F}；从 examples/config/wake.example.json 复制一份改好再跑。")
    cfg = dict(DEFAULTS)
    cfg.update(json.loads(CFG_F.read_text(encoding="utf-8")))
    return cfg


def git(repo, *a, check=True):
    p = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=180)
    if check and p.returncode:
        raise RuntimeError(f"git {' '.join(a)}：{p.stderr.strip()[:200]}")
    return p.stdout


def sync(name, cfg):
    """自己的只读克隆，每轮对齐远端。"""
    d = REPOS / name
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        url = cfg["remote"].format(owner=cfg["github_owner"], repo=name)
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", url, str(d)], check=True, timeout=600)
    git(d, "fetch", "-q", "origin")
    git(d, "reset", "-q", "--hard", "origin/HEAD")
    return d


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def rows(text):
    """Markdown 表格里的行，表头第一列是「编号」。"""
    head = None
    for line in text.splitlines():
        if not line.startswith("|"):
            head = None
            continue
        c = cells(line)
        if c and c[0] == "编号":
            head = c
            continue
        if head and not set(line) <= set("|-: "):
            yield dict(zip(head, c))


def plain(s):
    return re.sub(r"[*`]", "", s or "").strip()


def window_of(ex, cfg):
    for w, v in cfg["windows"].items():
        if any(k in ex for k in v.get("keys", [])):
            return w
    return None


def section(text, title):
    m = re.search(r"^## " + re.escape(title) + r"\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def scan(cfg):
    """返回本轮该叫醒的事：[{key, win, text, age_ok}]。key 带状态，状态一变就算新的一件。"""
    out = []
    skip = re.compile(cfg["skip_pattern"])
    ctx = cfg["context_repo"]
    hf = REPOS / ctx / cfg["handoff_file"]
    if cfg.get("inbox_window") and hf.exists():
        for line in section(hf.read_text(encoding="utf-8"), cfg["inbox_section"]).splitlines():
            if line.startswith("- "):
                h = hashlib.sha1(line.encode()).hexdigest()[:12]
                out.append({"key": f"inbox|{h}", "win": cfg["inbox_window"], "age_ok": True,
                            "text": f"{ctx} 仓库 `{cfg['handoff_file']}`「{cfg['inbox_section']}」有新的一行："
                                    f"{line[2:].strip()[:300]}。请按该文件的写法办完后删掉这一行。"})
    for b in cfg["boards"]:
        repo, board, owner = b["repo"], b["path"], b.get("owner")
        p = REPOS / repo / board
        if not p.exists():
            continue
        for r in rows(p.read_text(encoding="utf-8")):
            tid, st, ex = plain(r.get("编号")), plain(r.get("状态")), plain(r.get("执行方"))
            if not tid or skip.search(st):
                continue
            k = f"{repo}/{board}|{tid}|{st[:12]}"
            if st.startswith("待领取") and ("窗口" in ex or "交互" in ex):
                w = window_of(ex, cfg)
                if w:
                    out.append({"key": k, "win": w, "age_ok": True,
                                "text": f"打开仓库 {cfg['github_owner']}/{repo}，读 `{board}`，按执行规矩领取 {tid} 并完成。"})
            elif owner and (st.startswith("已验收（待") or st.startswith("待验收")):
                what = "交了待验收，请按执行规矩验收" if st.startswith("待验收") else f"验收后还有一步没补：{st[:120]}"
                out.append({"key": k, "win": owner, "age_ok": False, "text": f"{repo} `{board}` 的 {tid} {what}。"})
    return out


def call_model(batch, cfg):
    """batch: {窗口: [消息…]}。让无头 Claude 转发；返回 {窗口: SENT/BUSY/MISSING/ERR}。"""
    lines = []
    for w, msgs in batch.items():
        name = cfg["windows"][w]["name"]
        body = "【叫醒器】" + "\n".join(f"- {x}" for x in msgs)
        lines.append(f"### 目标：{name}\n{body}")
    prompt = ("你是主控机上的叫醒器，只做转发，不做别的事。先调用 ListAgents。对下面每个目标：在列表里找标题以「目标」后文字开头的会话；"
              "找不到就记 MISSING；它显示 busy 就不发、记 BUSY；否则用 SendMessage 把该目标下面的正文原样发给它（to 用列表里的名字），记 SENT。"
              "最后每个目标输出一行：RESULT <目标文字> <SENT|BUSY|MISSING>，不输出别的。\n\n" + "\n\n".join(lines))
    env = os.environ.copy()
    env.pop("CLAUDE_CONFIG_DIR", None)  # 用本机默认登录的账号
    p = subprocess.run(["claude", "-p", prompt, "--model", cfg["model"], "--allowedTools", "ListAgents", "SendMessage",
                        "--output-format", "text"], capture_output=True, text=True, timeout=600, env=env, cwd=str(BASE))
    res = {}
    for w in batch:
        m = re.search(r"RESULT\s+" + re.escape(cfg["windows"][w]["name"]) + r"\s+(SENT|BUSY|MISSING)", p.stdout)
        res[w] = m.group(1) if m else "ERR"
    log(f"调模型一次（{cfg['model']}）：{res}；退出码 {p.returncode}" + ("" if p.returncode == 0 else f"；{p.stderr.strip()[-200:]}"))
    return res


def report_stuck(items, cfg):
    """叫满次数还没动的，写进交接文件的升级一节并推送。"""
    if not items:
        return True
    ctx = cfg["context_repo"]
    d = REPOS / ctx
    for _ in range(3):
        sync(ctx, cfg)
        f = d / cfg["handoff_file"]
        if not f.exists():
            return False
        s = f.read_text(encoding="utf-8")
        now = dt.datetime.now().strftime("%m-%d %H:%M")
        add = "".join(f"- {now}（叫醒器）{i['text'][:120]} —— 已叫 {i['win']} {cfg['max_wakes']} 次没动，请处理。\n" for i in items)
        m = re.search(r"^## " + re.escape(cfg["escalate_section"]) + r"\s*\n(\s*（[^\n]*）\s*\n)?", s, re.M)
        if not m:
            return False
        s = s[:m.end()] + ("\n" if s[m.end() - 2:m.end()] != "\n\n" else "") + add + s[m.end():]
        f.write_text(s, encoding="utf-8")
        git(d, "add", cfg["handoff_file"])
        git(d, "commit", "-qm", "叫醒器：叫满次数没动的事记进升级一节")
        if subprocess.run(["git", "-C", str(d), "push", "-q"], capture_output=True, timeout=120).returncode == 0:
            return True
    return False


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    cfg = load_cfg()
    if (AGENT_HOME / cfg["pause_file"]).exists() or (BASE / cfg["pause_file"]).exists():
        return 0
    try:
        S = json.loads(STATE_F.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        S = {}
    first = not S
    for r in sorted({cfg["context_repo"]} | {b["repo"] for b in cfg["boards"]}):
        sync(r, cfg)
    now = time.time()
    found = scan(cfg)
    keys = {i["key"] for i in found}
    for k in [k for k in S if k not in keys and not k.startswith("_")]:
        del S[k]  # 状态变了或行没了：这件事结束
    S["_init"] = True
    nmax = cfg["max_wakes"]
    batch, todo, stuck = {}, [], []
    for i in found:
        e = S.setdefault(i["key"], {"first": now, "n": 0, "last": 0})
        if first and not i["age_ok"]:  # 首轮：c 类已有积压不追叫，只管以后新出现的
            e.update(n=nmax, told=True)
        if e["n"] >= nmax:
            if not e.get("told") and now - e["last"] >= cfg["retry_s"]:
                stuck.append(i)
            continue
        if not i["age_ok"] and now - e["first"] < cfg["age_s"]:
            continue
        if e["n"] and now - e["last"] < cfg["retry_s"]:
            continue
        if now < e.get("wait", 0):  # 上次目标正忙或找不到
            continue
        if i["win"] not in cfg["windows"]:
            log(f"配置里没有窗口「{i['win']}」，跳过：{i['key']}")
            continue
        batch.setdefault(i["win"], []).append(i["text"])
        todo.append(i)
    if DRY:
        for w, m in batch.items():
            print(f"要叫 {w}：{m}")
        print(f"叫满次数没动、要写进升级一节的：{[i['key'] for i in stuck]}")
        return 0
    if batch:
        res = call_model(batch, cfg)
        for i in todo:
            if res.get(i["win"]) == "SENT":
                e = S[i["key"]]
                e["n"] += 1
                e["last"] = now
                log(f"叫醒 {i['win']}（第 {e['n']} 次）：{i['key']}")
            else:
                S[i["key"]]["wait"] = now + cfg["busy_wait_s"]
                log(f"没叫成 {i['win']}（{res.get(i['win'])}），稍后再看：{i['key']}")
    if stuck and report_stuck(stuck, cfg):
        for i in stuck:
            S[i["key"]]["told"] = True
            log(f"叫满次数没动，已写进升级一节：{i['key']}")
    STATE_F.write_text(json.dumps(S, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        log(f"出错：{e}")
        sys.exit(1)
