#!/usr/bin/env python3
"""poll.py：多机多 agent 的"自动领活"脚本。

定时（launchd / cron / Windows 计划任务，建议每 5 分钟）跑一次。纯脚本，没活不调用任何模型：
扫若干 git 仓库里所有文件名含"任务板"的 markdown 表格，挑"执行方"含本机名（或写"按需"且本机资源够）、
"状态"以"待领取"开头的行，为每张卡起一个独立的无头进程（claude -p / codex exec / agy），
每张卡用自己的工作目录和仓库新克隆，限并行数。

  python3 poll.py              轮询一次
  python3 poll.py --dry        只列出会领哪些，不起进程
  python3 poll.py --count      打印本机在跑几张卡
  python3 poll.py --stop       立即停止：在跑的卡在任务板上写成"卡住（负责人暂停…）"，再结束进程树（先放 PAUSE）
  python3 poll.py --status     打印本机状态 JSON（给主控机的算力占用收集脚本）
  python3 poll.py --run <仓库> <任务板路径> <编号> <引擎>   内部用：单张卡的执行进程

机制
  任务板    表头含"编号""状态"的 markdown 表格；常用列：编号 | 任务 | 执行方 | 状态 | 执行者 | 开始 | 任务文件 | 验收标准。
            代码块里的表格不算。"待领取（等…/暂缓/先别/别领/勿领）"或写了"等依赖/等前提"的不领。
  抢单      领取 = 改任务板那一行并 git push；先推上去的算领到，推送被拒、发现已被别人领走就放弃。
            推送冲突先 pull --rebase；变基冲突时以远端为底重放：任务板按编号合并行（本次改过的行以自己为准），
            其余文本两边都留（git merge-file --union），二进制以自己为准。
  租约      running/<编号>.pid 登记进程（Windows 记创建时间防 PID 复用），执行期间每 2 分钟写 running/<编号>.hb 心跳；
            进程没了登记自动清掉。外部收集脚本可据心跳判断断租、把卡退回待领取。
  引擎      执行方里先写的那个：Claude / Codex / Gemini（含 Hydrogen/Carbon/Neon 档名）。没写用 default_engine。
            Claude、Codex 自己改任务板领取；Gemini（agy）由本脚本代领、代提交、代推送。
  模型强度  卡上写了 Haiku/Sonnet/Opus、"思考强度 X"、Gemini 档名就照写；没写按任务名猜：
            机械活（取数、校验、格式…）→ haiku / Codex low / Gemini light；要判断的（设计、裁定、审稿…）→ opus / max / judge；
            查新核对写文档 → medium / light；其余 → sonnet / high / default。
  换线      Codex 没额度或本机没 Codex：执行方写了"或 Gemini"的转 Gemini；本机有 Claude 且替补号没到留底线的转 Claude；
            卡上写"必须 Codex"的排队等额度。不用跑命令的文档类卡，本机有 Gemini 时默认交 Gemini。
  多账号    codex_accounts（多个 CODEX_HOME）、gemini_accounts（多个"假家目录"）按顺序用，额度用完换下一个；
            Claude 用 claude_config_dir 指定的号，claude_fallback_main 为真时再退到默认登录号。
            quota_report 打开时记录 Codex 额度恢复时间，期间 Codex 卡排队，并定期试跑一句看是否提前恢复。
  按需卡    执行方写「按需（CPU 8 核，内存 16G，显存 8G，HPC，Codex）」，不点名机器；各机拿需求和本机 caps 比对。
  防超载    按需卡占用记账（running/<编号>.need.json，需求 ≤ caps − 已占用）；每轮最多领一张按需卡；
            领前实测 CPU 负载、可用内存、剩余显存；任务文件里「资源：…」声明的卡也看实时余量。
  主人优先  放了 OWNER_BUSY 标记文件、（Windows）负责人自己的程序负载高、或最近动过键盘鼠标，本机不领新卡。
  上限      板内写「待验收上限：N」（默认 8，0 不限）：待验收张数到上限就不领这块板的新卡（写"突击"的照领）；
            line_limits_file 给每块板设"进行中"上限。priority_boards 里的板先领。
  代领      proxy_for（只配在主控机）：别的机器接不了（没 Codex、没额度、没登 Gemini）而空转检查确认那台空着的卡，
            由本机领下，命令经 ssh 到那台去跑。

配置：$AGENT_HOME/config.json（AGENT_HOME 默认 ~/agent-harness；AGENT_CONFIG 可换文件名）。见 examples/config/poll.example.json。
  machine / engines / default_engine / max_parallel / scan_repos / work_repos / context_repo
  github_owner / repo_url_template（默认 https://github.com/{owner}/{repo}.git，可写 file:///…/{repo}.git）
  timezone（任务板上写的时间，IANA 名或 "UTC+8"，默认 UTC）/ proxy / no_proxy / logdir / timeout_hours / git_timeout
  only / exclude / caps / ondemand_delay_min / max_load / mem_reserve_gb / gpu_reserve_gb / wip_default
  codex_accounts / codex_lock / codex_model / codex_extra_args / claude_config_dir / claude_fallback_main / claude_floor_pct
  claude_session_floor_pct / claude_extra_allowed_tools / gemini_accounts / gemini_models / agy_claude_models
  gemini_run_commands / gemini_light_only / gemini_floor_pct / priority_boards / line_limits_file / compute_table
  proxy_for / proxy_wait_min / proxy_doc_only / proxy_notes / proxy_extra_tools / light_doc_machine
  prompt_preamble / prompt_extra / quota_report / quota_alert_file / account_label / notify_cmd
  Windows：git_exe / codex_exe / agy_exe / clone_reference / git_author / codex_safe_dirs / win_priority / reserve_cores
  owner_policy / owner_heavy_procs / yield_if_user_active_min / report_user_idle / gpu_total_gb / gpu_name / compute_node
各项含义见 README.md。只用标准库，Python 3.8 起（timezone 用 IANA 名需 3.9+ 的 zoneinfo）。
"""
import datetime as dt
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

