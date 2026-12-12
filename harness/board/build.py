#!/usr/bin/env python3
"""生成总看板 markdown（以及可选的只读看板网页）。

流程：各仓库 fetch 到最新 → 从各项目状态文件开头、看板来源表、待负责人清单、所有名字含"任务板"的 .md
汇总出 context 仓库的总看板（默认 `状态/总看板.md`，内容变了才提交推送）→ 可选：写出静态 index.html。
仓库副本每次 `git reset --hard origin/HEAD` 跟上远端；除了总看板这一个文件，不在副本里改任何东西。

用法：python3 build.py [--no-html]

配置：$BOARD_CONFIG，默认 $AGENT_HOME/board/config.json（格式见 examples/config/board.example.json）；没有配置文件时全用默认值。
环境变量：
  BOARD_HOME        看板根目录（里面有 repos/ 和 site/），覆盖配置里的 home
  BOARD_NO_FETCH=1  不拉取，直接用现有副本（调试用）
  BOARD_NO_PUSH=1   总看板只写到副本里，不提交推送（调试用）
  BOARD_GIT_NAME    提交署名（多台机器都可能生成时用来区分，例如备机接班时）
"""
import html
import json
import os
import posixpath
import re
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

AGENT_HOME = os.path.expanduser(os.environ.get("AGENT_HOME", "~/agent-harness"))
_cfg_path = os.environ.get("BOARD_CONFIG", os.path.join(AGENT_HOME, "board", "config.json"))
CFG = json.load(open(_cfg_path, encoding="utf-8")) if os.path.exists(_cfg_path) else {}

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(CFG.get("timezone", "UTC"))
except Exception:  # pragma: no cover
    TZ = timezone.utc

OWNER = CFG.get("github_owner", "your-org")
HOME = os.path.expanduser(os.environ.get("BOARD_HOME") or CFG.get("home", os.path.join(AGENT_HOME, "board")))
CONTEXT = CFG.get("context_repo", "context")
REPOS = CFG.get("repos", [CONTEXT])
ME = CFG.get("owner_label", "负责人")  # 任务板、状态文件里代表负责人的写法
SUMMARY = (CONTEXT, CFG.get("summary_path", "状态/总看板.md"))
SOURCES = (CONTEXT, CFG.get("sources_path", "状态/看板来源.md"))
WAITING = (CONTEXT, CFG.get("waiting_path", "状态/待%s.md" % ME))
README = (CONTEXT, CFG.get("readme_path", "README.md"))
# 可选：网页"全局"一节里额外显示某个状态文件的某一节，例如 {"repo": "workhub", "path": "project-a/状态.md", "section": "当前结论"}
HIGHLIGHT = CFG.get("highlight")
SITE_URL = CFG.get("site_url")  # 可选：网页版地址，写进总看板
TITLE = CFG.get("title", "看板")
GIT_ID = ["-c", "user.name=" + (os.environ.get("BOARD_GIT_NAME") or CFG.get("git_name", "看板脚本")),
          "-c", "user.email=" + CFG.get("git_email", "board@localhost")]
# 板上的特殊约定：这些板里"待领取"的任务要负责人动手下发，写成 {"仓库:路径": "怎么下发"}
DISPATCH_BY_ME = {tuple(k.split(":", 1)): v for k, v in CFG.get("dispatch_by_owner", {}).items()}

STATUS_GROUPS = [
    # (分组键, 显示名, 匹配的状态词)
    ("blocked", "卡住", ["卡住"]),
    ("confirm", "待%s确认" % ME, ["待%s确认" % ME]),
    ("review", "待验收", ["待验收"]),
    ("doing", "进行中", ["进行中", "返工", "待继续"]),
    ("todo", "待领取", ["待领取"]),
    ("done", "已完成", ["已验收", "已完成", "完成"]),
    ("void", "作废", ["作废", "放弃", "取消", "已关闭", "已停止"]),
]
GROUP_NAME = {k: n for k, n, _ in STATUS_GROUPS}


# ---------- git ----------

def git(repo, *args, check=True):
    r = subprocess.run(["git", "-c", "core.quotepath=false", "-C", os.path.join(HOME, "repos", repo), *args],
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr.strip()))
    return r.stdout


def refresh(repo):
    """跟上远端；失败返回错误说明，页面上显示。"""
    if os.environ.get("BOARD_NO_FETCH"):
        return None
    try:
        git(repo, "fetch", "-q", "origin")
        git(repo, "reset", "-q", "--hard", "origin/HEAD")
        return None
    except Exception as e:  # 网络断了就用旧数据，页面上标出来
        return "%s 拉取失败，显示的是上次的数据：%s" % (repo, str(e)[:200])


def last_commit(repo, path):
    out = git(repo, "log", "-1", "--format=%ct", "--", path, check=False).strip()
    return datetime.fromtimestamp(int(out), TZ) if out else None


def read(repo, path):
    p = os.path.join(HOME, "repos", repo, path)
    if not os.path.exists(p):
        return ""
    with open(p, encoding="utf-8") as f:
        return f.read()


def gh_url(repo, path, kind="blob"):
    return "https://github.com/%s/%s/%s/HEAD/%s" % (OWNER, repo, kind, urllib.parse.quote(path))


# ---------- markdown ----------

def split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells = re.split(r"(?<!\\)\|", line)
    return [c.strip().replace("\\|", "|") for c in cells]


SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def parse_tables(text):
    """返回 [{heading, header, rows:[dict]}]，heading 是表格所在的最近一级标题。"""
    lines = text.splitlines()
    tables, heading, i = [], "", 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^#{1,6}\s+(.*)", ln)
        if m:
            heading = m.group(1).strip()
        if ln.strip().startswith("|") and i + 1 < len(lines) and SEP_RE.match(lines[i + 1]):
            header = split_row(ln)
            rows, j = [], i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = split_row(lines[j])
                cells += [""] * (len(header) - len(cells))
                rows.append(dict(zip(header, cells)))
                j += 1
            tables.append({"heading": heading, "header": header, "rows": rows})
            i = j
            continue
        i += 1
    return tables


def section(text, title_prefix):
    """取以 title_prefix 开头的二级或三级标题下的正文（到下一个同级或更高标题为止）。"""
    out, on, level = [], False, 0
    for ln in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", ln)
        if m:
            if on and len(m.group(1)) <= level:
                break
            if not on and m.group(2).strip().startswith(title_prefix):
                on, level = True, len(m.group(1))
                out.append(ln)
                continue
        if on:
            out.append(ln)
    return "\n".join(out)


def plain(s):
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    return re.sub(r"[*`]", "", s).strip()


def first_link(s):
    m = re.search(r"\[[^\]]*\]\(([^)]+)\)", s)
    return m.group(1) if m else None


def resolve(repo, base_path, href):
    """把 md 里的相对链接变成 (repo, path)；外链返回 None。"""
    if re.match(r"^[a-z]+:", href) or href.startswith("#"):
        return None
    href = urllib.parse.unquote(href.split("#")[0])
    return repo, posixpath.normpath(posixpath.join(posixpath.dirname(base_path), href))


def inline(s, repo, base_path):
    """把单元格/段落里的少量 md 语法转成 html。"""
    out, pos = [], 0
    for m in re.finditer(r"\[([^\]]*)\]\(([^)]+)\)", s):
        out.append(_fmt(s[pos:m.start()]))
        href = m.group(2)
        r = resolve(repo, base_path, href)
        url = gh_url(*r) if r else href
        out.append('<a href="%s" target="_blank" rel="noopener">%s</a>' % (html.escape(url), _fmt(m.group(1))))
        pos = m.end()
    out.append(_fmt(s[pos:]))
    return "".join(out)


def _fmt(s):
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return s


DATE_RE = re.compile(r"(20\d\d)-(\d\d)-(\d\d)(?:[ T](\d\d):(\d\d))?")


def parse_date(s):
    m = DATE_RE.search(s or "")
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    return datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), tzinfo=TZ)


def status_group(s):
    s = plain(s)
    for key, _, words in STATUS_GROUPS:
        if any(s.startswith(w) for w in words):
            return key
    for key, _, words in STATUS_GROUPS:  # 状态词不在开头的兜底
        if any(w in s for w in words):
            return key
    return "other"


def short_exec(s):
    s = plain(s)
    if not s:
        return "未指定"
    s = re.split(r"[（(，,]", s)[0].strip()
    return s or "未指定"


# ---------- 数据收集 ----------

def collect_boards(now):
    tasks, boards = [], []
    for repo in REPOS:
        out = git(repo, "ls-files", "-z", check=False)
        paths = sorted(p for p in out.split("\0") if p.endswith(".md") and "任务板" in posixpath.basename(p))
        for path in paths:
            text = read(repo, path)
            m = re.search(r"^#\s+(.+)$", text, re.M)
            title = m.group(1).strip() if m else posixpath.basename(path)[:-3]
            board_id = "%s/%s" % (repo, path)
            tables = parse_tables(text)
            boards.append({"repo": repo, "path": path, "title": title, "tables": tables,
                           "updated": last_commit(repo, path)})
            for t in tables:
                if "编号" not in t["header"]:
                    continue
                for row in t["rows"]:
                    if not plain(row.get("编号", "")):
                        continue
                    tasks.append(make_task(repo, path, title, board_id, t, row, now))
    return tasks, boards


def make_task(repo, path, title, board_id, table, row, now):
    status = row.get("状态", "")
    group = status_group(status)
    link_cell = row.get("任务文件") or row.get("任务") or ""
    href = first_link(link_cell) or first_link(row.get("编号", ""))
    file_ref = resolve(repo, path, href) if href else None
    if file_ref and not os.path.exists(os.path.join(HOME, "repos", *file_ref)):
        file_ref = None
    updated = last_commit(*file_ref) if file_ref else last_commit(repo, path)
    exec_full = row.get("执行方") or row.get("执行者") or ""
    done_at = parse_date(row.get("完成", "")) or parse_date(status)
    if group == "done" and not done_at and file_ref:
        done_at = last_commit(*file_ref)
    known = {"编号", "任务", "问题", "任务文件", "状态", "执行方", "执行者", "开始", "完成"}
    extra = [(k, v) for k, v in row.items() if k not in known and plain(v)]
    t = {
        "id": plain(row.get("编号", "")),
        "name": row.get("任务") or row.get("问题") or row.get("论文") or "",
        "status": status, "group": group,
        "board": title, "board_id": board_id, "table": re.split(r"[（(]", table["heading"])[0].strip(),
        "repo": repo, "path": path,
        "exec_full": exec_full, "exec": short_exec(exec_full),
        "who": row.get("执行者", ""), "start": row.get("开始", ""), "done": row.get("完成", ""),
        "file": file_ref, "updated": updated, "done_at": done_at, "extra": extra,
        "me_reason": None,
    }
    if group not in ("done", "void"):
        if ME in plain(row.get("执行方", "")):
            t["me_reason"] = "执行方含" + ME
        elif group == "confirm":
            t["me_reason"] = "待%s确认" % ME
        elif group == "blocked":
            log = read(*file_ref).split("执行记录")[-1] if file_ref else ""
            if ME in plain(status) or ME in log:
                t["me_reason"] = "卡住，等" + ME
        elif group == "todo" and (repo, path) in DISPATCH_BY_ME:
            t["me_reason"] = DISPATCH_BY_ME[(repo, path)]
    return t


