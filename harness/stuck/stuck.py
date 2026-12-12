#!/usr/bin/env python3
"""卡住答复：定时扫各仓库的所有任务板，出现新的"卡住"才起一次 claude -p 答复。

纯脚本扫描，不花额度。"新"的意思：这一行（仓库+任务板+编号）上次扫描时不是卡住，
或者它的状态格、任务文件末尾"执行记录"和上次不同。一轮里所有新卡住合并成一次无头运行。
Claude 运行结束后重新扫一遍，把当时的卡住行记成基线，所以它自己写的答复不会再触发。

  python3 stuck.py [--config 路径]          扫一次（launchd 每 1800 秒调用）
  python3 stuck.py --dry [--config 路径]    只列出新卡住，不起 Claude、不记基线

运行目录默认 $AGENT_HOME/stuck（AGENT_HOME 默认 ~/agent-harness；环境变量 AGENT_STUCK_HOME 可改），里面：
  repos/      各仓库的只读副本（每轮 fetch + reset，只用来扫）
  work/       每次答复一个新克隆的工作目录，keep_work_days 天后删
  state.json  基线：{键: 签名}；失败次数
  PAUSE       有它就不扫；$AGENT_HOME/PAUSE（全体暂停）也认
配置默认 $AGENT_HOME/stuck/config.json，见 examples/config/stuck.example.json。
自测用参数（或环境变量 AGENT_STUCK_HOME / AGENT_STUCK_LOGDIR / AGENT_STUCK_REMOTE）：
  --home <目录>  --logdir <目录>  --remote <file:///path/{repo}.git，把远端换成本地裸仓>
只用标准库，Python 3.8 起。
"""
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path


def _opt(flag, env, default):
    if flag in sys.argv:
        return sys.argv[sys.argv.index(flag) + 1]
    return os.environ.get(env, default)


AGENT_HOME = Path(os.environ.get("AGENT_HOME", Path.home() / "agent-harness")).expanduser()
CFG_F = Path(_opt("--config", "AGENT_STUCK_CONFIG", AGENT_HOME / "stuck" / "config.json")).expanduser()
DEFAULTS = {
    "github_owner": "your-org",
    "remote": "https://github.com/{owner}/{repo}.git",
    "repos": ["context", "workhub"],
    "context_repo": "context",
    "rules_hint": "context 仓库的 README.md（总规矩）",
    "owner_todo_file": "状态/待负责人.md",
    "owner_todo_section": "待负责人",
    "owner_todo_max": 3,
    "discuss_routes": [],
    "discuss_default": "对应项目状态文件的「待讨论」",
    "ssh_readonly_hosts": [],
    "model": "opus",
    "effort": "high",
    "timeout_s": 3600,
    "max_fails": 3,
    "keep_work_days": 3,
    "timezone": "UTC",
    "commit_trailer": "",
    "quota_fallback_default_account": True,
}
try:
    CFG = dict(DEFAULTS, **json.loads(CFG_F.read_text(encoding="utf-8")))
except (OSError, ValueError):
    CFG = dict(DEFAULTS)

BASE = Path(_opt("--home", "AGENT_STUCK_HOME", AGENT_HOME / "stuck")).expanduser()
REPOS, WORK, STATE = BASE / "repos", BASE / "work", BASE / "state.json"
LOGDIR = Path(_opt("--logdir", "AGENT_STUCK_LOGDIR", AGENT_HOME / "logs" / "stuck")).expanduser()
REMOTE = _opt("--remote", "AGENT_STUCK_REMOTE", CFG["remote"])
NAMES = tuple(CFG["repos"])
os.environ["TZ"] = CFG["timezone"]
time.tzset()
os.environ["PATH"] = os.pathsep.join([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                                      "/usr/bin", "/bin", "/usr/sbin", "/sbin", os.environ.get("PATH", "")])


def url_of(name):
    return REMOTE.format(owner=CFG["github_owner"], repo=name)


def now():
    return dt.datetime.now()


def log(msg):
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = f"{now():%Y-%m-%d %H:%M:%S} {msg}"
    with open(LOGDIR / f"stuck-{now():%Y-%m}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


def git(repo, *a):
    r = subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(a)}：{r.stderr.strip()[:300]}")
    return r.stdout


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


# ---------- 扫描 ----------
def board_rows(text):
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
        yield dict(zip(hdr, cells))


def exec_record(board_path, cell):
    """任务文件末尾"执行记录"一节的原文；找不到文件就返回空。"""
    m = re.search(r"\]\(([^)#]+\.md)", cell or "")
    if not m:
        return "", ""
    p = (board_path.parent / m.group(1)).resolve()
    if not p.exists():
        return "", ""
    text = p.read_text(encoding="utf-8", errors="ignore")
    i = text.find("执行记录")
    return (text[i:] if i >= 0 else ""), p