IS_WIN = os.name == "nt"
BASE = Path(os.environ.get("AGENT_HOME", Path.home() / "agent-harness"))
CFG = json.loads((BASE / os.environ.get("AGENT_CONFIG", "config.json")).read_text(encoding="utf-8-sig"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
REPOS, WORK, RUNNING = BASE / "repos", BASE / "work", BASE / "running"
LOGDIR = Path(os.path.expanduser(CFG.get("logdir", str(BASE / "logs"))))
OWNER = CFG.get("github_owner", "your-org")
URL_TMPL = CFG.get("repo_url_template", "https://github.com/{owner}/{repo}.git")
CONTEXT = CFG.get("context_repo", "context")  # 放规则、状态、额度告警的仓库
WORK_REPOS = CFG.get("work_repos") or CFG["scan_repos"]  # 每张卡克隆给执行方的仓库
OWNER_FLAG = "OWNER_BUSY"  # 负责人放这个文件 = 本机自用，不派新活
TZNAME = CFG.get("timezone", "UTC")
COMPUTE_TABLE = REPOS / CONTEXT / CFG.get("compute_table", "status/compute.json")  # 主控机收集脚本生成的算力占用表（可选）


def repo_url(name):
    return URL_TMPL.format(owner=OWNER, repo=name)


def _board_tz():
    m = re.fullmatch(r"(?:UTC|GMT)?\s*([+-]\d{1,2})(?::?(\d{2}))?", TZNAME.strip())
    if TZNAME.strip().upper() in ("UTC", "GMT"):
        return dt.timezone.utc
    if m:
        sign = -1 if m.group(1).startswith("-") else 1
        return dt.timezone(sign * dt.timedelta(hours=abs(int(m.group(1))), minutes=int(m.group(2) or 0)))
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(TZNAME)
    except Exception:
        return dt.timezone.utc


BOARD_TZ = _board_tz()
if hasattr(time, "tzset") and "/" in TZNAME:  # Mac/Linux 让日志也用同一时区；Windows 没有 tzset，日志用本机时间
    os.environ["TZ"] = TZNAME
    time.tzset()
os.environ["PATH"] = os.pathsep.join([str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                                      "/usr/bin", "/bin", "/usr/sbin", "/sbin", os.environ.get("PATH", "")])
if CFG.get("proxy"):  # 连 GitHub 和模型 API 都走代理（git、codex 子进程都继承）
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        os.environ[k] = CFG["proxy"]
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = CFG.get("no_proxy", "localhost,127.0.0.1")


def now():
    return dt.datetime.now()


def board_now():
    """写任务板用的时间（配置 timezone）。"""
    return dt.datetime.now(BOARD_TZ).replace(tzinfo=None)


def exe(name):
    return CFG.get(f"{name}_exe") or os.environ.get(f"AGENT_{name.upper()}") or name


# Windows 上的子进程：新进程组、不弹窗、低优先级（子孙继承）
WIN_FLAGS = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
             | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


def detach_kw():
    if not IS_WIN:
        return {"start_new_session": True}
    flags = WIN_FLAGS
    if CFG.get("win_priority") == "idle":  # 负责人日常在用的机器：任务用最低优先级，不影响前台
        flags = (flags & ~getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
    return {"creationflags": flags}


def kill_tree(pid, gentle=False):
    if IS_WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGTERM if gentle else signal.SIGKILL)
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def log(msg):
    LOGDIR.mkdir(parents=True, exist_ok=True)
    line = f"{now():%Y-%m-%d %H:%M:%S} {msg}"
    with open(LOGDIR / f"poll-{now():%Y-%m-%d}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line)


NET_ERR = re.compile(r"handshake|unable to access|无法访问|timed out|Could not resolve|Connection reset|early EOF|RPC failed", re.I)


# 所有 git 都加超时（慢网络下 clone 可能卡几个小时、占住任务位）：
# 超时杀掉整个进程树，重试一次，再超时就放弃本轮。
GIT_TIMEOUT = int(CFG.get("git_timeout", 600))
# 传输中途卡住（低于 1 KB/s 持续 2 分钟）由 git 自己断开；这两个变量也传给 Codex、Claude 子进程里的 git。
os.environ.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1000")
os.environ.setdefault("GIT_HTTP_LOW_SPEED_TIME", "120")


def run_git(args, cwd=None):
    """跑一次 git，返回 (退出码, stdout, stderr)；超时返回 124。"""
    kw = detach_kw()
    p = subprocess.Popen([exe("git"), *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **kw)
    try:
        out, err = p.communicate(timeout=GIT_TIMEOUT)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        p.communicate()
        return 124, "", f"git {args[0] if args[0] != '-C' else args[2]} 超过 {GIT_TIMEOUT} 秒没完成，已杀掉"


def git_retry(args, cwd=None, before_retry=None):
    """网络类错误最多试 4 次；超时最多试 2 次（重试一次）。返回最后一次的 (rc, out, err)。"""
    timeouts = 0
    for i in range(4):
        rc, out, err = run_git(args, cwd)
        if rc == 0:
            return rc, out, err
        if rc == 124:
            timeouts += 1
            log(err)
            if timeouts >= 2:
                break
        elif not NET_ERR.search(err):
            break
        if i < 3:
            if before_retry:
                before_retry()
            time.sleep(15 * (i + 1))
    return rc, out, err


def git(repo, *a, check=True):
    rc, out, err = git_retry(["-C", str(repo), *a])
    if check and rc != 0:
        raise RuntimeError(f"git {' '.join(a)}：{err.strip()[:300]}")
    return out


def proc_birth(pid):
    """Windows：进程创建时间（防 PID 复用）；进程已结束或查不到返回 None。其他系统返回 None。"""
    if not IS_WIN or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        # 拒绝访问 = 进程在，只是别的登录会话（如经 SSH 查计划任务起的进程）看不了；当作还活着，不删登记
        return -1 if ctypes.get_last_error() == 5 else None
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
            return None
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def alive(pid, birth=None):
    if IS_WIN:  # Windows 上 os.kill(pid, 0) 会直接结束那个进程，不能用
        b = proc_birth(pid)
        return b is not None and (birth is None or b == -1 or b == birth)
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def read_pidfile(f):
    """running/<编号>.pid：'pid 引擎 日志路径 [birth=…]'（巡检脚本可读第三列找日志）。返回 (pid, birth, 引擎)。"""
    try:
        raw = f.read_text(encoding="utf-8")
    except OSError:
        return -1, None, ""
    if raw.lstrip().startswith("{"):  # 兼容 JSON 格式的登记 {"pid":…, "birth":…}
        try:
            d = json.loads(raw)
            return int(d["pid"]), (int(d["birth"]) if d.get("birth") else None), "codex"
        except (ValueError, KeyError, TypeError):
            return -1, None, ""
    try:
        parts = raw.split()
        pid = int(parts[0])
    except (ValueError, IndexError):
        return -1, None, ""
    birth = next((int(x[6:]) for x in parts if x.startswith("birth=") and x[6:].isdigit()), None)
    return pid, birth, parts[1] if len(parts) > 1 else ""


# ---------- 任务板 ----------
def split_cells(line):
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def board_rows(text):
    hdr = None
    fence = ""
    for line in text.splitlines():
        st = line.strip()
        m = re.match(r"^(`{3,}|~{3,})", st)
        if fence:  # 代码块里的表格不算
            if m and st.startswith(fence) and set(st) == {fence[0]}:
                fence = ""
            continue
        if m:
            fence, hdr = m.group(1), None
            continue
        if not line.lstrip().startswith("|"):
            hdr = None
            continue
        cells = split_cells(line)
        if hdr is None:
            if "编号" in cells and "状态" in cells:
                hdr = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        yield dict(zip(hdr, cells))


def pick_engine(executor):
    """执行方里先写的那个引擎（「Codex 或 Claude」是 Codex 优先、Claude 替补）。"""
    hits = [(m.start(), e) for e, pat in (("claude", r"Claude"), ("codex", r"Codex"), ("gemini", r"Gemini|Hydrogen|Carbon|Neon"))
            for m in [re.search(pat, executor, re.I)] if m]
    return min(hits)[1] if hits else CFG.get("default_engine")


# gemini_run_commands（默认关）：打开后 agy 可以跑终端命令（--dangerously-skip-permissions），能接实验卡。
# 属扩大权限，负责人确认后逐台在 config.json 打开；撤：删掉这一项或设 false。
GEMINI_CMD_NOTE = ("你可以运行终端命令。只在本轮工作目录里改文件；不碰留出数据；凭据只经管道交给程序、不显示内容；"
                   "五类红线（重大财务、证券交易、不可逆删除、正式对外提交或发信、扩大权限）遇到就写卡住停下；删东西移到废纸篓，不做强制递归删除。")
LONG_JOB_NOTE = ("\n长作业（超过本轮能等的时间）在目标机器后台起，进程命令行或工作目录带卡号；起好后状态保持「进行中」，"
                 "执行记录写清作业在哪台、日志在哪、怎么看进度，然后结束本轮。算力采集脚本按卡号续租，进程没了会自动退回待领取。\n")
GEMINI_MODELS = {"light": "gemini-4-hydrogen-high", "default": "gemini-4-neon-high", "carbon": "gemini-4-carbon-high"}


def gemini_model(executor, title=""):
    """执行方写了轻/Hydrogen/Carbon/Neon 照写的；没写按任务名：
    机械活、查新核对写文档这类简单活 Hydrogen；要判断的 Opus（agy 号里的 Claude Opus，agy_claude_models.judge；没配就 Neon）；其余 Neon。"""
    m = dict(GEMINI_MODELS, **(CFG.get("gemini_models") or {}))
    if re.search(r"轻|Hydrogen", executor, re.I):
        return m["light"]
    if re.search(r"Carbon", executor, re.I):
        return m["carbon"]
    if re.search(r"Neon", executor, re.I):
        return m["default"]
    if JUDGE.search(title):
        return (CFG.get("agy_claude_models") or {}).get("judge") or m["default"]
    if MECHANICAL.search(title) or doc_task(title):
        return m["light"]
    return m["default"]


def is_light(model):
    return "hydrogen" in model


def gemini_tier(executor, title=""):
    """按档位（不看本机把档位映射成哪个模型，避免某台把所有档都映射成轻模型时"只接简单活"失效）。"""
    if re.search(r"轻|Hydrogen", executor, re.I):
        return "light"
    if re.search(r"Carbon|Neon", executor, re.I):
        return "strong"
    if JUDGE.search(title):
        return "judge"
    if MECHANICAL.search(title) or doc_task(title):
        return "light"
    return "default"


# 「待领取（等依赖）」这类不算可领。只认这几种写法：括号一开头就是 等/暂缓/先别/别领/勿领，或任意处写 等依赖/等前提；
# 括号里的其他说明（如「不用等」）不挡。
HOLD = re.compile(r"^待领取\s*[（(]\s*(等|暂缓|先别|别领|勿领)|等依赖|等前提")

# ---------- 按需卡：卡上写资源需求、不点名机器 ----------
ONDEMAND = re.compile(r"^\s*按需")


def parse_need(ex):
    """「按需（CPU 8 核，内存 16G，HPC，Codex）」→ 需求。没写的项算 0 / 不要。"""
    def num(pat):
        m = re.search(pat, ex, re.I)
        return float(m.group(1)) if m else 0
    return {"cpu": num(r"(\d+)\s*核(?!时)"), "mem_gb": num(r"内存\s*(\d+(?:\.\d+)?)\s*G"),
            "gpu_mem_gb": num(r"显存\s*(\d+(?:\.\d+)?)\s*G") or (1 if re.search(r"显卡|GPU", ex, re.I) else 0),
            "hpc": bool(re.search(r"超算|HPC", ex, re.I)),
            "a100": num(r"A100\s*(\d+)\s*张") or (1 if re.search(r"A100", ex, re.I) else 0)}


def pool_block(need):
    """看主控机生成的算力占用表（compute_table，1 小时内的才算数）：要 HPC A100 的看剩几张。返回原因，不挡返回空。"""
    if not need.get("a100"):
        return ""
    try:
        data = json.loads(COMPUTE_TABLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if time.time() - data.get("at", 0) > 3600:
        return ""
    free = (data.get("pools", {}).get("hpc_a100") or {}).get("free")
    if free is not None and free < need["a100"]:
        return f"算力占用表：HPC A100 只剩 {free} 张，这张要 {need['a100']:g} 张"
    return ""


def caps_ok(need, caps):
    short = [k for k in ("cpu", "mem_gb", "gpu_mem_gb") if need[k] > caps.get(k, 0)]
    if (need["hpc"] or need.get("a100")) and not caps.get("hpc"):
        short.append("hpc")
    return short


def cpu_busy():
    """CPU 占用（0~1）。Linux/Mac 用 1 分钟负载 / 核数；Windows 用 GetSystemTimes 采样 2 秒。查不到返回 None。"""
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except (OSError, AttributeError):
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            def times():
                i, k, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
                ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
                return [(t.dwHighDateTime << 32) | t.dwLowDateTime for t in (i, k, u)]
            i1, k1, u1 = times()
            time.sleep(2)
            i2, k2, u2 = times()
            total = (k2 - k1) + (u2 - u1)  # 内核时间里含空闲时间
            return 1 - (i2 - i1) / total if total else None
        except Exception:
            pass
    return None


def mem_free_gb():
    """实时可用内存（GB）。查不到返回 None。"""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) / 1048576
        elif sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=10).stdout
            page = int(re.search(r"page size of (\d+)", out).group(1))
            pages = sum(int(re.search(k + r":\s+(\d+)", out).group(1))
                        for k in ("Pages free", "Pages inactive", "Pages speculative"))
            return pages * page / 1024 ** 3
        elif os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.ap / 1024 ** 3
    except Exception:
        pass
    return None


def gpu_free_gb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15).stdout
        vals = [float(x) for x in out.split()]
        return max(vals) / 1024 if vals else None
    except Exception:
        return None


_SNAP = {}


def snapshot(key, fn):
    """同一轮里实时量只量一次（Windows 的 CPU 采样要 2 秒）。"""
    if key not in _SNAP:
        _SNAP[key] = fn()
    return _SNAP[key]


def used_caps():
    """正在跑的按需卡占着的资源（占用账）。进程已经没了的账目顺手清掉。"""
    used = {"cpu": 0, "mem_gb": 0, "gpu_mem_gb": 0}
    RUNNING.mkdir(parents=True, exist_ok=True)
    for f in RUNNING.glob("*.need.json"):
        pid, birth, _ = read_pidfile(RUNNING / (f.name[:-len(".need.json")] + ".pid"))
        if not alive(pid, birth):
            f.unlink(missing_ok=True)
            continue
        try:
            need = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for k in used:
            used[k] += need.get(k, 0)
    return used


def machine_busy(need=None):
    """本机忙不忙、负责人在不在用、实时余量够不够（只用于按需卡）。返回原因字符串，不忙返回空。"""
    load = snapshot("cpu", cpu_busy)
    if load is not None and load > CFG.get("max_load", 0.7):
        return f"CPU 占用 {load:.2f}"
    if need:
        free = snapshot("mem", mem_free_gb)
        want = need.get("mem_gb", 0) + CFG.get("mem_reserve_gb", 2)
        if free is not None and free < want:
            return f"可用内存 {free:.1f}G，不够 {want:g}G"
        if need.get("gpu_mem_gb"):
            g = snapshot("gpu", gpu_free_gb)
            if g is None or g < need["gpu_mem_gb"] + CFG.get("gpu_reserve_gb", 0):  # 给负责人留一部分显存
                return "剩余显存不够" if g is not None else "查不到显存"
    mins = CFG.get("yield_if_user_active_min")
    if mins:
        idle = user_idle_min()
        if idle is not None and idle < mins:
            return f"负责人 {idle:.0f} 分钟前还在用"
    return ""


def user_idle_min():
    """Windows：键盘鼠标多少分钟没动（只在登录会话里准；经 SSH 或不登录跑时查不到，返回 None）。"""
    if not IS_WIN:
        return None
    try:
        import ctypes

        class LII(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        lii = LII()
        lii.cbSize = ctypes.sizeof(LII)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return ((ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 60000  # 开机超 49.7 天计数会回绕
    except Exception:
        pass
    return None


# ---------- 本机状态（每轮写 status.json，主控机的收集脚本经 --status 收）----------
def mem_total_gb():
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo") as f:
                return int(f.readline().split()[1]) / 1048576
        if sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=10).stdout) / 1024 ** 3
        if IS_WIN:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
                           [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.tp / 1024 ** 3
    except Exception:
        pass
    return None


def gpu_status():
    """[{name, util, used_gb, total_gb}]。NVIDIA 用 nvidia-smi；Windows 上非 NVIDIA 的卡用系统性能计数器，总显存取配置 gpu_total_gb。"""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20).stdout
        gs = []
        for line in out.strip().splitlines():
            n, u, used, tot = [x.strip() for x in line.split(",")]
            gs.append({"name": n, "util": float(u), "used_gb": round(float(used) / 1024, 1), "total_gb": round(float(tot) / 1024, 1)})
        if gs:
            return gs
    except Exception:
        pass
    if IS_WIN and CFG.get("gpu_total_gb"):
        ps = ("$u=(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage','\\GPU Engine(*engtype_Compute*)\\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples | Measure-Object CookedValue -Sum;"
              "$m=(Get-Counter '\\GPU Adapter Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples | Measure-Object CookedValue -Maximum;"
              "'{0} {1}' -f $u.Sum, $m.Maximum")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60).stdout.split()
            return [{"name": CFG.get("gpu_name", "GPU"), "util": round(min(float(out[0]), 100), 1),
                     "used_gb": round(float(out[1]) / 1024 ** 3, 1), "total_gb": CFG["gpu_total_gb"]}]
        except Exception:
            pass
    return []


def status_now(live=True):
    """本机此刻的状态。live=False 时不采 CPU、显卡（经 SSH 查、旧快照不新鲜时补采用 live=True）。"""
    st = {"machine": CFG["machine"], "at": time.time(), "cores": os.cpu_count(), "paused": (BASE / "PAUSE").exists(),
          "owner_flag": (BASE / OWNER_FLAG).exists()}
    st["engines"] = CFG.get("engines")
    if CFG.get("gemini_light_only"):
        st["gemini_light_only"] = True
    if "gemini" in (CFG.get("engines") or []) and live == "poll":
        st["gemini_low"] = bool(gemini_spare())
    if CFG.get("compute_node"):  # 本机另有可远程起作业的计算节点（如 WSL），原样上报
        st["compute_node"] = CFG["compute_node"]
    if live:
        busy = cpu_busy()
        st.update(cpu_busy=None if busy is None else round(busy, 2), mem_free_gb=mem_free_gb(),
                  mem_total_gb=mem_total_gb(), gpus=gpu_status())
        for k in ("mem_free_gb", "mem_total_gb"):
            st[k] = None if st[k] is None else round(st[k], 1)
        # 只在计划任务的登录会话里采才准（经 SSH 现采读到的是 SSH 会话自己的）；只对配置了 report_user_idle 的机器采
        st["user_idle_min"] = user_idle_min() if CFG.get("report_user_idle") and live == "poll" else None
        if CFG.get("owner_policy"):
            o = snapshot("owner", owner_load)
            st["owner"] = o
            st["owner_heavy"] = owner_heavy(o)
    st["running"] = []
    for f in sorted(RUNNING.glob("*.pid")) if RUNNING.exists() else []:
        pid, birth, eng = read_pidfile(f)
        if alive(pid, birth):
            h = read_hb(f.stem)
            st["running"].append({"id": f.stem, "engine": eng, "hb": h.get("at"), "out": h.get("out")})
    try:
        until = json.loads(QUOTA_FILE.read_text(encoding="utf-8")).get("until")
        st["codex_quota_until"] = until if until and until > time.time() else None
    except (OSError, ValueError):
        st["codex_quota_until"] = None
    if CFG.get("caps"):
        st["caps"] = CFG["caps"]
    return st


def write_status():
    try:
        (BASE / "status.json").write_text(json.dumps(status_now(live="poll"), ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        log(f"写本机状态出错（不影响领活）：{e}")


def print_status():
    """给主控机的收集脚本：用本轮快照（15 分钟内），过期就现采；在跑的卡、暂停、额度总是现查。"""
    try:
        snap = json.loads((BASE / "status.json").read_text(encoding="utf-8"))
        fresh = time.time() - snap.get("at", 0) < 900
    except (OSError, ValueError):
        snap, fresh = {}, False
    st = status_now(live=not fresh)
    if fresh:
        snap.update({k: st[k] for k in ("paused", "owner_flag", "running", "codex_quota_until")})
        st = snap
    st["snapshot_fresh"] = fresh
    print(json.dumps(st, ensure_ascii=False))


def ondemand_waited(tid, minutes=None):
    """按需卡第一次被本机看到后，等够 ondemand_delay_min 分钟才领（代领卡另给分钟数）。"""
    f = BASE / "ondemand_seen.json"
    try:
        seen = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    first = seen.setdefault(tid, time.time())
    f.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    return time.time() - first >= (CFG.get("ondemand_delay_min", 0) if minutes is None else minutes) * 60


ONDEMAND_NEED = {}  # 本轮挑中的按需卡的需求，起进程时写进占用账

# 待验收上限（看板的在制品上限）：一块板"待验收"的卡到了上限，
# 就不领这块板的新卡，先让验收追上来。板文件里写一行「待验收上限：N」可改，没写用默认值；写 0 表示不限。
# 例外：状态或执行方里写了"突击"的卡（额度快到期的储备突击）照领。
WIP_DEFAULT = 8
WIP_LINE = re.compile(r"待验收上限[：:]\s*(\d+)")
SPRINT = re.compile(r"突击")


def wip_block(text):
    """返回 (待验收张数, 上限)；超限时上限 > 0 且张数 >= 上限。"""
    m = WIP_LINE.search(text)
    cap = int(m.group(1)) if m else CFG.get("wip_default", WIP_DEFAULT)
    n = sum(1 for r in board_rows(text) if r.get("状态", "").startswith("待验收"))
    return n, cap


# ---------- 简化版调度 ----------
# 借的思路：k8s 的 requests（卡上声明资源）、调度器按声明和实时余量匹配、PriorityClass（priority_boards 先领）、
# ResourceQuota（每条线进行中上限），HTCondor 的"主人优先"（负责人在用就不派）。
RES_LINE = re.compile(r"^\s*[-*]?\s*\**资源\**\s*[：:]\s*(.+)$", re.M)
LIMITS_FILE = CFG.get("line_limits_file", "line-limits.json")  # context 仓库里的相对路径


def priority(repo, rel):
    """数字小的先领：priority_boards 里列的"仓库/路径前缀"最先，其余照旧。"""
    key = f"{repo}/{rel}"
    return 0 if any(key.startswith(x) for x in CFG.get("priority_boards", [])) else 1


def declared_need(root, board_path, row):
    """任务文件里「资源：池，量，预计时长」那行 → (原文, 需求)。没写返回 (None, None)。"""
    m = re.search(r"\]\(([^)]+)\)", row.get("任务文件", ""))
    if not m:
        return None, None
    f = (board_path.parent / m.group(1)).resolve()
    try:
        if not str(f).startswith(str(root.resolve())):
            return None, None
        hit = RES_LINE.search(f.read_text(encoding="utf-8"))
    except OSError:
        return None, None
    if not hit:
        return None, None
    text = hit.group(1).strip()
    need = parse_need(text)
    if re.search(r"超算|写作", text) and not re.search(r"本地", text):
        need.update(cpu=0, mem_gb=0, gpu_mem_gb=0)  # HPC、写作不占本机 CPU 内存，本机只管提交和看作业
    return text, need


def line_limits():
    try:
        d = json.loads((REPOS / CONTEXT / LIMITS_FILE).read_text(encoding="utf-8"))
        return d.get("in_progress_limits") or d.get("进行中上限") or {}
    except (OSError, ValueError):
        return {}


OWNER_PS = r"""
$ours=@{}; $kids=@{}
$procs = Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, CommandLine
foreach ($p in $procs) { $k=[int]$p.ParentProcessId; if (-not $kids.ContainsKey($k)) { $kids[$k]=@() }; $kids[$k]+=[int]$p.ProcessId }
$st=[Collections.Stack]::new(); foreach ($p in $procs) { if ($p.CommandLine -match 'AGENTDIR') { $st.Push([int]$p.ProcessId) } }
while ($st.Count) { $i=$st.Pop(); if ($ours.ContainsKey($i)) { continue }; $ours[$i]=1; foreach ($c in $kids[$i]) { $st.Push($c) } }
$ours[$PID]=1
$c1=@{}; foreach ($g in Get-Process) { try { $c1[$g.Id]=$g.TotalProcessorTime.TotalSeconds } catch {} }
$t=[Diagnostics.Stopwatch]::StartNew(); Start-Sleep -Seconds 5; $el=$t.Elapsed.TotalSeconds
$own=0.0; $our=0.0
foreach ($g in Get-Process) { if (-not $c1.ContainsKey($g.Id)) { continue }; try { $d=$g.TotalProcessorTime.TotalSeconds-$c1[$g.Id] } catch { continue }; if ($d -le 0) { continue }; if ($ours.ContainsKey($g.Id)) { $our+=$d } else { $own+=$d } }
$gpu=0.0
foreach ($s in (Get-Counter '\GPU Engine(*)\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples) { if ($s.InstanceName -match 'pid_(\d+).*engtype_(3D|Compute)' -and -not $ours.ContainsKey([int]$Matches[1])) { $gpu+=$s.CookedValue } }
$n=[Environment]::ProcessorCount
$heavy=(Get-Process -Name HEAVY -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Name)
'{0:N1} {1:N1} {2:N1} {3}' -f (100*$own/($el*$n)), (100*$our/($el*$n)), [Math]::Min($gpu,100), $heavy
"""
OWNER_HEAVY = ["obs64", "Premiere", "AfterFX", "Resolve", "blender"]  # 重活进程名；游戏看 3D 显卡占用，不看常驻启动器


def owner_load():
    """HTCondor 的主人判断：看"不是我们任务"的负载。返回 {cpu: 他占全机 CPU %, ours: 我们占 %, gpu: 他占显卡 %, heavy: 重活进程名}；查不到 None。"""
    if not IS_WIN:
        return None
    names = ",".join(f"'{x}'" for x in CFG.get("owner_heavy_procs", OWNER_HEAVY))
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", OWNER_PS.replace("HEAVY", names).replace("AGENTDIR", re.escape(BASE.name))],
                             capture_output=True, text=True, timeout=90, encoding="utf-8", errors="replace").stdout.split()
        return {"cpu": float(out[0]), "ours": float(out[1]), "gpu": float(out[2]), "heavy": out[3] if len(out) > 3 else ""}
    except Exception:
        return None


def owner_heavy(o):
    """负责人自己在重度使用吗（门槛在配置 owner_policy 里，默认 他占 CPU ≥30% 或 显卡 ≥40% 或 开着剪辑、渲染这类重活）。"""
    if not o:
        return ""
    pol = CFG.get("owner_policy") or {}
    if o["heavy"]:
        return f"负责人开着 {o['heavy']}"
    if o["cpu"] >= pol.get("cpu_pct", 30):
        return f"负责人自己的程序占 CPU {o['cpu']:.0f}%"
    if o["gpu"] >= pol.get("gpu_pct", 40):
        return f"负责人自己的程序占显卡 {o['gpu']:.0f}%"
    return ""


def owner_active():
    """主人优先：放了 OWNER_BUSY 标记文件；或（配了 owner_policy 的机器）负责人自己的程序负载高；
    或（配了 yield_if_user_active_min 的机器）负责人最近动过键盘鼠标。这台就不派新活。"""
    if (BASE / OWNER_FLAG).exists():
        return f"负责人放了自用标记（{BASE / OWNER_FLAG}）"
    if CFG.get("owner_policy"):
        why = owner_heavy(snapshot("owner", owner_load))
        if why:
            return why
    mins = CFG.get("yield_if_user_active_min")
    if mins:
        idle = user_idle_min()
        if idle is not None and idle < mins:
            return f"负责人 {idle:.0f} 分钟前还在用"
    return ""


# 执行方里写了 Gemini 作为可选（如"Codex 或 Gemini（linux-a）"）的卡，Codex 没额度或本机没 Codex 时转给 Gemini
GEMINI_ALT = re.compile(r"(或|/|、|可转)\s*Gemini", re.I)
MUST_CODEX = re.compile(r"(必须|只能|仅限?|只用)\s*Codex", re.I)
WAIT_PRE = re.compile(r"后可领|后再领|之后再领|等.{0,20}(冻结|出表|验收|完成|齐)")
DOC_TASK = re.compile(r"查新|核对|核查|抽查|复核|写文档|文档|说明|综述|调研|文献|摘要|翻译|润色|整理|清单|写脚本")
RUNS = re.compile(r"跑|运行|训练|注入|实验|重算|出表|下载|部署|安装|续跑|搜索.*背景|ssh")


def doc_task(title):
    return bool(DOC_TASK.search(title) and not RUNS.search(title))


def claude_week_pct():
    """Claude 替补号（claude_config_dir）本周用了百分之几；每小时最多查一次，查不到返回 None。"""
    f = BASE / "claude_usage.json"
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - c.get("at", 0) < 900:  # 15 分钟查一次（5 小时窗口变得快）
            return c.get("pct")
    except (OSError, ValueError):
        pass
    env = os.environ.copy()
    if CFG.get("claude_config_dir"):
        env["CLAUDE_CONFIG_DIR"] = os.path.expanduser(CFG["claude_config_dir"])
    pct = sess = None
    try:
        out = subprocess.run([exe("claude"), "-p", "/usage"], capture_output=True, text=True, timeout=120, env=env).stdout
        m = re.search(r"Current week \(all models\):\s*(\d+)%", out)
        s5 = re.search(r"Current session:\s*(\d+)%", out)
        pct = int(m.group(1)) if m else None
        sess = int(s5.group(1)) if s5 else None
    except Exception:
        pass
    f.write_text(json.dumps({"at": time.time(), "pct": pct, "session": sess}), encoding="utf-8")
    return pct


def claude_session_pct():
    """替补号 5 小时窗口用了多少（claude_week_pct 顺带记的）。"""
    try:
        return json.loads((BASE / "claude_usage.json").read_text(encoding="utf-8")).get("session")
    except (OSError, ValueError):
        return None


def gemini_spare():
    """本机 Gemini（agy）还有没有额度：周和 5 小时都剩 ≥ gemini_floor_pct（默认 10%）才算有。查不到算有。半小时查一次。"""
    if "gemini" not in CFG["engines"]:
        return "本机没有 Gemini"
    f = BASE / "gemini_usage.json"
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        left = c.get("left") if time.time() - c.get("at", 0) < 1800 else None
    except (OSError, ValueError):
        c, left = {}, None
    if left is None:
        try:
            env = os.environ.copy()
            if CFG.get("proxy"):
                env["HTTPS_PROXY"] = env["https_proxy"] = CFG["proxy"]
            out = subprocess.run([exe("agy"), "usage"], capture_output=True, text=True, timeout=60, env=env).stdout
            vals = [int(x) for x in re.findall(r"Gemini Models\s+\S.*?Remaining\s+(\d+)%", out)]
            left = min(vals) if vals else -1
        except Exception:
            left = -1
        f.write_text(json.dumps({"at": time.time(), "left": left}), encoding="utf-8")
    floor = CFG.get("gemini_floor_pct", 10)
    if 0 <= left < floor:
        return f"Gemini 只剩 {left}%"
    return ""


def claude_spare():
    """Claude 替补号还能不能接执行卡：没到留底线才行。返回原因，能接返回空。"""
    if "claude" not in CFG["engines"]:
        return "本机没有 Claude"
    pct = claude_week_pct()
    floor = CFG.get("claude_floor_pct", 60)
    if pct is not None and pct >= floor:
        return f"Claude 替补号本周已用 {pct}%，到了留底线 {floor}%（留给其他后台任务）"
    s5 = claude_session_pct()
    if s5 is not None and s5 >= CFG.get("claude_session_floor_pct", 80):
        return f"Claude 替补号 5 小时窗口已用 {s5}%，快满了，先不派新卡"
    return ""


def table_data():
    """主控机的算力占用表（1 小时内的才算数）。主控机先读本机刚采的那份，再读仓库里推送的。"""
    for p in (BASE / "compute" / COMPUTE_TABLE.name, COMPUTE_TABLE):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if time.time() - data.get("at", 0) <= 3600:
            return data
    return {}


def table_machines():
    return table_data().get("machines") or {}


def idle_keys():
    """空转检查看到的「空着却有卡等」（那台上也没有这张卡的进程）：收集脚本确认满半小时的，加上已持续 proxy_wait_min 分钟（默认 10）的。"""
    d = table_data()
    keys = {i.get("key") for i in d.get("idle_check") or []}
    wait = CFG.get("proxy_wait_min", 10) * 60
    keys |= {k for k, t in (d.get("idle_pending") or {}).items() if time.time() - t >= wait}
    return keys


def target_stuck(st, ex, title=""):
    """那台机器接不了这张卡吗？返回原因，接得了返回空。"""
    if not st or "error" in st or st.get("paused") or st.get("owner_flag") or st.get("owner_heavy"):
        return ""
    engines = st.get("engines") or []
    if ("gemini" in engines and st.get("gemini_light_only") and "codex" not in engines
            and (GEMINI_ALT.search(ex) or pick_engine(ex) == "gemini") and gemini_tier(ex, title) != "light"):
        return "Gemini 只有 Hydrogen、这张要更强模型"
    engines = st.get("engines")
    no_codex = (engines is not None and "codex" not in engines) or bool(st.get("codex_quota_until"))
    if not no_codex:
        return ""
    if GEMINI_ALT.search(ex) and engines and "gemini" in engines:
        return ""
    return "Codex 没额度" if st.get("codex_quota_until") else "没有 Codex"


def local_codex_out():
    try:
        u = json.loads(QUOTA_FILE.read_text(encoding="utf-8")).get("until")
    except (OSError, ValueError):
        return False
    return bool(u and u > time.time())


def proxy_candidates(boards, taken):
    """主控机代领：写着别的机器、那台接不了的卡，等够时间后用本机引擎领，命令经 ssh 到那台跑。"""
    taken = set(taken) | running_ids()  # 本机已在跑的不再打"代领"日志
    tbl = table_machines()
    idles = idle_keys()
    out = []
    for prio, name, p in sorted(boards, key=lambda b: (b[0], b[1], str(b[2]))):
        root = REPOS / name
        rel = p.relative_to(root).as_posix()
        text = p.read_text(encoding="utf-8")
        n_wait, wip_cap = wip_block(text)
        if wip_cap > 0 and n_wait >= wip_cap:
            continue
        for row in board_rows(text):
            tid, ex, st = row.get("编号", ""), re.sub(r"[*`]", "", row.get("执行方", "")), row.get("状态", "")
            tid = re.sub(r"[*`]", "", tid).strip()
            if not tid or tid in taken or not st.startswith("待领取") or HOLD.search(st) or ONDEMAND.match(ex):
                continue
            target = next((m for m in CFG["proxy_for"] if m in ex), None)
            # 写「Gemini（某机）」而那台没登 Gemini 的卡，它自己不领，也进代领：本机 Gemini 经 ssh 去那台跑
            gem_card = bool(target) and pick_engine(ex) == "gemini" and "gemini" not in ((tbl.get(target) or {}).get("engines") or [])
            if not target or CFG["machine"] in ex or not (re.search(r"Codex", ex, re.I) or pick_engine(ex) is None or gem_card):
                continue
            if f"空闲待领|{target}|{tid}" not in idles:  # 只代领空转检查确认过的：那台空着、上面也没有这张卡的进程（防止和手起的续跑撞车）
                continue
            if MUST_CODEX.search(ex + st) or tid in CFG.get("exclude", []) or WAIT_PRE.search(st):
                continue  # 状态里写着「…后可领」这类前提的不代领（本机领活同样会被任务文件的前提挡下，代领就白跑一趟）
            why = target_stuck(tbl.get(target), ex, row.get("任务", "")) or ("没登 Gemini" if gem_card else "")
            if not why:
                continue
            doc = doc_task(row.get("任务", "")) and "gemini" in CFG["engines"]
            light = gemini_tier(ex, row.get("任务", "")) == "light"
            if CFG.get("proxy_doc_only") and not (doc and light):
                continue  # 只代领简单的文件活（本机 Gemini 号只有轻模型时用）
            ldm = CFG.get("light_doc_machine")  # 简单文件活先让这台的 Gemini 接，15 分钟没人接再代领
            m = tbl.get(ldm) or {}
            if (ldm and doc and light and CFG["machine"] != ldm and "gemini" in (m.get("engines") or []) and not m.get("gemini_low")
                    and not m.get("paused") and "error" not in m and not ondemand_waited(f"让{ldm}:{tid}", 15)):
                log(f"先不代领 {tid}：简单文件活，先让 {ldm} 的 Gemini 接，15 分钟没人接再领")
                continue
            gem = "gemini" in CFG["engines"] and CFG.get("gemini_run_commands") and not gemini_spare()
            # 代领换线顺序：本机 Codex → Gemini → Claude 替补号。代领的 Codex 要 ssh 到那台，沙箱里通常连不出去，
            # 所以代领时 Codex 不带沙箱跑（见 run_task）；不接受这一点就别配 proxy_for
            cx = "codex" in CFG["engines"] and not local_codex_out()
            spare = "" if (doc or gem or cx) else claude_spare()
            if spare:
                log(f"先不代领 {tid}：{target}{why}，{spare}")
                continue
            if not ondemand_waited(f"代领:{tid}", 0):
                log(f"先不代领 {tid}：{target}{why}，等够 {CFG.get('proxy_wait_min', 10)} 分钟再领")
                continue
            if cx:
                log(f"代领 {tid}：{target}{why}，本机 Codex 经 ssh {CFG['proxy_for'][target]} 去那台跑")
                out.append((name, rel, tid, f"codex@{target}"))
            elif doc:
                log(f"代领 {tid}：{target}{why}，不用跑命令，交本机 Gemini")
                out.append((name, rel, tid, "gemini"))
            elif gem:
                log(f"代领 {tid}：{target}{why}，本机 Gemini 经 ssh {CFG['proxy_for'][target]} 去那台跑")
                out.append((name, rel, tid, f"gemini@{target}"))
            else:
                log(f"代领 {tid}：{target}{why}，本机 Claude 替补号经 ssh {CFG['proxy_for'][target]} 去那台跑")
                out.append((name, rel, tid, f"claude@{target}"))
    return out


CLAUDE_TIER = [("haiku", re.compile(r"Haiku", re.I)), ("opus", re.compile(r"Opus", re.I)), ("sonnet", re.compile(r"Sonnet", re.I))]
MECHANICAL = re.compile(r"取数|下载|拷贝|搬运|核哈希|哈希|校验|格式|整理|排版|照卡跑|跑脚本|续跑|抽取|转换|汇总表")
JUDGE = re.compile(r"设计|裁定|判断|审稿|评审|选题|方案|论证|推导|写作|初稿|改写|诊断|核查结论")


CODEX_EFFORT_TAG = re.compile(r"(?:思考强度|effort)\s*[:：=]?\s*(low|medium|high|xhigh|max|低|中|高|最高)", re.I)


def codex_effort(ex, title):
    """Codex 思考强度按难度定：卡上写了"思考强度 X"用卡上的；
    否则 要判断的（JUDGE）max，机械活 low，查新核对写文档 medium，其余（跑实验、写代码）high。"""
    m = CODEX_EFFORT_TAG.search(ex + " " + title)
    if m:
        v = m.group(1).lower()
        return {"低": "low", "中": "medium", "高": "high", "最高": "max"}.get(v, v)
    if JUDGE.search(title):
        return "max"
    if MECHANICAL.search(title):
        return "low"
    if doc_task(title):
        return "medium"
    return "high"


def claude_model(ex, title):
    """返回 (模型, 思考强度)。卡上写了用卡上的，没写按任务名猜。"""
    for m, pat in CLAUDE_TIER:
        if pat.search(ex):
            break
    else:
        m = "opus" if JUDGE.search(title) else "haiku" if MECHANICAL.search(title) else "sonnet"
    return m, {"haiku": "low", "sonnet": "medium", "opus": "high"}[m]


def candidates(codex_out=False):
    out = []
    _SNAP.clear()
    ONDEMAND_NEED.clear()
    used = used_caps() if CFG.get("caps") else {}
    taken_ondemand = False
    limits = line_limits()
    prio_waiting = False  # 优先板的卡因本机资源不够没领上时，本轮不让别的线的卡占本机资源
    boards = []
    for name in CFG["scan_repos"]:
        root = REPOS / name
        for p in root.rglob("*任务板*.md"):
            if ".git" not in p.parts:
                boards.append((priority(name, p.relative_to(root).as_posix()), name, p))
    for prio, name, p in sorted(boards, key=lambda b: (b[0], b[1], str(b[2]))):
        root = REPOS / name
        rel = p.relative_to(root).as_posix()
        text = p.read_text(encoding="utf-8")
        n_wait, wip_cap = wip_block(text)
        over = wip_cap > 0 and n_wait >= wip_cap
        cap_run = limits.get(f"{name}/{rel}")
        n_run = sum(1 for r in board_rows(text) if r.get("状态", "").startswith("进行中")) if cap_run else 0
        for row in board_rows(text):
            tid, ex, st = row.get("编号", ""), row.get("执行方", ""), row.get("状态", "")
            tid = re.sub(r"[*`]", "", tid).strip()
            ondemand = bool(ONDEMAND.match(re.sub(r"[*`]", "", ex)))
            if not tid or not st.startswith("待领取") or (CFG["machine"] not in ex and not ondemand):
                continue
            if over and not SPRINT.search(st + ex):
                log(f"先不领 {tid}：{rel} 待验收 {n_wait} 张，到了上限 {wip_cap}，先等验收")
                continue
            if cap_run and n_run >= cap_run:
                log(f"先不领 {tid}：{name}/{rel} 这条线进行中 {n_run} 张，到了上限 {cap_run}（{LIMITS_FILE}）")
                continue
            if ondemand:
                caps = CFG.get("caps")
                if not caps:
                    continue  # 本机没声明"我有什么"，不领按需卡
                need = parse_need(ex)
                if need["gpu_mem_gb"] and not caps.get("gpu_mem_gb"):
                    log(f"跳过 {tid}：这张要显卡，本机没声明显卡")
                    continue
                short = caps_ok(need, caps)
                if short:
                    log(f"跳过 {tid}：本机不够（{'、'.join(short)}）")
                    continue
                pb = pool_block(need)
                if pb:
                    log(f"先不领按需卡 {tid}：{pb}")
                    continue
                left = {k: caps.get(k, 0) - used.get(k, 0) for k in ("cpu", "mem_gb", "gpu_mem_gb")}
                short = caps_ok(need, dict(caps, **left))
                if short:
                    log(f"先不领按需卡 {tid}：扣掉在跑的按需卡后不够（{'、'.join(short)}）")
                    continue
            if HOLD.search(st):  # 只认明确的"先别领"写法；括号里别的说明（如"不用等"）不参与判断
                continue
            if CFG.get("only") is not None and tid not in CFG["only"]:
                continue
            if tid in CFG.get("exclude", []):
                continue
            eng = pick_engine(ex)
            if eng == "codex" and "gemini" in CFG["engines"] and doc_task(row.get("任务", "")) and not MUST_CODEX.search(ex + st):
                log(f"{tid}：不用跑命令的活，默认交 Gemini")
                eng = "gemini"
            if eng == "codex" and (codex_out or "codex" not in CFG["engines"]):
                why = "Codex 额度用完" if codex_out else "本机 Codex 暂停"
                if MUST_CODEX.search(ex + st):
                    log(f"先不领 {tid}：{why}，卡上写了必须 Codex，排队等额度")
                    continue
                if GEMINI_ALT.search(ex) and "gemini" in CFG["engines"]:
                    log(f"{tid}：{why}，执行方允许 Gemini，改交 Gemini")
                    eng = "gemini"
                elif "claude" in CFG["engines"] and not claude_spare():
                    log(f"{tid}：{why}，改交本机 Claude 替补号")
                    eng = "claude"
                elif "claude" in CFG["engines"]:
                    log(f"先不领 {tid}：{why}，{claude_spare()}，排队等额度")
                    continue
                else:
                    log(f"先不领 {tid}：{why}，本机没有别的引擎能接（只能跑文件的 Gemini 不接只写 Codex 的卡），等主控机代领或等额度")
                    continue
            if eng not in CFG["engines"]:
                log(f"跳过 {tid}：执行方要 {eng}，本机没有")
                continue
            if eng == "gemini" and CFG.get("gemini_light_only") and gemini_tier(ex, row.get("任务", "")) != "light":
                log(f"先不领 {tid}：本机 Gemini 号只有 Hydrogen，这张要更强的模型，留给主控机代领")
                continue
            dtext, dneed = declared_need(root, p, row)
            if dneed and not ondemand:  # 写死机器的卡也按声明看实时余量（k8s 的 requests）
                local = any(dneed[k] for k in ("cpu", "mem_gb", "gpu_mem_gb"))
                why = pool_block(dneed) or (machine_busy(dneed) if local else "")
                if not why and local and prio_waiting and prio > 0:
                    why = "优先板有卡在等本机资源，先让给它"
                if why:
                    log(f"先不领 {tid}：声明「{dtext}」，{why}")
                    if prio == 0 and local:
                        prio_waiting = True
                    continue
            if dneed and ondemand:
                need = {k: max(need[k], dneed[k]) for k in need}
            if ondemand:
                if taken_ondemand:
                    log(f"先不领按需卡 {tid}：每轮最多领一张，下一轮再看")
                    continue
                busy = machine_busy(need)
                if busy:
                    log(f"先不领按需卡 {tid}：{busy}")
                    continue
                if not ondemand_waited(tid):
                    continue
                taken_ondemand = True
                ONDEMAND_NEED[tid] = need
            out.append((name, rel, tid, eng))
    if CFG.get("proxy_for"):
        out += proxy_candidates(boards, {c[2] for c in out})
    seen, dup = set(), set()
    for c in out:
        (dup if c[2] in seen else seen).add(c[2])
    for tid in sorted(dup):
        log(f"跳过 {tid}：几块任务板上都有这个编号，分不清领哪个")
    return [c for c in out if c[2] not in dup]


# ---------- 轮询 ----------
def sync_repos():
    REPOS.mkdir(parents=True, exist_ok=True)
    for name in CFG["scan_repos"]:
        d = REPOS / name
        if not (d / ".git").exists():
            rc, _, err = git_retry(["clone", "-q", repo_url(name), str(d)], before_retry=lambda: shutil.rmtree(d, ignore_errors=True))
            if rc != 0:
                shutil.rmtree(d, ignore_errors=True)
                raise RuntimeError(f"克隆 {name} 失败，放弃本轮：{err.strip()[:300]}")
        git(d, "fetch", "-q", "origin")
        git(d, "reset", "-q", "--hard", "origin/HEAD")


def running_ids():
    RUNNING.mkdir(parents=True, exist_ok=True)
    ids = set()
    for f in RUNNING.glob("*.pid"):
        pid, birth, _ = read_pidfile(f)
        if alive(pid, birth):
            ids.add(f.stem)
        else:
            f.unlink(missing_ok=True)
            (RUNNING / f"{f.stem}.need.json").unlink(missing_ok=True)
            (RUNNING / f"{f.stem}.job.json").unlink(missing_ok=True)
    return ids


TASKDIR = re.compile(r".+-\d{8}-\d{6}$")  # 任务进程自己建的工作目录：<编号>-YYYYmmdd-HHMMSS


def recently_touched(d, cutoff):
    """目录树里有任何文件或子目录在 cutoff 之后改过就算还在用（脱离会话的长 PE 只写深层文件，顶层时间不变）。"""
    for root, dirs, files in os.walk(d):
        for name in files + dirs:
            try:
                if os.lstat(os.path.join(root, name)).st_mtime >= cutoff:
                    return True
            except OSError:
                pass
    return False


def cleanup_work(days=3):
    # 只清任务进程自己建的目录，且整棵树 days 天没有任何改动才删（只看顶层时间会误删还在跑的长作业和手放的文件）。
    if not WORK.exists():
        return
    cutoff = time.time() - days * 86400
    for d in WORK.iterdir():
        if d.is_dir() and not d.is_symlink() and TASKDIR.match(d.name) and d.stat().st_mtime < cutoff \
                and not recently_touched(d, cutoff):
            shutil.rmtree(d, ignore_errors=True)


def poll(dry=False):
    if not dry:
        write_status()
    if (BASE / "PAUSE").exists():
        log("有 PAUSE 文件，不领")
        return 0
    if IS_WIN:  # Windows 外壳 poll.ps1 已持锁（poll.lock 文件）
        return poll_once(dry)
    lock = BASE / "poll.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        try:
            if alive(int((lock / "pid").read_text())):
                log("上一轮轮询还在跑，跳过")
                return 0
        except (OSError, ValueError):
            pass
        shutil.rmtree(lock, ignore_errors=True)
        lock.mkdir()
    (lock / "pid").write_text(str(os.getpid()))
    try:
        return poll_once(dry)
    finally:
        shutil.rmtree(lock, ignore_errors=True)


def poll_once(dry=False):
    try:
        sync_repos()
        codex_out = bool(CFG.get("quota_report") and not dry and quota_poll())
        busy = running_ids()
        owner = owner_active()
        if owner:
            log(f"主人优先：{owner}，本轮不领（在跑 {len(busy)} 个照常跑）")
            return 0
        todo = [c for c in candidates(codex_out) if c[2] not in busy]
        free = CFG["max_parallel"] - len(busy)
        if not todo:
            log(f"没有本机能领的任务（在跑 {len(busy)} 个）")
            return 0
        log(f"能领：{', '.join(c[2] for c in todo)}；在跑 {len(busy)} 个，空位 {max(free, 0)}")
        if dry:
            return 0
        for repo, board, tid, eng in todo[:max(free, 0)]:
            logf = LOGDIR / f"{tid}-{now():%Y%m%d-%H%M%S}.log"
            with open(logf, "ab") as fo:
                p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--run", repo, board, tid, eng],
                                     stdout=fo, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env=os.environ.copy(), **detach_kw())
            b = proc_birth(p.pid)
            b = b if b and b > 0 else None
            (RUNNING / f"{tid}.pid").write_text(f"{p.pid} {eng} {logf}" + (f" birth={b}" if b else ""), encoding="utf-8")
            (RUNNING / f"{tid}.job.json").write_text(json.dumps({"repo": repo, "board": board, "eng": eng},
                                                                ensure_ascii=False), encoding="utf-8")
            if tid in ONDEMAND_NEED:
                (RUNNING / f"{tid}.need.json").write_text(json.dumps(ONDEMAND_NEED[tid]), encoding="utf-8")
            log(f"起进程 {tid}（{eng}，pid {p.pid}），日志 {logf}")
        cleanup_work()
        return 0
    except Exception as e:
        log(f"轮询出错：{e}")
        return 1


# ---------- 单个任务 ----------
STOP_RULES = """什么时候才停下写"卡住"：任务文件写的前提没满足；要负责人本人做的事（扫码、登录、输密码、五类红线：重大财务、证券交易、不可逆删除、正式对外提交或发信、扩大权限）；要改实质性选择（数据范围、方法、指标、阈值、验收标准）；工程问题试过几条路都不行。其余实现细节按任务文件和领域惯例自己定，交付时写清楚供复核。"""


def ondemand_note(repo, board, tid):
    """按需卡：告诉执行方这张可以领，领时把执行方那格改成落在哪台。"""
    try:
        text = (REPOS / repo / board).read_text(encoding="utf-8")
        row = next(r for r in board_rows(text) if re.sub(r"[*`]", "", r.get("编号", "")).strip() == tid)
    except (OSError, StopIteration):
        return ""
    ex = re.sub(r"[*`]", "", row.get("执行方", ""))
    if not ONDEMAND.match(ex):
        return ""
    return (f"这张卡的执行方写的是「{ex}」（按需卡，不写死机器），本机的资源领活脚本已经比对过，你可以领；"
            f"领取时把执行方那格改成「{ex}→{CFG['machine']}」，其余照规矩。")


def proxy_note(target, tid, engine="Claude", for_gemini=False):
    if not target:
        return ""
    host = CFG["proxy_for"][target]
    extra = (CFG.get("proxy_notes") or {}).get(target, "")  # 那台机器的特别说明（系统、Python 路径、作业提交方式）
    me = CFG["machine"]
    tail = "" if for_gemini else f"领取时执行者写「{engine}（{me} 代{target}）」。git 提交、推送在本机的克隆里做。"
    return (f"\n代领说明：这张卡写的是{target}，那台接不了，由 {me} 上的你代领代跑。要在{target}上执行的命令一律经 "
            f"`ssh {host} '<命令>'` 去那台跑（数据、环境都在那台，不要搬回本机）；长作业用 nohup 或 setsid 在那台后台起，"
            f"工作目录名和作业名带上卡号 {tid}，日志写在那台。{extra}{tail}\n")


def clones_text(wd):
    return "、".join(f"{wd}/{n}" for n in WORK_REPOS)


def preamble():
    return CFG.get("prompt_preamble", "先读 {context} 仓库的 README.md，按其中的规矩开工。").format(context=CONTEXT)


def prompt_for(repo, board, tid, eng, wd, target=None, model=None):
    who = f"Claude Code（{model}）" if eng == "claude" and model else "Claude Code" if eng == "claude" else "Codex"
    return f"""你是{CFG['machine']}上的 {who}，无人值守运行，没有人可以回答问题。{proxy_note(target, tid, engine=who)}

{preamble()}领取并完成 {repo}/{board} 里的 {tid}，按该任务板的执行规矩来；{ondemand_note(repo, board, tid)}领取时推送被拒、发现已被别人领走就停下；做不下去就按规矩写卡住并停下。只做 {tid} 这一个任务。

{STOP_RULES}

长任务每做完一步（一段计算跑完、一张表出来）就把执行记录追加一行并提交推送一次，不要攒到最后；中途被额度或超时打断时，下一个接手的人能从记录接着做。

运行环境：仓库的新克隆在 {clones_text(wd)}（用它们改、提交、推送；推送前先 git pull --rebase）。连 GitHub 的网络时断时续，git 拉取或推送报 TLS 握手失败、超时之类的网络错误时，隔半分钟重试，至少试 5 次再算做不下去。工作目录就是 {wd}。
{CFG.get("prompt_extra", "")}"""


QUOTA_RE = re.compile(r"usage limit|rate limit|quota|exceeded your|insufficient_quota|429", re.I)


def release(tid):
    (RUNNING / f"{tid}.pid").unlink(missing_ok=True)
    (RUNNING / f"{tid}.need.json").unlink(missing_ok=True)
    (RUNNING / f"{tid}.job.json").unlink(missing_ok=True)
    (RUNNING / f"{tid}.hb").unlink(missing_ok=True)


def contain_self():
    """Windows：把本任务进程放进作业对象，本进程一退出（含被结束），codex 等子孙一并结束。"""
    if not IS_WIN:
        return
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.CreateJobObjectW.restype = wintypes.HANDLE

        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                        ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class Ext(ctypes.Structure):
            _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("mem", ctypes.c_size_t * 4)]
        h = k.CreateJobObjectW(None, None)
        lim = Ext()
        lim.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(h, 9, ctypes.byref(lim), ctypes.sizeof(lim))
        keep = CFG.get("reserve_cores")
        if keep and (os.cpu_count() or 0) > keep:  # 给负责人留几个核：本任务整棵进程树的 CPU 硬上限（作业对象 CPU 限速）
            class Rate(ctypes.Structure):
                _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]
            r = Rate(0x1 | 0x4, int(10000 * (os.cpu_count() - keep) / os.cpu_count()))  # ENABLE | HARD_CAP
            k.SetInformationJobObject(h, 15, ctypes.byref(r), ctypes.sizeof(r))
        k.AssignProcessToJobObject(h, wintypes.HANDLE(-1))  # 句柄不关，进程结束时系统关
    except Exception as e:
        print(f"作业对象没建成（不影响跑任务）：{e}", flush=True)