def collect_summary(text=None):
    repo, path = SUMMARY
    text = read(repo, path) if text is None else text
    waiting = []
    m = re.search(r"\*\*待" + re.escape(ME) + r"\*\*(.*?)(?=^#{1,6}\s)", text, re.S | re.M)
    if m:
        for para in re.split(r"\n\s*\n", m.group(1).strip()):
            for item in re.split(r"^\s*[-*]\s+", para, flags=re.M):
                item = item.strip()
                if item and not plain(item).startswith("无"):
                    waiting.append(item)
    prio = []
    sec = section(text, "当前优先级")
    for ln in sec.splitlines():
        mm = re.match(r"^\s*(?:\d+\.|[-*])\s+(.*)", ln)
        if mm:
            prio.append(mm.group(1))
    dream = re.search(r"^- 最近一次复盘：(.*)$", text, re.M)
    tidy = re.search(r"^- 最近整理：(.*)$", text, re.M)
    return {"text": text, "tables": parse_tables(text), "waiting": waiting, "prio": prio,
            "dream": dream.group(1) if dream else "", "tidy": tidy.group(1) if tidy else ""}


def collect_highlight():
    if not HIGHLIGHT:
        return None
    repo, path = HIGHLIGHT["repo"], HIGHLIGHT["path"]
    sec = section(read(repo, path), HIGHLIGHT.get("section", "当前结论"))
    if not sec:
        return None
    lines = sec.splitlines()
    title = re.sub(r"^#+\s*", "", lines[0])
    paras = [p.strip() for p in re.split(r"\n\s*\n", "\n".join(lines[1:])) if p.strip()]
    return {"title": title, "body": paras[0] if paras else "", "updated": last_commit(repo, path), "repo": repo, "path": path}


# ---------- 总看板生成 ----------

HEAD_KEYS = {"更新": "updated", "下一步": "next", "卡在谁": "blocker", "截止": "deadline"}
NEXT_COLS = ("下一步", "要谁做什么")
EMPTY = ("", "无", "—", "-", "–")
PENDING_TIDY = "（待项目窗口整理状态开头）"


def abs_links(s, repo, base_path):
    """md 相对链接改成 GitHub 绝对链接（内容要搬到别的文件里用）。"""
    def sub(m):
        r = resolve(repo, base_path, m.group(2))
        return "[%s](%s)" % (m.group(1), gh_url(*r) if r else m.group(2))
    return re.sub(r"\[([^\]]*)\]\(([^)]+)\)", sub, s)


def rel_link(repo, path, from_path):
    """从 context 仓库的 from_path 指向 (repo, path) 的链接：同仓库用相对路径，跨仓库用 GitHub 链接。"""
    if repo == CONTEXT:
        return posixpath.relpath(path, posixpath.dirname(from_path))
    return gh_url(repo, path)


def cell(s):
    return re.sub(r"\s*\n\s*", " ", s or "").replace("|", "\\|").strip()


def status_head(text):
    """状态文件开头：H1 之后、第一个二级标题或 <!-- 之前，最多 20 行（空行不算）。"""
    out, started = [], False
    for ln in text.splitlines():
        if re.match(r"^#\s", ln) and not started:
            started = True
            continue
        if re.match(r"^##\s", ln) or ln.strip().startswith("<!--"):
            break
        if ln.strip():
            out.append(ln)
        if len(out) >= 20:
            break
    return "\n".join(out)


def parse_head(head):
    d = {"updated": [], "next": [], "blocker": [], "deadline": [], "status": []}
    for t in parse_tables(head):
        h = t["header"]
        for row in t["rows"]:
            name = plain(row.get(h[0], ""))
            rest = []
            for k in h[1:]:
                v = row.get(k, "").strip()
                if plain(v) in EMPTY:
                    continue
                if k in NEXT_COLS:
                    d["next"].append("%s：%s" % (name, v))
                elif k == "卡在谁":
                    d["blocker"].append("%s：%s" % (name, v))
                else:
                    rest.append(v)
            if rest:
                d["status"].append("%s：%s" % (name, "，".join(rest)))
    for ln in head.splitlines():
        if ln.strip().startswith("|"):
            continue
        body = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", ln).strip()
        m = re.match(r"^\**([^：:*\s]{1,8})\**[：:]\s*(.*?)\**$", body)
        if m and m.group(1) in HEAD_KEYS:
            v = m.group(2).strip()
            if plain(v) not in EMPTY or HEAD_KEYS[m.group(1)] == "updated":
                d[HEAD_KEYS[m.group(1)]].append(v)
        elif body and not body.startswith("<!--"):
            d["status"].append(body)
    return d