def scan(root_of):
    """返回 {键: 信息}。键 = 仓库:任务板:编号。"""
    out = {}
    for name in NAMES:
        root = root_of(name).resolve()
        for p in sorted(root.rglob("*任务板*.md")):
            if ".git" in p.parts:
                continue
            rel = p.relative_to(root).as_posix()
            for row in board_rows(p.read_text(encoding="utf-8")):
                st = row.get("状态", "")
                if not st.startswith("卡住"):
                    continue
                tid = re.sub(r"[*`]", "", row.get("编号", "")).strip()
                if not tid:
                    continue
                rec, tf = exec_record(p, row.get("任务文件", ""))
                sig = hashlib.sha256((st + "\n" + rec).encode()).hexdigest()[:16]
                tf_rel = tf.relative_to(root).as_posix() if tf else ""
                out[f"{name}:{rel}:{tid}"] = {"repo": name, "board": rel, "id": tid, "task_file": tf_rel,
                                             "status": st, "sig": sig}
    return out


def sync(dest):
    dest.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        d = dest / name
        if not (d / ".git").exists():
            subprocess.run(["git", "clone", "-q", url_of(name), str(d)], check=True, capture_output=True)
        git(d, "fetch", "-q", "origin")
        git(d, "reset", "-q", "--hard", "origin/HEAD")


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": {}, "fails": {}}


def save_state(s):
    BASE.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


# ---------- 答复 ----------
def prompt_for(items, wd):
    lst = "\n".join(f"- {it['id']}：{it['repo']}/{it['board']}，任务文件 {it['repo']}/{it['task_file'] or '（任务板里没链接）'}，"
                    f"状态「{it['status']}」" for it in items)
    clones = "、".join(f"{wd}/{n}" for n in NAMES)
    routes = "".join(f"   - {r['match']} 相关的写进 {r['target']}；\n" for r in CFG["discuss_routes"])
    routes += f"   - 其他的写进{CFG['discuss_default']}。\n"
    ctx, todo, sec = CFG["context_repo"], CFG["owner_todo_file"], CFG["owner_todo_section"]
    hosts = CFG["ssh_readonly_hosts"]
    ssh_rule = (f"- 可以用 {'、'.join(f'`ssh {h}`' for h in hosts)} 只读查看情况（ls、cat、查进程、查磁盘之类），"
                "不在远端改任何东西、不起任务。\n") if hosts else ""
    trailer = f"，末尾加一行 {CFG['commit_trailer']}" if CFG["commit_trailer"] else ""
    return f"""你是主控机上的 Claude Code（卡住答复），无人值守运行，没有人可以回答问题。

下面这些任务的执行方写了"卡住"，等 Claude 在仓库里答复：
{lst}

各仓库的新克隆在 {clones}。只用这些克隆改、提交、推送（推送前先 git pull --rebase，被拒就 pull 后重试）。

先读 {CFG['rules_hint']}，再逐个读上面每个任务所在的任务板（看执行规矩）、任务文件和执行记录。然后逐个处理：

1. 在授权范围内能定的（工程实现、怎么绕过某个技术问题、按已有方案和规则就能回答的）：在该任务文件末尾"执行记录"里追加一节，标题写「日期 时间 Claude 答复」，写清答复和依据；把任务板上这一行的状态改成"待领取（已答复）"，让执行方自动重领。
2. 涉及科学或业务选择（目标、边界、数据范围、模型、指标、阈值、验收标准）的，不要自己定，转给负责该项目的窗口：
{routes}   在执行记录里写一句"已转交某窗口，见某文件"，任务保持"卡住"。
3. 五类红线（重大财务、证券交易、不可逆删除、正式对外提交或发信、扩大权限），或者确实只有负责人（owner）本人能做的（本人登录、扫码、输密码、线下手续）：写进 {ctx} 仓库 `{todo}` 的"{sec}"一节（整节最多 {CFG['owner_todo_max']} 条，每条一行，写明为什么非负责人不可；原来写"无"的那行换掉），执行记录里写一句"已登记待负责人"，任务保持"卡住"。
4. 标着"负责人暂停"的不动。

规矩：
- 只改上面这些任务的任务板那一行、任务文件末尾的执行记录、以及第 2、3 条说的待讨论和待负责人；其他文件一律不改，不删文件。
{ssh_rule}- 不确定能不能定的，按第 2、3 条转交，不要猜。
- 答复写中文，结论先行，短。
- 全部处理完提交并推送，提交信息写"卡住答复：编号列表"{trailer}。
"""


QUOTA = re.compile(r"hit your .{0,20}limit|usage.?limit|rate.?limit|Too Many Requests", re.I)