def clone_task_repo(name, dest):
    ref = ["--reference-if-able", str(REPOS / name), "--dissociate"] if CFG.get("clone_reference") else []
    rc, out, err = git_retry(["clone", "-q", *ref, repo_url(name), str(dest)],
                             before_retry=lambda: shutil.rmtree(dest, ignore_errors=True))
    if rc == 0 and CFG.get("git_author"):
        a = CFG["git_author"]
        run_git(["-C", str(dest), "config", "user.name", a["name"]])
        run_git(["-C", str(dest), "config", "user.email", a["email"]])
    return rc, out, err


HB_EVERY = 120


def start_heartbeat(tid, wd):
    """心跳：执行期间每 2 分钟写 running/<编号>.hb：时间、进程号、最近输出时间。
    算力表和「查实况」按它判断这张卡是不是真在跑；进程没了心跳就停，10 分钟没心跳租约退回。"""
    import threading
    hb = RUNNING / f"{tid}.hb"
    def beat():
        while True:
            try:
                logp = Path((RUNNING / f"{tid}.pid").read_text(encoding="utf-8").split()[2])
            except (OSError, IndexError):
                logp = None
            outs = [f for f in wd.glob("*.log")] + ([logp] if logp else [])
            last = max((f.stat().st_mtime for f in outs if f.exists()), default=None)
            try:
                hb.write_text(json.dumps({"at": time.time(), "pid": os.getpid(), "out": last, "wd": str(wd)}), encoding="utf-8")
            except OSError:
                pass
            time.sleep(HB_EVERY)
    threading.Thread(target=beat, daemon=True).start()


