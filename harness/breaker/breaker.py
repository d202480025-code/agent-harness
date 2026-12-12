#!/usr/bin/env python3
"""后台任务熔断器：包在定时任务原命令外面，同一原因连续失败就停下并通知一次，不再无限重试。

用法（写在 launchd plist 的 ProgramArguments 里，包在原命令外面）：
    python3 breaker.py <任务名> -- <原命令> [参数...]
    python3 breaker.py --status            看各任务的计数和是否已停
    python3 breaker.py --reset <任务名>    修好之后恢复

规则：
  - 同一个原因连续失败 limit 次（默认 3）就熔断，通知一次。成功一次计数清零。
  - auto 名单里的任务半开重试：每 retry_s 秒（默认 30 分钟）试一次，原因是断网的网络一通就立刻试；
    成功自动恢复并通知一次；熔断满 hard_s 秒（默认 24 小时）仍没恢复才转人工 --reset。
  - daily 名单里的任务（通常是一次要花较多模型额度的）：熔断后每 daily_s 秒（默认 24 小时）自动试一次，
    成功就解除并通知；不转人工。
  - 其余没列名的任务熔断后一直停，等人 --reset。
  - 额度类失败（429、usage limit 等）单独算，所有任务都适用：不计入上面的连续失败，
    等到报错里给的重置时间（认不出就 1 小时）再试；连续 limit 次额度失败才真熔断。
"原因" = 退出码 + 输出里最后一条像报错的行（数字、哈希、时间抹掉后比较）。
原命令的输出原样转给 stdout，launchd 日志照旧。

配置 $AGENT_HOME/breaker/config.json（可用环境变量 AGENT_BREAKER_CONFIG 改），见 examples/config/breaker.example.json。
通知：环境变量 HARNESS_NOTIFY_CMD（命令，参数为 标题 正文）或 HARNESS_NOTIFY_WEBHOOK（POST JSON {"title","text"}）。
心跳（可选）：环境变量 HARNESS_HEARTBEAT_CMD（命令，参数为 任务名 一个词），每次任务被调起时在后台调用一次。
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

AGENT_HOME = Path(os.environ.get("AGENT_HOME", Path.home() / "agent-harness")).expanduser()
CFG_F = Path(os.environ.get("AGENT_BREAKER_CONFIG", AGENT_HOME / "breaker" / "config.json")).expanduser()
try:
    CFG = json.loads(CFG_F.read_text(encoding="utf-8"))
except (OSError, ValueError):
    CFG = {}
STATE = Path(CFG.get("state_dir", AGENT_HOME / "state" / "breaker")).expanduser()
LIMIT = int(CFG.get("limit", 3))
AUTO = set(CFG.get("auto", [])) | set(os.environ.get("BREAKER_AUTO_TEST", "").split())
DAILY = set(CFG.get("daily", [])) | set(os.environ.get("BREAKER_DAILY_TEST", "").split())
RETRY_S = int(CFG.get("retry_s", 30 * 60))
HARD_S = int(CFG.get("hard_s", 24 * 3600))
DAILY_S = int(CFG.get("daily_s", 24 * 3600))
PROBE_HOSTS = CFG.get("probe_hosts", ["github.com", "api.anthropic.com"])
ME = Path(__file__).resolve()

ERRWORDS = re.compile(r"失败|出错|异常|错误|error|Error|ERROR|fatal|Traceback|denied|refused|timed? ?out|超时", re.I)
NETWORDS = re.compile(r"resolve host|ENOTFOUND|unable to access|Could not connect|Connection (refused|reset|timed out)|"
                      r"Network is unreachable|Operation timed out|timed? ?out|Can't reach|TLS|SSL|网络|连不上|拉取失败", re.I)
QUOTAWORDS = re.compile(r"hit your .{0,20}limit|usage.?limit|rate.?limit|Too Many Requests|额度用完|quota", re.I)
QUOTA_DEFAULT_S, QUOTA_MARGIN_S = 3600, 120
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def norm(line):
    s = re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d)?", "", line)
    s = re.sub(r"\b[0-9a-f]{7,40}\b", "#", s)
    s = re.sub(r"\d+(\.\d+)?", "#", s)
    return re.sub(r"\s+", " ", s).strip()[:200]


def reason_of(rc, tail):
    lines = [l for l in tail if l.strip()]
    errs = [l for l in lines if ERRWORDS.search(l)]
    pick = errs[-1] if errs else (lines[-1] if lines else "")
    return f"退出码 {rc}：{norm(pick)}", pick.strip()[:300]


def load(name):
    try:
        return json.loads((STATE / f"{name}.json").read_text())
    except (OSError, ValueError):
        return {"count": 0, "reason": ""}


def save(name, st):
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / f"{name}.json").write_text(json.dumps(st, ensure_ascii=False, indent=1))


def notify(title, body):
    """通用通知：命令或 webhook，都从环境变量读；失败不影响调用方。"""
    if os.environ.get("BREAKER_DRY"):
        print(f"[演练，不发通知] {title}：{body}")
        return
    cmd, hook = os.environ.get("HARNESS_NOTIFY_CMD"), os.environ.get("HARNESS_NOTIFY_WEBHOOK")
    try:
        if cmd:
            subprocess.run([*cmd.split(), title, body], timeout=120)
        elif hook:
            data = json.dumps({"title": title, "text": body}, ensure_ascii=False).encode()
            urllib.request.urlopen(urllib.request.Request(hook, data, {"Content-Type": "application/json"}), timeout=30)
    except Exception as e:  # noqa: BLE001
        print(f"通知失败：{e}", file=sys.stderr)


def retry_s(name):
    return DAILY_S if name in DAILY else RETRY_S


def status():
    for p in sorted(STATE.glob("*.json")):
        st = json.loads(p.read_text())
        if (STATE / f"{p.stem}.tripped").exists():
            trip = "每天自动试一次" if p.stem in DAILY else "已停（人工）" if st.get("hard") or p.stem not in AUTO else "半开重试中"
        elif st.get("quota_until", 0) > time.time():
            trip = f"额度等待中（{time.strftime('%m-%d %H:%M', time.localtime(st['quota_until']))} 后再试，已 {st.get('qcount')} 次）"
        else:
            trip = "在跑"
        print(f"{p.stem}: {trip} 连续失败 {st['count']} 次 {st.get('reason', '')}")


def net_ok():
    import socket
    for host in PROBE_HOSTS:
        try:
            socket.create_connection((host, 443), timeout=5).close()
            return True
        except OSError:
            pass
    return False


def quota_reset(text, now=None):
    """从 "resets 2:40am (Europe/London)"、"resets Dec 3, 2:40am" 这类文字算重置时刻；认不出就 1 小时后。"""
    from datetime import datetime, timedelta
    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        ZoneInfo = None
    now = now or time.time()
    m = re.search(r"resets?\s+(?:at\s+)?(?:([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(?:at\s+)?)?(\d{1,2})(?::(\d\d))?\s*([ap]m)?(?:\s*\(([\w/+-]+)\))?", text, re.I)
    if not m:
        return now + QUOTA_DEFAULT_S
    mon, day, hh, mm, ap, tzname = m.groups()
    hh, mm = int(hh), int(mm or 0)
    if ap:
        hh = hh % 12 + (12 if ap.lower() == "pm" else 0)
    tz = None
    if tzname and ZoneInfo:
        try:
            tz = ZoneInfo(tzname)
        except Exception:  # noqa: BLE001
            tz = None
    cur = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    try:
        if mon and mon.lower()[:3] in MONTHS:
            t = cur.replace(month=MONTHS[mon.lower()[:3]], day=int(day), hour=hh, minute=mm, second=0, microsecond=0)
            if t.timestamp() < now - 86400:
                t = t.replace(year=t.year + 1)
        else:
            t = cur.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t.timestamp() <= now:
                t += timedelta(days=1)
    except ValueError:
        return now + QUOTA_DEFAULT_S
    return t.timestamp() + QUOTA_MARGIN_S


def run(cmd):
    tail = []
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    for raw in p.stdout:
        sys.stdout.buffer.write(raw)
        sys.stdout.flush()
        tail = (tail + [raw.decode("utf-8", "replace").rstrip("\n")])[-40:]
    return p.wait(), tail


def stamp():
    return time.strftime("%F %T")


def heartbeat(name, what):
    """可选心跳：只管"该来没来"（机器掉线、定时项被卸掉），失败几次算熔断仍归本脚本。后台发，不拖慢任务。"""
    cmd = os.environ.get("HARNESS_HEARTBEAT_CMD")
    if not cmd:
        return
    try:
        subprocess.Popen([*cmd.split(), name, what], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def main(argv):
    if argv[:1] == ["--status"]:
        status()
        return 0
    if argv[:1] == ["--reset"] and len(argv) == 2:
        for suf in (".tripped", ".json"):
            (STATE / f"{argv[1]}{suf}").unlink(missing_ok=True)
        print(f"{argv[1]} 已恢复")
        return 0
    if len(argv) < 3 or argv[1] != "--":
        print(__doc__)
        return 2
    name, cmd = argv[0], argv[2:]
    reset_hint = f"修好后：python3 {ME} --reset {name}"
    heartbeat(name, "start")
    trip = STATE / f"{name}.tripped"
    st = load(name)
    probing = False
    if not trip.exists() and st.get("quota_until", 0) > time.time():
        left = int((st["quota_until"] - time.time()) / 60)
        print(f"{stamp()} [熔断] {name} 额度用完，等重置（约 {left} 分钟后，{time.strftime('%m-%d %H:%M', time.localtime(st['quota_until']))}）再试，"
              f"已连续 {st.get('qcount', 0)} 次", flush=True)
        return 0
    if trip.exists():
        now = time.time()
        since = st.get("tripped_at", trip.stat().st_mtime)
        if name not in DAILY and (name not in AUTO or st.get("hard")):
            print(f"{stamp()} [熔断] {name} 已停（{trip.read_text().strip()[:200]}），{reset_hint}", flush=True)
            return 0
        is_net = bool(NETWORDS.search(st.get("line", "") + st.get("reason", "")))
        due = now - st.get("last_try", since) >= retry_s(name)
        if not (due or (is_net and name in AUTO and net_ok())):
            print(f"{stamp()} [熔断] {name} 半开等待中，下次试探在 {int((retry_s(name) - (now - st.get('last_try', since))) / 60)} 分钟后", flush=True)
            return 0
        probing = True
        print(f"{stamp()} [熔断] {name} 试探一次{'（网络已通）' if is_net and not due else ''}", flush=True)
    rc, tail = run(cmd)
    if rc == 0:
        if probing:
            trip.unlink(missing_ok=True)
            mins = int((time.time() - st.get("tripped_at", time.time())) / 60)
            print(f"{stamp()} [熔断] {name} 已自动恢复", flush=True)
            notify("后台任务恢复了", f"「{name}」停了约 {mins // 60} 小时 {mins % 60} 分钟后，自动重试成功、已恢复，不用处理。")
        if st.get("count") or st.get("qcount") or probing:
            if st.get("qcount"):
                print(f"{stamp()} [熔断] {name} 额度恢复后试成功", flush=True)
            save(name, {"count": 0, "reason": ""})
        return 0
    key, raw_line = reason_of(rc, tail)
    qlines = [l for l in tail if QUOTAWORDS.search(l)]
    if qlines and not probing:
        q = st.get("qcount", 0) + 1
        until = quota_reset(qlines[-1])
        st.update(qcount=q, quota_until=until, last=stamp(), qline=qlines[-1].strip()[:300])
        if q >= LIMIT:
            st.update(hard=name not in DAILY, tripped_at=time.time(), last_try=time.time(), line=st["qline"], reason=f"额度：{norm(st['qline'])}")
            trip.parent.mkdir(parents=True, exist_ok=True)
            trip.write_text(f"{stamp()} 额度类失败连续 {LIMIT} 次（每次都等到重置后才试）：{st['qline']}\n")
            print(f"{stamp()} [熔断] {name} 额度类失败连续 {LIMIT} 次，已停", flush=True)
            notify("后台任务停了", f"「{name}」额度用完后，等到重置时间再试，连续 {LIMIT} 次都还是额度不够，"
                   f"{'先停下，之后每天自动试一次，恢复了会通知' if name in DAILY else '已停下等人看'}。\n"
                   f"最后一次：{st['qline']}\n{reset_hint}")
        else:
            print(f"{stamp()} [熔断] {name} 额度用完（第 {q} 次），{time.strftime('%m-%d %H:%M', time.localtime(until))} 后再试", flush=True)
        save(name, st)
        return 0
    if probing:
        st.update(last_try=time.time(), line=raw_line or st.get("line", ""), last=stamp())
        if name in AUTO and time.time() - st["tripped_at"] >= HARD_S:
            st["hard"] = True
            trip.write_text(f"{stamp()} 熔断 {HARD_S // 3600} 小时仍没恢复，转人工：{raw_line or key}\n")
            notify("后台任务一直没恢复", f"「{name}」熔断后自动试了 {HARD_S // 3600} 小时仍没恢复，现在停住等人修。\n"
                   f"原因：{raw_line or key}\n{reset_hint}")
        save(name, st)
        return rc
    st = {"count": st["count"] + 1 if st.get("reason") == key else 1, "reason": key, "last": stamp(), "line": raw_line}
    if st["count"] >= LIMIT:
        st.update(tripped_at=time.time(), last_try=time.time())
        trip.parent.mkdir(parents=True, exist_ok=True)
        trip.write_text(f"{st['last']} 连续 {LIMIT} 次：{raw_line or key}\n")
        print(f"{stamp()} [熔断] {name} 同一原因连续失败 {LIMIT} 次，已停", flush=True)
        if name in DAILY:
            body = (f"后台任务「{name}」同一个原因连续失败 {LIMIT} 次，先停下，之后每天自动试一次，恢复了会通知。\n"
                    f"原因：{raw_line or key}")
        elif name in AUTO:
            body = (f"「{name}」同一个原因连续失败 {LIMIT} 次，先停下，之后每 {RETRY_S // 60} 分钟自动试一次"
                    f"{'，网络一通就立刻试' if NETWORDS.search(raw_line + key) else ''}；恢复了会再通知，"
                    f"{HARD_S // 3600} 小时还不好才要人修。\n原因：{raw_line or key}")
        else:
            body = (f"后台任务「{name}」同一个原因连续失败 {LIMIT} 次，已自动停下，等人修。\n"
                    f"原因：{raw_line or key}\n{reset_hint}")
        notify("后台任务停了", body)
    save(name, st)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