def run_claude(items):
    wd = WORK / f"stuck-{now():%Y%m%d-%H%M%S}"
    wd.mkdir(parents=True)
    for name in NAMES:
        subprocess.run(["git", "clone", "-q", url_of(name), str(wd / name)], check=False)
    prompt = prompt_for(items, wd)
    d = f"/{wd}/**"
    allowed = ["Read", "Glob", "Grep", f"Edit({d})", "Bash(git *)", "Bash(cd *)",
               *[f"Bash(ssh {h} *)" for h in CFG["ssh_readonly_hosts"]],
               "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(tail *)", "Bash(wc *)", "Bash(grep *)",
               "Bash(sed -n *)", "Bash(date *)", "Bash(date)", "Bash(diff *)", "Bash(sort *)", "Bash(find *)"]
    cmd = ["claude", "-p", prompt, "--model", CFG["model"], "--effort", CFG["effort"], "--add-dir", str(wd),
           "--allowedTools", *allowed, "--output-format", "text"]
    logf = LOGDIR / f"claude-{now():%Y%m%d-%H%M%S}.log"
    log(f"起 Claude 答复 {', '.join(it['id'] for it in items)}，工作目录 {wd}，日志 {logf}")

    def once(env=None, mode="wb"):
        with open(logf, mode) as fo:
            if mode == "wb":
                fo.write(prompt.encode() + b"\n===== output\n")
            fo.flush()
            p = subprocess.Popen(cmd, cwd=str(wd), stdin=subprocess.DEVNULL, stdout=fo, stderr=subprocess.STDOUT,
                                 start_new_session=True, env=env)
            try:
                return p.wait(timeout=CFG["timeout_s"])
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGTERM)
                time.sleep(10)
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                return -9

    rc = once()
    log(f"Claude 结束，退出码 {rc}")
    # 兜底：用 CLAUDE_CONFIG_DIR 指定的副账号额度用完时，去掉该变量、用本机默认账号重跑一次
    if rc != 0 and CFG["quota_fallback_default_account"] and os.environ.get("CLAUDE_CONFIG_DIR") and \
            QUOTA.search(logf.read_text(encoding="utf-8", errors="replace").split("===== output", 1)[-1]):
        log("副账号额度不足，改用默认账号重跑一次（兜底）")
        with open(logf, "ab") as fo:
            fo.write("\n===== 默认账号重跑 output\n".encode())
        rc = once({k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}, "ab")
        log(f"默认账号重跑结束，退出码 {rc}")
    if rc != 0:  # 把最后几行（如"hit your limit · resets …"）带进日志，熔断器据此判断额度类失败
        tail = [l for l in logf.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()][-3:]
        for l in tail:
            log(f"Claude 输出：{l[:200]}")
    return rc


def cleanup_work(days):
    if WORK.exists():
        cutoff = time.time() - days * 86400
        for d in WORK.iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)


def main(dry=False):
    if (BASE / "PAUSE").exists() or (AGENT_HOME / "PAUSE").exists():
        log("有 PAUSE 文件，不扫")
        return 0
    lock = BASE / "lock"
    BASE.mkdir(parents=True, exist_ok=True)
    try:
        lock.mkdir()
    except FileExistsError:
        try:
            if alive(int((lock / "pid").read_text())):
                log("上一轮还在跑，跳过")
                return 0
        except (OSError, ValueError):
            pass
        shutil.rmtree(lock, ignore_errors=True)
        lock.mkdir()
    (lock / "pid").write_text(str(os.getpid()))
    try:
        sync(REPOS)
        cur = scan(lambda n: REPOS / n)
        st = load_state()
        seen, fails = st.get("seen", {}), st.get("fails", {})
        new = [v for k, v in cur.items() if seen.get(k) != v["sig"] and fails.get(f"{k}@{v['sig']}", 0) < CFG["max_fails"]]
        if not new:
            log(f"没有新卡住（现有卡住 {len(cur)} 条），不起 Claude")
            st["seen"] = {k: v["sig"] for k, v in cur.items()}
            if not dry:
                save_state(st)
            return 0
        log(f"新卡住：{', '.join(it['id'] for it in new)}（现有卡住 {len(cur)} 条）")
        if dry:
            return 0
        rc = run_claude(new)
        sync(REPOS)
        after = scan(lambda n: REPOS / n)
        new_keys = {f"{i['repo']}:{i['board']}:{i['id']}" for i in new}
        if rc != 0:  # 失败的下轮重试，同一签名最多 max_fails 次
            for it in new:
                fk = f"{it['repo']}:{it['board']}:{it['id']}@{it['sig']}"
                fails[fk] = fails.get(fk, 0) + 1
                if fails[fk] >= CFG["max_fails"]:
                    log(f"{it['id']} 连续失败 {CFG['max_fails']} 次，签名不变前不再试")
            st["seen"] = {k: v["sig"] for k, v in after.items() if k not in new_keys}
        else:
            st["seen"] = {k: v["sig"] for k, v in after.items()}
            fails = {}
        for k, v in after.items():
            if k in new_keys:
                log(f"{v['id']} 答复后仍是「{v['status']}」（转交或待负责人）")
        st["fails"] = fails
        save_state(st)
        cleanup_work(CFG["keep_work_days"])
        return 0
    except Exception as e:  # noqa: BLE001
        log(f"出错：{e}")
        return 1
    finally:
        shutil.rmtree(lock, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(dry="--dry" in sys.argv))