def read_hb(tid):
    try:
        return json.loads((RUNNING / f"{tid}.hb").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_task(repo, board, tid, eng):
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass
    contain_self()
    wd = WORK / f"{tid}-{now():%Y%m%d-%H%M%S}"
    wd.mkdir(parents=True)
    start_heartbeat(tid, wd)
    for name in WORK_REPOS:
        rc, _, err = clone_task_repo(name, wd / name)
        if rc != 0:
            msg = f"克隆 {name} 失败，放弃本轮，释放任务位（下一轮重新领）：{err.strip()[:300]}"
            print(f"===== {now():%F %T} {tid} {msg}", flush=True)
            log(f"{tid} {msg}")
            shutil.rmtree(wd, ignore_errors=True)
            release(tid)
            return 1
    if eng.startswith("gemini"):
        rc = run_gemini(repo, board, tid, wd, eng.split("@", 1)[1] if "@" in eng else None)
        print(f"===== {now():%F %T} 结束 {tid}，退出码 {rc}", flush=True)
        release(tid)
        return 0
    target = None
    if eng.startswith(("claude@", "codex@")):
        eng, target = eng.split("@", 1)
    model = effort = None
    if eng == "claude":
        row = row_of(REPOS / repo / board, tid) or {}
        model, effort = claude_model(re.sub(r"[*`]", "", row.get("执行方", "")), row.get("任务", ""))
    prompt = prompt_for(repo, board, tid, eng, wd, target, model)
    print(f"===== {now():%F %T} 开始 {tid}（{eng}{' ' + model if model else ''}{' 代' + target if target else ''}）工作目录 {wd}\n{prompt}", flush=True)
    limit = int(CFG.get("timeout_hours", 3) * 3600)
    rc = None
    if eng == "claude":
        d = f"/{wd}/**"
        allowed = ["Read", "Glob", "Grep", f"Edit({d})",  # Edit 规则覆盖 Write
                   "Bash(git *)", "Bash(gh *)", "Bash(cd *)", "Bash(mkdir *)",
                   "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(tail *)", "Bash(wc *)", "Bash(grep *)",
                   "Bash(sed -n *)", "Bash(date *)", "Bash(date)", "Bash(diff *)", "Bash(sort *)", "Bash(uniq *)",
                   "Bash(find *)", "Bash(sha256sum *)", "Bash(shasum *)", *CFG.get("claude_extra_allowed_tools", [])]
        if target:
            host = CFG["proxy_for"][target]
            allowed += [f"Bash(ssh {host} *)", f"Bash(ssh {host})", f"Bash(scp * {host}:*)", f"Bash(scp {host}:* *)"]
            allowed += (CFG.get("proxy_extra_tools") or {}).get(target, [])
        cmd = [exe("claude"), "-p", prompt, "--add-dir", str(wd), "--allowedTools", *allowed, "--output-format", "text",
               "--model", model, "--effort", effort]
        tiers = [os.path.expanduser(CFG["claude_config_dir"])] if CFG.get("claude_config_dir") else [os.environ.get("CLAUDE_CONFIG_DIR")]
        if CFG.get("claude_fallback_main") and tiers[0]:
            tiers.append(None)  # 本机默认登录的主号
        for cdir in tiers:
            env = os.environ.copy()
            env.pop("CLAUDE_CONFIG_DIR", None)
            if cdir:
                env["CLAUDE_CONFIG_DIR"] = cdir
            out = wd / f"claude_{Path(cdir).name if cdir else 'main'}.log"
            rc = run_with_timeout(cmd, wd, limit, env, tee=out)
            text = out.read_text(encoding="utf-8", errors="ignore")[-4000:] if out.exists() else ""
            if rc != 0 and re.search(r"usage limit|rate limit|limit reached|hit your limit|429", text, re.I):
                print(f"Claude 号 {cdir or '主号'} 额度用完（rc={rc}），换下一个", flush=True)
                continue
            break
    else:
        accounts = CFG.get("codex_accounts") or [None]
        t0, tokens, exhausted, text = time.time(), None, False, ""
        for i, acct in enumerate(accounts):
            if acct and locked_by_other(acct):
                print(f"账号 {acct} 正被另一体系使用，换下一个", flush=True)
                continue
            env = os.environ.copy()
            if acct:
                env["CODEX_HOME"] = os.path.expanduser(acct)
            if CFG.get("proxy"):
                env["HTTPS_PROXY"] = env["https_proxy"] = CFG["proxy"]
                env["HTTP_PROXY"] = env["http_proxy"] = CFG["proxy"]
            last = wd / "codex_last.md"
            extra = []
            if CFG.get("codex_safe_dirs"):  # Windows 沙箱是另一个用户，只信任本轮两个克隆，不改全局 git 配置
                dirs = [str(wd / n).replace("\\", "/") for n in WORK_REPOS]
                kv = {"GIT_CONFIG_COUNT": str(len(dirs))}
                for j, d in enumerate(dirs):
                    kv[f"GIT_CONFIG_KEY_{j}"], kv[f"GIT_CONFIG_VALUE_{j}"] = "safe.directory", d
                for k, v in kv.items():
                    extra += ["-c", f"shell_environment_policy.set.{k}={json.dumps(v)}"]
            sandbox = ["-c", "sandbox_workspace_write.network_access=true", "--approve-for-me"]
            if target:  # 代领要 ssh 到那台，沙箱里连不出去，不带沙箱跑
                sandbox = ["--dangerously-bypass-approvals-and-sandbox"]
            cx_row = row_of(REPOS / repo / board, tid) or {}
            cx_eff = codex_effort(re.sub(r"[*`]", "", cx_row.get("执行方", "")), cx_row.get("任务", ""))
            cx_model = ["-m", CFG["codex_model"]] if CFG.get("codex_model") else []  # 不写用 CLI 默认模型
            print(f"Codex 模型 {CFG.get('codex_model') or '默认'}，思考强度 {cx_eff}", flush=True)
            cmd = [exe("codex"), "exec", "-C", str(wd), "--skip-git-repo-check", *sandbox, *extra, *cx_model,
                   "-c", f"model_reasoning_effort={cx_eff}",
                   *CFG.get("codex_extra_args", []), "-o", str(last), "-"]
            out = wd / f"codex_{Path(acct).name if acct else 'default'}.log"
            rc = run_with_timeout(cmd, wd, limit, env, stdin_text=prompt, tee=out)
            text = out.read_text(encoding="utf-8", errors="ignore")[-4000:] if out.exists() else ""
            m = re.search(r"tokens used\s*:?\s*([\d,]+)", text, re.I)
            if m:
                tokens = (tokens or 0) + int(m.group(1).replace(",", ""))
            if rc != 0 and QUOTA_RE.search(text):
                print(f"账号 {acct} 额度用完（rc={rc}），换下一个", flush=True)
                exhausted = i == len(accounts) - 1
                continue
            break
        if CFG.get("quota_report"):
            try:
                quota_after_run(repo, board, tid, wd, time.time() - t0, tokens, exhausted, text)
            except Exception as e:
                print(f"额度记账出错（不影响任务）：{e}", flush=True)
    print(f"===== {now():%F %T} 结束 {tid}，退出码 {rc}", flush=True)
    release(tid)
    return 0


# ---------- Gemini（agy）：领取、提交、推送由脚本代做 ----------
def set_row(path, tid, **cells):
    """改任务板里编号为 tid 那一行的几格。找到返回 True。"""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    hdr = None
    for i, line in enumerate(lines):
        st = line.strip()
        if not st.startswith("|"):
            hdr = None
            continue
        cs = split_cells(st)
        if hdr is None:
            if "编号" in cs and "状态" in cs:
                hdr = cs
            continue
        if len(cs) >= len(hdr) and re.sub(r"[*`]", "", cs[hdr.index("编号")]).strip() == tid:  # 行比表头多格时也能改
            for k, v in cells.items():
                if k in hdr:
                    cs[hdr.index(k)] = v
            lines[i] = "| " + " | ".join(cs) + " |\n"
            path.write_text("".join(lines), encoding="utf-8")
            return True
    return False


def row_of(path, tid):
    return next((r for r in board_rows(path.read_text(encoding="utf-8"))
                 if re.sub(r"[*`]", "", r.get("编号", "")).strip() == tid), None)


def push(repo_dir, msg):
    """提交全部改动并推送；推送被拒先 rebase 再推。返回 (是否推上去, 说明)。"""
    git(repo_dir, "add", "-A")
    if not git(repo_dir, "status", "--porcelain").strip():
        return True, "没有改动"
    git(repo_dir, "-c", "user.name=" + CFG["machine"] + " 领活脚本", "-c", "user.email=agent@localhost",
        "commit", "-q", "-m", msg)
    err = ""
    for _ in range(4):
        rc, _, err = git_retry(["-C", str(repo_dir), "push", "-q", "origin", "HEAD"])
        if rc == 0:
            return True, "已推送"
        rc2, _, err2 = git_retry(["-C", str(repo_dir), "pull", "-q", "--rebase"])
        if rc2 != 0:
            git(repo_dir, "rebase", "--abort", check=False)
            ok, why = replay_on_remote(repo_dir, msg)  # 变基冲突：以远端为底重放，不让交付留在本地
            if not ok:
                return False, (why or err2.strip())[:300]
    return False, err.strip()[:300]


def merge_rows(base, ours, theirs):
    """任务板：以远端为底，把本次改过的行（按编号）换成自己的版本。"""
    def rows(t):
        out = {}
        for line in t.splitlines():
            if line.lstrip().startswith("|"):
                cs = split_cells(line.strip())
                if cs and cs[0] and not set(cs[0]) <= set("-: "):
                    out.setdefault(re.sub(r"[*`]", "", cs[0]).strip(), line)
        return out
    b, o = rows(base), rows(ours)
    mine = {k: v for k, v in o.items() if b.get(k) != v}
    lines = theirs.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.lstrip().startswith("|"):
            cs = split_cells(line.strip())
            k = re.sub(r"[*`]", "", cs[0]).strip() if cs else ""
            if k in mine:
                lines[i] = mine.pop(k).rstrip("\n") + "\n"
    return "".join(lines)


def replay_on_remote(repo_dir, msg):
    """变基冲突时：以远端最新为底重放本次所有提交。任务板行以自己为准，其余文本文件两边都留（git merge-file --union），二进制以自己为准。"""
    def show(rev, path):
        r = subprocess.run([exe("git"), "-C", str(repo_dir), "show", f"{rev}:{path}"], capture_output=True, timeout=GIT_TIMEOUT)
        return r.stdout if r.returncode == 0 else None
    try:
        git(repo_dir, "fetch", "-q", "origin")
        fork = git(repo_dir, "merge-base", "HEAD", "origin/HEAD").strip()
        files = [x for x in git(repo_dir, "-c", "core.quotepath=off", "diff", "--name-only", fork, "HEAD").splitlines() if x]
        saved = {f: (show(fork, f), show("HEAD", f)) for f in files}
        git(repo_dir, "reset", "-q", "--hard", "origin/HEAD")
        d = Path(repo_dir) / ".git" / "replay"
        d.mkdir(exist_ok=True)
        for f, (base, ours) in saved.items():
            fp = Path(repo_dir) / f
            theirs = fp.read_bytes() if fp.exists() else None
            if ours is None:
                if theirs is not None and theirs == base:
                    fp.unlink()
                continue
            if theirs is None or theirs == base or theirs == ours:
                new = ours
            else:
                try:
                    b, o, t = ((x or b"").decode("utf-8") for x in (base, ours, theirs))
                except UnicodeDecodeError:
                    new = ours
                else:
                    if "任务板" in f:
                        new = merge_rows(b, o, t).encode("utf-8")
                    else:
                        (d / "o").write_text(o, encoding="utf-8"); (d / "b").write_text(b, encoding="utf-8"); (d / "t").write_text(t, encoding="utf-8")
                        run_git(["merge-file", "--union", str(d / "t"), str(d / "b"), str(d / "o")])
                        new = (d / "t").read_bytes()
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(new)
        git(repo_dir, "add", "-A")
        git(repo_dir, "-c", "user.name=" + CFG["machine"] + " 领活脚本", "-c", "user.email=agent@localhost",
            "commit", "-q", "--allow-empty", "-m", msg + "（推送冲突后按远端重放）")
        return True, ""
    except Exception as e:
        return False, f"重放失败：{e}"


def alarm(title, body):
    """推送失败、登录失效这类不能静默的事：总记日志；配了通知命令（环境变量 HARNESS_NOTIFY_CMD 或配置 notify_cmd）
    就再调用它，参数是 标题 正文（命令自己从环境变量或钥匙箱取 webhook 等凭据）。"""
    log(f"报警：{title}：{body}")
    cmd = os.environ.get("HARNESS_NOTIFY_CMD") or CFG.get("notify_cmd")
    if cmd:
        try:
            subprocess.run([os.path.expanduser(cmd), title, body], timeout=120, capture_output=True)
        except Exception:
            pass


AGY_QUOTA = BASE / "agy_quota.json"


def agy_exhausted(acct, mdl):
    try:
        until = json.loads(AGY_QUOTA.read_text(encoding="utf-8")).get(f"{acct or 'default'}|{mdl}", 0)
    except (OSError, ValueError):
        return False
    return until > time.time()


def agy_mark_exhausted(acct, mdl, until):
    try:
        d = json.loads(AGY_QUOTA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = {k: v for k, v in d.items() if v > time.time()}
    d[f"{acct or 'default'}|{mdl}"] = until
    AGY_QUOTA.write_text(json.dumps(d), encoding="utf-8")


def run_gemini(repo, board, tid, wd, target=None):
    rdir = wd / repo
    bpath = rdir / board
    row = row_of(bpath, tid)
    if not row or not row.get("状态", "").startswith("待领取"):
        print(f"{tid} 已不是待领取，不领", flush=True)
        return 0
    ex = re.sub(r"[*`]", "", row.get("执行方", ""))
    model = gemini_model(ex, row.get("任务", ""))
    mname = ("Claude " + model.split("-")[1].capitalize() + " 5.5（agy）") if model.startswith("claude") else "Gemini 4 " + model.split("-")[2].capitalize()
    who = f"{mname}（{CFG['machine']} 代{target}，脚本代领）" if target else f"{mname}（{CFG['machine']}，脚本代领）"
    ac = CFG.get("agy_claude_models") or {}
    extra = [x for x in ([ac.get("judge" if JUDGE.search(row.get("任务", "")) else "default")] if ac else []) if x and x != model]
    gm = dict(GEMINI_MODELS, **(CFG.get("gemini_models") or {}))
    if model.startswith("claude") and gm["default"] not in extra:
        extra.append(gm["default"])  # agy 里的 Claude 额度用完会秒退，备一档 Gemini 接着跑
    tries = [(a, m) for a in (CFG.get("gemini_accounts") or [None]) for m in [model, *[x for x in extra if x]]
             if not agy_exhausted(a, m)]
    quota_hit = bool(tries) is False
    out = None
    if not tries:
        print(f"{tid}：本机 Gemini 各档额度都用完，先不领", flush=True)
        return 0
    model = tries[0][1]  # 首选那档额度用完时直接用下一档，执行者照实写
    mname = ("Claude " + model.split("-")[1].capitalize() + " 5.5（agy）") if model.startswith("claude") else "Gemini 4 " + model.split("-")[2].capitalize()
    who = f"{mname}（{CFG['machine']} 代{target}，脚本代领）" if target else f"{mname}（{CFG['machine']}，脚本代领）"
    cells = {"状态": "进行中", "执行者": who, "开始": f"{board_now():%Y-%m-%d %H:%M}"}
    if ONDEMAND.match(ex):
        cells["执行方"] = f"{ex}→{CFG['machine']}"
    if not set_row(bpath, tid, **cells):
        print(f"{tid} 任务板那一行改不上（格式不对？），不领", flush=True)
        log(f"{tid} 代领失败：任务板那一行改不上，没开跑，请看行格式")
        return 0
    ok, why = push(rdir, f"{tid} 领取：{CFG['machine']}（Gemini，脚本代领）[{mname}]")
    if not ok:
        print(f"{tid} 领取推送失败，算别人领走了：{why}", flush=True)
        return 0
    prompt = f"""你是{CFG['machine']}上的 {mname}，无人值守运行，没有人可以回答问题。{GEMINI_CMD_NOTE if CFG.get("gemini_run_commands") else "你不能运行终端命令，只能读写文件。"}{proxy_note(target, tid, for_gemini=True)}{LONG_JOB_NOTE if CFG.get("gemini_run_commands") else ""}

{tid} 已由领活脚本替你领取并推送（任务板那一行已是"进行中"）。请：
1. {preamble()}读 {repo}/{board} 的执行规矩，再读 {tid} 的任务文件，按它做，产出写进文件。
2. 做完在任务文件末尾"执行记录"写清做了什么、产出在哪、怎么撤销，标注 [{mname} 实测]；把任务板 {tid} 那一行状态改成"待验收"、填完成时间（{TZNAME}）。
3. 做不下去：执行记录写清卡在哪、需要谁做什么，状态改"卡住"。
4. 不要提交、推送，脚本会替你做。只做 {tid} 这一个任务，只改它要求改的文件。

{STOP_RULES}

仓库的新克隆在 {clones_text(wd)}，README 等相对路径都相对这些克隆。
"""
    print(f"===== {now():%F %T} 开始 {tid}（gemini {model}）工作目录 {wd}\n{prompt}", flush=True)
    limit = int(CFG.get("timeout_hours", 3) * 3600)
    rc = None
    # agy_claude_models：Gemini（agy）号里另有一份 Claude 额度，
    # Gemini 额度用完后同一个号接着用它，排在 Claude 第二号之前。{"default": "claude-sonnet-5-5-medium", "judge": "claude-opus-5-5-high"}
    for acct, mdl in tries:
        env = os.environ.copy()
        if acct:
            env["HOME"] = env["USERPROFILE"] = os.path.expanduser(acct)
        out = wd / f"agy_{Path(acct).name if acct else 'default'}_{mdl}.log"
        perm = ["--dangerously-skip-permissions"] if CFG.get("gemini_run_commands") else ["--mode", "accept-edits"]
        cmd = [exe("agy"), "-p", prompt, "--model", mdl, "--add-dir", str(wd), *perm,
               "--output-format", "text"]
        print(f"agy 用 {mdl}（账号 {acct or '默认'}）", flush=True)
        rc = run_with_timeout(cmd, wd, limit, env, tee=out)
        text = out.read_text(encoding="utf-8", errors="ignore")[-4000:] if out.exists() else ""
        if rc != 0 and re.search(r"Authentication required|not logged in|please log ?in|login required", text, re.I):
            print("agy 说要登录，30 秒后重试一次", flush=True)  # 偶发误报，重试一次
            time.sleep(30)
            rc = run_with_timeout(cmd, wd, limit, env, tee=out)
            text = out.read_text(encoding="utf-8", errors="ignore")[-4000:] if out.exists() else ""
            if rc != 0 and re.search(r"Authentication required|not logged in|please log ?in|login required", text, re.I):
                alarm("Gemini 要重新登录", f"{CFG['machine']} 的 agy（账号 {acct or '默认'}）跑 {tid} 时两次报要登录，请看 {out}")
        if rc != 0 and (QUOTA_RE.search(text) or "RESOURCE_EXHAUSTED" in text):
            agy_mark_exhausted(acct, mdl, retry_after(text))
            print(f"agy 账号 {acct} 的 {mdl} 额度用完（rc={rc}），换下一档", flush=True)
            quota_hit = True
            continue
        quota_hit = False
        break
    if quota_hit:  # 所有档都额度用完：退回待领取，免得板上挂"进行中"却没有进程
        for name in WORK_REPOS:
            git(wd / name, "checkout", "-q", "--", ".", check=False)
        set_row(bpath, tid, 状态=f"待领取（{board_now():%m-%d %H:%M} {CFG['machine']} 的 Gemini 各档额度都用完，脚本退回，等 Codex 或额度恢复）",
                执行者="", 开始="")
        ok, why = push(rdir, f"{tid} 退回待领取：{CFG['machine']} Gemini 额度用完 [领活脚本]")
        if ok:  # 能自动退回的不报，等别的引擎重领；推不上去才报
            log(f"{tid} 代领后 Gemini 各档都报额度用完，已退回待领取")
        else:
            alarm("Gemini 额度用完、退回失败", f"{tid} 代领后 Gemini 各档都报额度用完，想退回待领取但推送失败：{why}。板上可能还挂进行中。")
        return 0
    row = row_of(bpath, tid) or {}
    if row.get("状态", "").startswith("进行中") and not CFG.get("gemini_run_commands"):  # 模型没把状态改掉：多半没做完，改成卡住等人看（能跑命令时可能是后台长作业，交给租约看）
        set_row(bpath, tid, 状态="卡住")
        m = re.search(r"\]\(([^)]+)\)", row.get("任务文件", ""))
        tf = (bpath.parent / m.group(1)) if m else None
        if tf and tf.exists():
            with open(tf, "a", encoding="utf-8") as f:
                f.write(f"\n- {board_now():%Y-%m-%d %H:%M} 领活脚本：{mname} 退出码 {rc}，没有把状态改成待验收或卡住，"
                        f"脚本改成卡住；日志在{CFG['machine']}的 {out}。[领活脚本]\n")
    for name in WORK_REPOS:
        ok, why = push(wd / name, f"{tid}：{mname} 交付（{CFG['machine']}，脚本代提交）[{mname}]")
        print(f"{name} 推送：{'成功' if ok else '失败'} {why}", flush=True)
        if not ok:
            alarm("领活推送失败", f"{tid} 的交付没推上 {name}（{CFG['machine']}）：{why}。改动在 {wd / name}，请手工推。")
    return rc or 0


def locked_by_other(acct):
    lockf = CFG.get("codex_lock")
    if not lockf:
        return False
    p = Path(os.path.expanduser(lockf))
    if not p.exists():
        return False
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return Path(acct).name in txt and "pid" in txt.lower() and any(alive(int(x)) for x in re.findall(r"\b(\d{2,7})\b", txt))


def run_with_timeout(cmd, cwd, limit, env, stdin_text=None, tee=None):
    fo = open(tee, "wb") if tee else None
    p = subprocess.Popen(cmd, cwd=str(cwd), env=env, **detach_kw(),
                         stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                         stdout=fo or None, stderr=subprocess.STDOUT if fo else None)
    try:
        if stdin_text is not None:
            p.stdin.write(stdin_text.encode())
            p.stdin.close()
        return p.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid, gentle=True)
        time.sleep(10)
        if p.poll() is None:
            kill_tree(p.pid)
        print(f"超时 {limit // 3600} 小时，已结束", flush=True)
        return -9
    finally:
        if fo:
            fo.close()
            sys.stdout.write(Path(tee).read_text(encoding="utf-8", errors="ignore")[-20000:])
            sys.stdout.flush()


# ---------- 额度记账（配置 quota_report 打开）----------
QUOTA_FILE = BASE / "quota.json"
ALERT_PATH = CFG.get("quota_alert_file", "status/quota-alerts.md")  # context 仓库里的相对路径
STOPPED = "卡住（负责人暂停，进程已结束，恢复后改回待领取）"


def quota_edit(fn):
    """在锁里读改写 quota.json（几个任务进程可能同时写）。fn(状态) 原地改，返回值透传。"""
    lock = BASE / "quota.lock"
    for _ in range(100):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 120:
                    lock.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.2)
    try:
        try:
            st = json.loads(QUOTA_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        st.setdefault("until", None)
        st.setdefault("days", {})
        st.setdefault("outbox", [])
        r = fn(st)
        QUOTA_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        return r
    finally:
        lock.unlink(missing_ok=True)


def retry_after(text):
    """从报错里找"多久后重试"；找不到按 1 小时。返回时间戳（秒）。"""
    m = re.search(r"(?:try again|retry|resets?)\s+(?:in|after)\s+(?:about\s+)?(\d+)\s*(minute|min|hour|hr|day)", text, re.I)
    at = re.search(r"try again at (\w+) (\d+)(?:st|nd|rd|th)?,? (\d{4}),? (\d+:\d+ ?[AP]M)", text, re.I)
    if at:  # "try again at Dec 10th, 2026 4:31 PM"：本机时间
        for fmt in ("%b %d %Y %I:%M %p", "%B %d %Y %I:%M %p", "%b %d %Y %I:%M%p", "%B %d %Y %I:%M%p"):
            try:
                return dt.datetime.strptime(" ".join(at.groups()), fmt).timestamp()
            except ValueError:
                pass
    sec = 3600
    hm = re.search(r"resets? in (?:(\d+)h)?(?:(\d+)m)?", text, re.I)
    if hm and (hm.group(1) or hm.group(2)):
        return time.time() + int(hm.group(1) or 0) * 3600 + int(hm.group(2) or 0) * 60 + 60
    if m:
        sec = int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)[0].lower()]
    return time.time() + sec