def collect_projects():
    repo, path = SOURCES
    projects = []
    for t in parse_tables(read(repo, path)):
        if "项目" not in t["header"] or "来源" not in t["header"]:
            continue
        for row in t["rows"]:
            name = row.get("项目", "").strip()
            if not plain(name):
                continue
            p = {"area": plain(row.get("分区", "")) or "其他", "name": name,
                 "deadline": row.get("截止", ""), "detail": row.get("详情", ""), "src": None, "note": ""}
            src = plain(row.get("来源", ""))
            text = ""
            if src:
                srepo, _, spath = src.partition(":")
                if srepo in REPOS and spath:
                    text = read(srepo, spath)
                if text and status_head(text):
                    p["src"] = (srepo, spath)
                else:
                    p["note"] = "来源 %s 读不到，先用手写内容" % src
            if p["src"]:
                srepo, spath = p["src"]
                h = parse_head(abs_links(status_head(text), srepo, spath))
                upd = h["updated"][0] if h["updated"] else ""
                dt = parse_date(upd)
                prefix = dt.strftime("%m-%d %H:%M") if dt and DATE_RE.search(upd).group(4) else (
                    dt.strftime("%m-%d") if dt else "")
                join = lambda xs: "；".join(x.rstrip("。；; ") for x in xs)
                p["status"] = (prefix + "：" if prefix else "") + join(h["status"])
                p["next"] = join(h["next"])
                p["blocker"] = join(h["blocker"])
                if h["deadline"] and plain(p["deadline"]) in EMPTY:
                    p["deadline"] = h["deadline"][0]
                if not plain(p["detail"]):
                    p["detail"] = "[%s](%s)" % (posixpath.basename(spath) if srepo == CONTEXT else "%s `%s`" % (srepo, spath),
                                                rel_link(srepo, spath, SUMMARY[1]))
                p["updated"] = last_commit(srepo, spath)
            else:
                p["status"] = row.get("当前状态", "").replace(PENDING_TIDY, "").strip() + PENDING_TIDY
                p["next"] = row.get("下一步", "")
                p["blocker"] = row.get("卡在谁", "")
                p["updated"] = None
            projects.append(p)
    return projects


def collect_waiting():
    repo, path = WAITING
    text = read(repo, path)
    dream = re.search(r"^- 最近一次复盘：(.*)$", text, re.M)
    items = []
    body = re.split(r"^##\s+待" + re.escape(ME) + r".*$", text, maxsplit=1, flags=re.M)
    body = re.split(r"^#{1,2}\s", body[1], maxsplit=1, flags=re.M)[0] if len(body) > 1 else ""
    for ln in body.splitlines():
        m = re.match(r"^\s*[-*]\s+(.*)", ln)
        if m:
            items.append(m.group(1).strip())
    return {"dream": dream.group(1).strip() if dream else "（%s 里没写）" % posixpath.basename(WAITING[1]), "items": items}


def collect_prio():
    text = read(*README)
    m = re.search(r"当前优先级（([^）]*)）\**[：:]\s*(.*)$", text, re.M)
    if not m:
        return "", []
    body = re.sub(r"\[[^\]]*\]\s*$", "", m.group(2)).strip()
    parts = [x.strip(" ；;。") for x in re.split(r"[①②③④⑤⑥⑦⑧⑨]", body)]
    tail = ""
    if parts and parts[-1] and "。" in m.group(2):
        last, _, tail = parts[-1].partition("。")
        parts[-1] = last
    items = [x for x in parts[1:] if x]
    if tail.strip():
        items.append(tail.strip(" 。"))
    return m.group(1), items


def collect_due(now):
    out = []
    for t in parse_tables(read(*SOURCES)):
        if "日期" in t["header"] and "事项" in t["header"]:
            for row in t["rows"]:
                d = parse_date(row.get("日期", ""))
                if d is None or d >= now - timedelta(days=1):
                    out.append((row.get("日期", ""), row.get("事项", "")))
    return sorted(out, key=lambda x: x[0])


def me_items_md(projects, tasks):
    out = []
    for p in projects:
        if ME in plain(p["blocker"]):
            out.append("**%s**（卡在：%s）：%s" % (plain(p["name"]), plain(p["blocker"]), p["next"] or "见详情"))
    for t in tasks:
        if t["me_reason"]:
            f = t["file"] or (t["repo"], t["path"])
            out.append("[%s](%s) %s（%s · %s）：%s" % (t["id"], rel_link(f[0], f[1], SUMMARY[1]), plain(t["name"]),
                                                   t["board"], t["me_reason"], plain(t["status"])))
    return out


def board_counts_md(tasks, boards, now):
    cols = [("blocked", "卡住"), ("confirm", "待%s确认" % ME), ("review", "待验收"), ("doing", "进行中"), ("todo", "待领取")]
    lines = ["| 板 | " + " | ".join(n for _, n in cols) + " | 7 天内完成 |", "|---" * (len(cols) + 2) + "|"]
    week_ago = now - timedelta(days=7)
    for b in boards:
        bid = "%s/%s" % (b["repo"], b["path"])
        bt = [t for t in tasks if t["board_id"] == bid]
        if not bt:
            continue
        name = "[%s](%s)%s" % (b["title"], rel_link(b["repo"], b["path"], SUMMARY[1]),
                               "" if b["repo"] == CONTEXT else "（%s）" % b["repo"])
        cells = []
        for g, _ in cols:
            ids = [t["id"] for t in bt if t["group"] == g]
            if not ids:
                cells.append("0")
            elif g in ("blocked", "confirm", "review", "doing") and len(ids) <= 6:
                cells.append("%d（%s）" % (len(ids), "、".join(ids)))
            else:
                cells.append(str(len(ids)))
        done = sum(1 for t in bt if t["group"] == "done" and t["done_at"] and t["done_at"] >= week_ago)
        lines.append("| %s | %s | %d |" % (cell(name), " | ".join(cells), done))
    return "\n".join(lines)