def stamp(ts):
    return dt.datetime.fromtimestamp(ts, BOARD_TZ).strftime("%m-%d %H:%M")


def quota_after_run(repo, board, tid, wd, secs, tokens, exhausted, text):
    day = board_now().date().isoformat()

    def upd(st):
        d = st["days"].setdefault(day, {"count": 0, "secs": 0, "secs_n": 0, "tokens": 0, "tok_n": 0})
        d["count"] += 1
        d["secs"] += int(secs)
        d["secs_n"] += 1
        if tokens is not None:
            d["tokens"] += tokens
            d["tok_n"] += 1
        if exhausted:
            st["until"] = max(st["until"] or 0, retry_after(text))
            st["outbox"].append({"kind": "hit", "at": time.time(), "until": st["until"], "task": tid})
        return st["until"]
    until = quota_edit(upd)
    if exhausted:  # 卡退回待领取（只退本机领的、还在进行中的），下次额度恢复后再领
        rdir = wd / repo
        git(rdir, "pull", "-q", "--rebase", check=False)
        row = row_of(rdir / board, tid) or {}
        if row.get("状态", "").startswith("进行中") and CFG["machine"] in row.get("执行方", "") + row.get("执行者", ""):
            set_row(rdir / board, tid, 状态=f"待领取（额度用完，{stamp(until)} {TZNAME} 后重试）", 执行者="", 开始="")
            ok, why = push(rdir, f"{CFG['machine']}：{tid} 额度用完，退回待领取 [领活脚本]")
            print(f"退回待领取：{'成功' if ok else '失败'} {why}", flush=True)
        quota_publish()


def table_upsert(text, key, values, insert):
    """改 Markdown 表里 key 那几列都对上的行；没有且 insert 为真就加在表尾。"""
    lines = text.splitlines(keepends=True)
    hdr, last = None, None
    for i, line in enumerate(lines):
        st = line.strip()
        if not st.startswith("|"):
            if hdr is not None and set(key) <= set(hdr) and last is not None and insert:
                break
            hdr = None
            continue
        cs = split_cells(st)
        if hdr is None:
            hdr = cs
            continue
        if set("".join(cs)) <= set("-: "):
            continue
        if not set(key) | set(values) <= set(hdr):
            continue
        last = i
        if all(cs[hdr.index(k)] == v for k, v in key.items()):
            for k, v in values.items():
                cs[hdr.index(k)] = str(v)
            lines[i] = "| " + " | ".join(cs) + " |\n"
            return "".join(lines)
    if insert and last is not None and hdr is not None:
        row = dict(key, **values)
        lines.insert(last + 1, "| " + " | ".join(str(row.get(h, "")) for h in hdr) + " |\n")
        return "".join(lines)
    return text


def quota_publish():
    """把攒下的额度事件和前几天的用量写进 context 仓库的 quota_alert_file 并推送；失败留着下轮再推。"""
    today = board_now().date().isoformat()

    def take(st):
        days = {k: v for k, v in st["days"].items() if k < today}
        return list(st["outbox"]), days
    events, days = quota_edit(take)
    if not events and not days:
        return
    me, acct = CFG["machine"], CFG.get("account_label", "")
    tmp = WORK / f"quota-publish-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        rc, _, err = git_retry(["clone", "-q", "--depth", "1", repo_url(CONTEXT), str(tmp)])
        if rc != 0:
            raise RuntimeError(err.strip()[:200])
        f = tmp / ALERT_PATH
        text = f.read_text(encoding="utf-8")
        for ev in events:
            if ev["kind"] == "hit":
                vals = {"账号": acct, "状态": "额度用完", "撞限额时间": stamp(ev["at"]) + " " + TZNAME,
                        "预计恢复": stamp(ev["until"]) + " " + TZNAME, "撞的任务": ev["task"]}
            else:
                vals = {"账号": acct, "状态": f"正常（{stamp(ev['at'])} {TZNAME} 恢复）", "撞限额时间": "", "预计恢复": "", "撞的任务": ""}
            text = table_upsert(text, {"机器": me}, vals, insert=True)
        for day in sorted(days):
            d = days[day]
            dur = f"{d['secs']} 秒" + (f"（{d['secs_n']}/{d['count']} 个有记录）" if d["secs_n"] < d["count"] else "")
            tok = str(d["tokens"]) if d["tok_n"] else "—"
            if 0 < d["tok_n"] < d["count"]:
                tok += f"（{d['tok_n']}/{d['count']} 个有记录）"
            text = table_upsert(text, {"日期": day, "机器": me}, {"起了几个任务": d["count"], "合计运行时长": dur,
                                                                "tokens used 合计": tok}, insert=True)
        f.write_text(text, encoding="utf-8")
        ok, why = push(tmp, f"{me}：额度状态与每日用量 [领活脚本自动记录]")
        if not ok:
            raise RuntimeError(why)

        def done(st):
            st["outbox"] = st["outbox"][len(events):]
            for k in days:
                st["days"].pop(k, None)
        quota_edit(done)
    except Exception as e:
        log(f"额度记录没推上去，下轮再推：{e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def quota_poll():
    """每轮开头：到了恢复时间就记"正常"；还没到就不领新卡（返回 True）。顺手补推前几天的用量。"""
    def chk(st):
        if st["until"] and time.time() >= st["until"]:
            st["until"] = None
            st["outbox"].append({"kind": "normal", "at": time.time()})
        return st["until"]
    until = quota_edit(chk)
    if until and "codex" in CFG.get("engines", []) and codex_probe():
        # 额度可能提前重置：记录的恢复时间还没到时，每 30 分钟花一句话试一次，通了就清掉
        def clr(st):
            st["until"] = None
            st["outbox"].append({"kind": "normal", "at": time.time()})
            return None
        until = quota_edit(clr)
        log("Codex 额度提前恢复了（试跑一句通过），清掉恢复时间，Codex 卡照常领")
    quota_publish()
    if until:
        log(f"Codex 额度用完，{stamp(until)} {TZNAME} 前 Codex 卡排队（能转 Gemini 的转 Gemini，别的引擎照常）")
        return True
    return False


PROBE_FILE = BASE / "codex_probe.json"


def codex_probe(every_min=30):
    """记着额度用完、但可能已经提前重置：用最后一个账号试跑一句（隔 every_min 分钟最多一次）。通了返回 True。"""
    try:
        last = json.loads(PROBE_FILE.read_text(encoding="utf-8")).get("at", 0)
    except (OSError, ValueError):
        last = 0
    if time.time() - last < every_min * 60:
        return False
    PROBE_FILE.write_text(json.dumps({"at": time.time()}), encoding="utf-8")
    accounts = CFG.get("codex_accounts") or [None]
    env = os.environ.copy()
    if accounts[-1]:
        env["CODEX_HOME"] = os.path.expanduser(accounts[-1])
    if CFG.get("proxy"):
        env["HTTPS_PROXY"] = env["https_proxy"] = env["HTTP_PROXY"] = env["http_proxy"] = CFG["proxy"]
    tmp = WORK / "codex-probe"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        p = subprocess.run([exe("codex"), "exec", "-C", str(tmp), "--skip-git-repo-check", "-"], input="只回复 OK 两个字母",
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False
    ok = p.returncode == 0 and not QUOTA_RE.search(p.stdout + p.stderr) and "OK" in p.stdout
    log(f"试跑 Codex 看额度恢复没有：{'通了' if ok else '还没'}")
    return ok


# ---------- 立即停止 ----------
def stop_all():
    """在跑的卡写成"卡住（负责人暂停…）"并推送，再结束进程树。调用方先放好 PAUSE。"""
    ended, problems = [], []
    for tid in sorted(running_ids()):
        pid, birth, _ = read_pidfile(RUNNING / f"{tid}.pid")
        try:
            job = json.loads((RUNNING / f"{tid}.job.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            job = None
        if job:
            tmp = WORK / f"stop-{tid}-{os.getpid()}"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                rc, _, err = git_retry(["clone", "-q", "--depth", "1", repo_url(job["repo"]), str(tmp)])
                if rc != 0:
                    raise RuntimeError(err.strip()[:200])
                row = row_of(tmp / job["board"], tid) or {}
                if row.get("状态", "").startswith(("进行中", "待领取")) and CFG["machine"] in row.get("执行方", "") + row.get("执行者", ""):
                    set_row(tmp / job["board"], tid, 状态=STOPPED)
                    ok, why = push(tmp, f"{CFG['machine']}：负责人暂停，{tid} 进程已结束 [领活脚本]")
                    if not ok:
                        raise RuntimeError(why)
            except Exception as e:
                problems.append(f"{tid} 任务板没写上（{e}）")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        else:
            problems.append(f"{tid} 找不到派单记录，任务板没改")
        if alive(pid, birth):
            kill_tree(pid)
            time.sleep(2)
        if alive(pid, birth):
            problems.append(f"{tid} 进程没确认结束")
        else:
            ended.append(tid)
            release(tid)
    msg = f"助手已暂停，正在运行的 {len(ended)} 个任务已停止。"
    if problems:
        msg += "\n" + "；".join(problems) + "。请核对任务板。"
        log("立即停止：" + "；".join(problems))
    print(msg)
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) >= 6 and sys.argv[1] == "--run":
        sys.exit(run_task(*sys.argv[2:6]))
    if sys.argv[1:] == ["--status"]:
        print_status()
        sys.exit(0)
    if sys.argv[1:] == ["--count"]:
        print(len(running_ids()))
        sys.exit(0)
    if sys.argv[1:] == ["--stop"]:
        sys.exit(stop_all())
    sys.exit(poll(dry="--dry" in sys.argv))