def build_summary_md(now, tasks, boards):
    projects = collect_projects()
    waiting = collect_waiting()
    prio_date, prio = collect_prio()
    srcs = [SOURCES, WAITING, README] + [p["src"] for p in projects if p["src"]] + [(b["repo"], b["path"]) for b in boards]
    latest = max((d for d in (last_commit(*x) for x in srcs) if d), default=None)
    rel = lambda x: rel_link(x[0], x[1], SUMMARY[1])
    L = ["# 总看板", "",
         "- 所有项目一页看完。开新对话时先看这一页。",
         "- **本页由脚本生成，不要手改，改了会被覆盖。** 要改哪里见 [%s](%s)：项目行改各项目状态文件开头，待%s改 [%s](%s)。" % (
             posixpath.basename(SOURCES[1]), rel(SOURCES), ME, posixpath.basename(WAITING[1]), rel(WAITING)),
         "- 来源最近一次更新：%s（%s）。%s" % (latest.strftime("%Y-%m-%d %H:%M") if latest else "未知", TZ,
                                         "网页版：%s" % SITE_URL if SITE_URL else ""),
         "", "## 复盘与待%s" % ME, "",
         "- 最近一次复盘：" + abs_links(waiting["dream"], *WAITING), "",
         "**待%s**" % ME, ""]
    L += ["- " + abs_links(x, *WAITING) for x in waiting["items"]] or ["- 无。"]
    auto = me_items_md(projects, tasks)
    L += ["", "### 另外卡在%s的（自动汇总：项目卡在谁、任务板）" % ME, ""]
    L += ["- " + x for x in auto] or ["- 无。"]
    L += ["", "## 当前优先级（%s，来自 README）" % prio_date if prio_date else "## 当前优先级", ""]
    L += ["%d. %s" % (i + 1, abs_links(x, *README)) for i, x in enumerate(prio)] or ["（README 里没找到「当前优先级」）"]
    areas = []
    for p in projects:
        if p["area"] not in areas:
            areas.append(p["area"])
    for a in areas:
        L += ["", "## " + a, "", "| 项目 | 截止 | 当前状态 | 下一步 | 卡在谁 | 详情 |", "|---|---|---|---|---|---|"]
        for p in projects:
            if p["area"] == a:
                L.append("| %s |" % " | ".join(cell(x) for x in (
                    p["name"], p["deadline"], p["status"], p["next"], p["blocker"], p["detail"])))
        notes = [p["note"] for p in projects if p["area"] == a and p["note"]]
        if notes:
            L += [""] + ["- 注意：" + n for n in notes]
    L += ["", "## 任务板", "", board_counts_md(tasks, boards, now)]
    due = collect_due(now)
    if due:
        L += ["", "## 到期提醒", "", "| 日期 | 事项 |", "|---|---|"] + ["| %s | %s |" % (cell(d), cell(x)) for d, x in due]
    return "\n".join(L) + "\n"


def publish_summary(md):
    """写进副本；内容变了就提交推送。返回警告文字或 None。"""
    repo, path = SUMMARY
    full = os.path.join(HOME, "repos", repo, path)
    old = read(repo, path)
    if old == md:
        return None
    with open(full, "w", encoding="utf-8") as f:
        f.write(md)
    if os.environ.get("BOARD_NO_PUSH"):
        return None
    try:
        git(repo, "add", "--", path)
        git(repo, *GIT_ID, "commit", "-q", "-m", "看板：自动生成总看板", "--", path)
        for attempt in range(2):
            r = subprocess.run(["git", "-C", os.path.join(HOME, "repos", repo), "push", "-q", "origin", "HEAD:main"],
                               capture_output=True, text=True)
            if r.returncode == 0:
                return None
            git(repo, "fetch", "-q", "origin")
            if subprocess.run(["git", "-C", os.path.join(HOME, "repos", repo), *GIT_ID, "rebase", "-q", "origin/HEAD"],
                              capture_output=True, text=True).returncode != 0:
                git(repo, "rebase", "--abort", check=False)
                break
        git(repo, "reset", "-q", "--hard", "origin/HEAD")
        return "总看板推送失败，下一轮重试"
    except Exception as e:
        git(repo, "reset", "-q", "--hard", "origin/HEAD", check=False)
        return "总看板推送失败：%s" % str(e)[:200]


# ---------- 渲染 ----------

def fmt_time(dt):
    return dt.astimezone(TZ).strftime("%m-%d %H:%M") if dt else ""


def badge(group, text=None):
    return '<span class="st st-%s">%s</span>' % (group, html.escape(text if text is not None else GROUP_NAME.get(group, "其他")))


def task_card(t):
    f = t["file"]
    link = gh_url(*f) if f else gh_url(t["repo"], t["path"])
    idh = '<a class="tid" href="%s" target="_blank" rel="noopener">%s</a>' % (html.escape(link), html.escape(t["id"]))
    meta = []
    if t["exec_full"]:
        meta.append("执行：" + html.escape(plain(t["exec_full"])))
    if t["who"] and plain(t["who"]) != plain(t["exec_full"]):
        meta.append("执行者：" + html.escape(plain(t["who"])))
    for k, v in t["extra"]:
        meta.append("%s：%s" % (html.escape(k), inline(v, t["repo"], t["path"])))
    times = []
    if plain(t["start"]):
        times.append("开始 " + html.escape(plain(t["start"])))
    if plain(t["done"]):
        times.append("完成 " + html.escape(plain(t["done"])))
    if t["updated"]:
        times.append("最后更新 " + fmt_time(t["updated"]))
    board = t["board"] + ("·" + t["table"] if t["table"] and t["table"] not in ("任务表",) else "")
    return (
        '<div class="card task g-%s" data-board="%s" data-group="%s" data-exec="%s">'
        '<div class="row1">%s %s<span class="board">%s</span></div>'
        '<div class="tname">%s</div>'
        '<div class="sline">%s</div>'
        '%s<div class="times">%s</div></div>'
    ) % (t["group"], html.escape(t["board_id"]), t["group"], html.escape(t["exec"]),
         idh, badge(t["group"]), html.escape(board),
         inline(t["name"], t["repo"], t["path"]),
         inline(t["status"], t["repo"], t["path"]),
         ('<div class="meta">%s</div>' % " · ".join(meta)) if meta else "",
         " · ".join(times))


def render_table(t, repo, path, status_cols=("状态",)):
    head = "".join("<th>%s</th>" % html.escape(h) for h in t["header"])
    body = []
    for row in t["rows"]:
        tds = []
        for h in t["header"]:
            v = row.get(h, "")
            cell = inline(v, repo, path)
            if h in status_cols and plain(v):
                cell = '<span class="st st-%s">%s</span>' % (status_group(v), cell)
            tds.append("<td>%s</td>" % cell)
        body.append("<tr>%s</tr>" % "".join(tds))
    return '<div class="tw"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, "".join(body))


def render(now, commits, warnings, summary, hl, tasks, boards):
    srepo, spath = SUMMARY
    week_ago = now - timedelta(days=7)
    H = []
    # 顶部
    H.append('<header><h1>%s</h1><div class="upd">数据更新：<b>%s</b>（%s）<br>%s</div>%s</header>' % (
        html.escape(TITLE), now.strftime("%Y-%m-%d %H:%M"), html.escape(str(TZ)),
        " · ".join('%s <a href="https://github.com/%s/%s/commit/%s" target="_blank" rel="noopener"><code>%s</code></a>' % (
            r, OWNER, r, c, c[:7]) for r, c in commits),
        "".join('<div class="warn">%s</div>' % html.escape(w) for w in warnings)))
    H.append('<div id="stale" class="warn" hidden>页面已超过 30 分钟没有更新，生成脚本可能停了。</div>')

    # 1. 要负责人做的事
    me = []
    for w in summary["waiting"]:
        me.append(('总看板·待' + ME, inline(w, srepo, spath), gh_url(srepo, spath)))
    for t in summary["tables"]:
        if "卡在谁" in t["header"]:
            for row in t["rows"]:
                if ME in plain(row.get("卡在谁", "")):
                    name = plain(row.get("项目", "") or next(iter(row.values()), ""))
                    txt = "<b>%s</b>：%s" % (html.escape(name), inline(row.get("下一步", ""), srepo, spath))
                    me.append(("总看板·卡在" + ME, txt, gh_url(srepo, spath)))
    for t in tasks:
        if t["me_reason"]:
            f = t["file"] or (t["repo"], t["path"])
            txt = "<b>%s</b> %s：%s" % (html.escape(t["id"]), inline(t["name"], t["repo"], t["path"]),
                                       badge(t["group"], plain(t["status"])))
            me.append(("%s·%s" % (t["board"], t["me_reason"]), txt, gh_url(*f)))
    H.append('<section><h2>要%s做的事 <span class="n">%d</span></h2>' % (html.escape(ME), len(me)))
    if me:
        H.append('<div class="list">' + "".join(
            '<div class="card me"><div class="src">%s</div><div>%s</div><a class="more" href="%s" target="_blank" rel="noopener">原文</a></div>' % (
                html.escape(src), txt, html.escape(url)) for src, txt, url in me) + "</div>")
    else:
        H.append('<p class="muted">暂时没有。</p>')
    H.append("</section>")

    # 2. 总看板
    H.append('<section><h2>全局 <a class="more" href="%s" target="_blank" rel="noopener">总看板原文</a></h2>' % html.escape(gh_url(srepo, spath)))
    if summary["prio"]:
        H.append('<div class="card"><div class="src">当前优先级</div><ol>%s</ol></div>' % "".join(
            "<li>%s</li>" % inline(p, srepo, spath) for p in summary["prio"]))
    info = []
    if summary["dream"]:
        info.append("最近一次复盘：" + inline(summary["dream"], srepo, spath))
    if summary["tidy"]:
        info.append("总看板最近整理：" + inline(summary["tidy"], srepo, spath))
    if info:
        H.append('<div class="muted small">%s</div>' % "<br>".join(info))
    for t in summary["tables"]:
        if "项目" in t["header"]:
            H.append('<h3>%s</h3><div class="list">' % html.escape(t["heading"]))
            for row in t["rows"]:
                blocker = plain(row.get("卡在谁", ""))
                chips = []
                if plain(row.get("截止", "")) not in ("", "无"):
                    chips.append('<span class="chip">截止：%s</span>' % inline(row["截止"], srepo, spath))
                if blocker:
                    chips.append('<span class="chip%s">卡在：%s</span>' % (" chip-me" if ME in blocker else "", inline(row["卡在谁"], srepo, spath)))
                parts = ['<div class="pname">%s</div>' % inline(row.get("项目", ""), srepo, spath)]
                if chips:
                    parts.append('<div class="chips">%s</div>' % "".join(chips))
                if plain(row.get("下一步", "")):
                    parts.append('<div><span class="lbl">下一步</span>%s</div>' % inline(row["下一步"], srepo, spath))
                if plain(row.get("当前状态", "")):
                    parts.append('<details><summary>当前状态</summary><div>%s</div></details>' % inline(row["当前状态"], srepo, spath))
                if plain(row.get("详情", "")):
                    parts.append('<div class="small">详情：%s</div>' % inline(row["详情"], srepo, spath))
                H.append('<div class="card proj">%s</div>' % "".join(parts))
            H.append("</div>")
        elif t["heading"].startswith("任务板"):
            continue  # 下面"各任务板"一节已经有
        elif "日期" in t["header"]:
            H.append('<h3>%s</h3><div class="card"><ul class="due">' % html.escape(t["heading"]))
            for row in t["rows"]:
                d = parse_date(row.get("日期", ""))
                soon = d is not None and now - timedelta(days=1) <= d <= now + timedelta(days=7)
                H.append('<li%s><b>%s</b> %s</li>' % (' class="soon"' if soon else "", html.escape(plain(row.get("日期", ""))),
                                                     inline(row.get("事项", " ".join(v for k, v in row.items() if k != "日期")), srepo, spath)))
            H.append("</ul></div>")
        else:
            H.append("<h3>%s</h3>%s" % (html.escape(t["heading"]), render_table(t, srepo, spath)))
    if hl:
        prepo, ppath = hl["repo"], hl["path"]
        H.append('<h3>%s <span class="muted small">%s</span></h3><div class="card"><div class="pname">%s</div><div>%s</div><a class="more" href="%s" target="_blank" rel="noopener">%s</a></div>' % (
            html.escape(HIGHLIGHT.get("label", HIGHLIGHT.get("section", "当前结论"))), fmt_time(hl["updated"]), inline(hl["title"], prepo, ppath), inline(hl["body"], prepo, ppath), html.escape(gh_url(prepo, ppath)), html.escape(ppath)))
    H.append("</section>")

    # 3. 任务汇总
    board_opts = []
    for b in boards:
        n = sum(1 for t in tasks if t["board_id"] == "%s/%s" % (b["repo"], b["path"]))
        if n:
            board_opts.append(('%s/%s' % (b["repo"], b["path"]), "%s（%s）" % (b["title"], b["repo"])))
    execs = sorted({t["exec"] for t in tasks})
    H.append('<section><h2>各任务板</h2>')
    H.append('<div class="filters"><select id="f-board"><option value="">全部板</option>%s</select>'
             '<select id="f-group"><option value="">全部状态</option>%s</select>'
             '<select id="f-exec"><option value="">全部执行方</option>%s</select></div>' % (
                 "".join('<option value="%s">%s</option>' % (html.escape(v), html.escape(n)) for v, n in board_opts),
                 "".join('<option value="%s">%s</option>' % (k, n) for k, n, _ in STATUS_GROUPS if k != "void"),
                 "".join('<option value="%s">%s</option>' % (html.escape(e), html.escape(e)) for e in execs)))
    order = ["blocked", "confirm", "doing", "review", "todo", "other", "done"]
    names = dict(GROUP_NAME, other="其他状态", done="最近 7 天完成")
    for g in order:
        items = [t for t in tasks if t["group"] == g]
        if g == "done":
            items = [t for t in items if t["done_at"] and t["done_at"] >= week_ago]
            items.sort(key=lambda t: t["done_at"], reverse=True)
        else:
            items.sort(key=lambda t: t["updated"] or datetime.min.replace(tzinfo=TZ), reverse=True)
        if not items and g in ("other", "confirm"):
            continue
        open_attr = "" if g == "done" else " open"
        H.append('<details class="grp" data-g="%s"%s><summary>%s <span class="n">%d</span></summary><div class="list">%s</div></details>' % (
            g, open_attr, badge(g, names[g]), len(items),
            "".join(task_card(t) for t in items) or '<p class="muted">无</p>'))
    H.append("</section>")

    # 4. 各板全表（原样，识别不了的列也照显示）
    H.append('<section><h2>各板全表</h2>')
    for b in boards:
        if not b["tables"]:
            continue
        H.append('<details class="grp"><summary>%s <span class="muted small">%s · 更新 %s</span></summary>' % (
            html.escape(b["title"]), html.escape(b["repo"] + "/" + b["path"]), fmt_time(b["updated"])))
        H.append('<p><a class="more" href="%s" target="_blank" rel="noopener">GitHub 原文</a></p>' % html.escape(gh_url(b["repo"], b["path"])))
        for t in b["tables"]:
            H.append("<h4>%s</h4>%s" % (html.escape(t["heading"]), render_table(t, b["repo"], b["path"])))
        H.append("</details>")
    H.append("</section>")
    H.append('<footer>只读看板，改任务请走仓库。生成脚本：agent-harness <code>harness/board/</code>。</footer>')

    return TEMPLATE.replace("{{TITLE}}", html.escape(TITLE)).replace("{{BODY}}", "\n".join(H)).replace("{{GEN_TS}}", str(int(now.timestamp())))


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{{TITLE}}</title>
<style>
:root{--bg:#f5f6f8;--fg:#1d2128;--card:#fff;--muted:#6b7280;--line:#e3e6ea;--link:#2563eb;
--red:#dc2626;--blue:#2563eb;--amber:#d97706;--gray:#6b7280;--green:#16a34a;--purple:#7c3aed;--orange:#ea580c}
@media (prefers-color-scheme:dark){:root{--bg:#111318;--fg:#e6e8eb;--card:#1b1e25;--muted:#9aa1ab;--line:#2b2f38;--link:#7aa7ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif;
padding:12px max(12px,env(safe-area-inset-left)) 40px;max-width:1100px;margin:0 auto}
a{color:var(--link);text-decoration:none}
h1{font-size:22px;margin:4px 0}
h2{font-size:18px;margin:26px 0 10px;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
h3{font-size:15px;margin:18px 0 8px;color:var(--muted)}
h4{font-size:14px;margin:14px 0 6px}
code{font:12px ui-monospace,Menlo,monospace;background:rgba(127,127,127,.12);padding:1px 4px;border-radius:4px}
.upd{font-size:13px;color:var(--muted)}
.warn{background:#fee2e2;color:#991b1b;padding:8px 10px;border-radius:8px;margin:8px 0;font-size:13px}
.list{display:grid;gap:8px;grid-template-columns:repeat(auto-fill,minmax(320px,1fr))}
@media (max-width:700px){.list{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font-size:14px;word-break:break-word}
.card.me{border-left:4px solid var(--purple)}
.card.task{border-left:4px solid var(--gray)}
.g-blocked{border-left-color:var(--red)!important}.g-doing{border-left-color:var(--blue)!important}
.g-review{border-left-color:var(--amber)!important}.g-done{border-left-color:var(--green)!important}
.g-confirm{border-left-color:var(--purple)!important}
.src{font-size:12px;color:var(--muted);margin-bottom:2px}
.row1{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.tid{font-weight:600}
.board{margin-left:auto;font-size:12px;color:var(--muted)}
.tname{margin:4px 0 2px;font-weight:500}
.sline,.meta,.times{font-size:12.5px;color:var(--muted)}
.st{display:inline-block;font-size:12px;padding:0 7px;border-radius:999px;color:#fff;background:var(--gray);white-space:nowrap}
td .st{white-space:normal}
.st-blocked{background:var(--red)}.st-doing{background:var(--blue)}.st-review{background:var(--amber)}
.st-done{background:var(--green)}.st-confirm{background:var(--purple)}.st-void{background:#9ca3af;text-decoration:line-through}
.st-todo{background:var(--gray)}.st-other{background:#64748b}
.n{font-size:12px;background:rgba(127,127,127,.18);border-radius:999px;padding:0 8px;font-weight:400}
.muted{color:var(--muted)}.small{font-size:12.5px}
.more{font-size:12.5px;font-weight:400}
.pname{font-weight:600;margin-bottom:4px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:4px}
.chip{font-size:12px;border:1px solid var(--line);border-radius:6px;padding:0 6px}
.chip-me{border-color:var(--purple);color:var(--purple)}
.lbl{font-size:12px;color:var(--muted);margin-right:6px}
details summary{cursor:pointer;color:var(--muted);font-size:13px}
details.grp{margin:10px 0}
details.grp>summary{font-size:15px;color:var(--fg);padding:6px 0}
ol,ul{margin:4px 0;padding-left:22px}
ul.due li.soon{color:var(--red)}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px}
.filters select{font-size:14px;padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg);max-width:100%}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;font-size:13px;min-width:600px;background:var(--card)}
th,td{border:1px solid var(--line);padding:5px 7px;vertical-align:top;text-align:left}
th{background:rgba(127,127,127,.08);white-space:nowrap}
footer{margin-top:30px;font-size:12px;color:var(--muted)}
.hide{display:none}
</style></head><body>
{{BODY}}
<script>
(function(){
  var gen={{GEN_TS}};
  if(Date.now()/1000-gen>1800){document.getElementById('stale').hidden=false;}
  var ids=['f-board','f-group','f-exec'],key='harness-board-filter';
  var saved={};try{saved=JSON.parse(localStorage.getItem(key)||'{}')}catch(e){}
  ids.forEach(function(id){var el=document.getElementById(id);if(saved[id]!==undefined){el.value=saved[id];if(el.value!==saved[id])el.value='';}el.addEventListener('change',apply);});
  function apply(){
    var b=document.getElementById('f-board').value,g=document.getElementById('f-group').value,x=document.getElementById('f-exec').value,s={};
    ids.forEach(function(id){s[id]=document.getElementById(id).value});
    try{localStorage.setItem(key,JSON.stringify(s))}catch(e){}
    document.querySelectorAll('details.grp[data-g]').forEach(function(d){
      var shown=0;
      d.querySelectorAll('.card.task').forEach(function(c){
        var ok=(!b||c.dataset.board===b)&&(!x||c.dataset.exec===x);
        c.classList.toggle('hide',!ok);if(ok)shown++;
      });
      d.classList.toggle('hide',!!g&&d.dataset.g!==g);
      var n=d.querySelector('summary .n');if(n)n.textContent=shown;
      if(g&&d.dataset.g===g)d.open=true;
    });
  }
  apply();
  // 页面开着时，每 5 分钟检查一次是否有新版本
  setInterval(function(){fetch(location.href,{cache:'no-store'}).then(function(r){return r.text()}).then(function(t){
    var m=t.match(/var gen=(\d+);/);if(m&&+m[1]>gen)location.reload();}).catch(function(){});},300000);
})();
</script>
</body></html>
"""


def main():
    now = datetime.now(TZ)
    warnings = [w for w in (refresh(r) for r in REPOS) if w]
    commits = [(r, git(r, "rev-parse", "HEAD", check=False).strip() or "unknown") for r in REPOS]
    tasks, boards = collect_boards(now)
    try:
        md = build_summary_md(now, tasks, boards)
        w = publish_summary(md)
    except Exception as e:  # 生成总看板出错不影响网页
        md, w = None, "总看板生成失败：%s" % str(e)[:200]
    if w:
        warnings.append(w)
    commits = [(r, git(r, "rev-parse", "HEAD", check=False).strip() or "unknown") for r in REPOS]
    if "--no-html" in sys.argv or not CFG.get("html", True):
        print("%s 总看板完成：%d 个任务，%d 块板%s" % (now.strftime("%F %T"), len(tasks), len(boards),
                                           "；警告：" + "；".join(warnings) if warnings else ""))
        return
    page = render(now, commits, warnings, collect_summary(md), collect_highlight(), tasks, boards)
    site = os.path.join(HOME, "site")
    os.makedirs(site, exist_ok=True)
    tmp = os.path.join(site, ".index.html.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(tmp, os.path.join(site, "index.html"))
    with open(os.path.join(site, "status.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": now.isoformat(), "commits": dict(commits), "warnings": warnings,
                   "tasks": len(tasks), "boards": len(boards)}, f, ensure_ascii=False)
    print("%s 生成完成：%d 个任务，%d 块板%s" % (now.strftime("%F %T"), len(tasks), len(boards),
                                       "；警告：" + "；".join(warnings) if warnings else ""))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("生成失败：%s" % e, file=sys.stderr)
        raise
