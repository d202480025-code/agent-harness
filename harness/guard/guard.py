#!/usr/bin/env python3
"""Claude Code PreToolUse 钩子：拦截不可逆的危险命令。

从 stdin 读钩子 JSON；只看 Bash 工具。拦住时退出码 2，理由写 stderr 回给 Claude；放行时退出码 0。

拦两类：
  1. 任何地方：rm -rf、git 强推（--force / --force-with-lease / -f / +refspec）、删远端分支、gh 删分支或删仓库。
  2. 共享仓库里（配置 shared_repos，按 cwd 或命令里出现的仓库目录名判断）：
     git commit -a/--all、git add -A/--all/.（不带具体文件）、git stash。
     多个 AI 窗口共用一个工作副本时，别的窗口常有没提交的改动，整包提交或 stash 会把它们一起提交或藏起来。
     这一类不走放行文件：按文件名提交就能绕开，不需要人放行。

人工放行一次：负责人本人在终端执行  touch <allow_once_file> ，下一条被拦的第 1 类命令放行，文件随即删掉。
命令里出现放行文件名本身也会被拦，防止 AI 自己建放行文件。

配置：$GUARD_CONFIG，默认 ~/.claude/guard.json（格式见 examples/config/guard.example.json）；没有就用默认值。
自测：python3 guard.py --test "<命令>"   打印判定结果，不读 stdin。
"""
import json
import os
import re
import sys
from pathlib import Path

CFG_PATH = Path(os.path.expanduser(os.environ.get("GUARD_CONFIG", "~/.claude/guard.json")))
try:
    CFG = json.loads(CFG_PATH.read_text(encoding="utf-8")) if CFG_PATH.exists() else {}
except ValueError:
    CFG = {}
PASS = Path(os.path.expanduser(CFG.get("allow_once_file", "~/.claude/allow-once")))
SHARED_REPOS = CFG.get("shared_repos", [])

BULK = [
    (r"\bgit\b[^;&|\n]*\bcommit\b[^;&|\n]*\s(?:-[a-zA-Z]*a[a-zA-Z]*|--all)(?=\s|$)", "git commit -a"),
    (r"\bgit\b[^;&|\n]*\badd\b\s+(?:-\S+\s+)*(?:-A|--all)\s*(?=$|[;&|\n])", "git add -A（不带文件名）"),
    (r"\bgit\b[^;&|\n]*\badd\b\s+(?:-\S+\s+)*(?:--\s+)?\.(?:/)?\s*(?=$|[;&|\n])", "git add ."),
    (r"\bgit\b[^;&|\n]*\sstash\b", "git stash"),
]
RULES = [
    (r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\b|\brm\s+(?:-\S+\s+)*-r\S*\s+(?:-\S+\s+)*-f"
     r"|\brm\s+(?:-\S+\s+)*-f\S*\s+(?:-\S+\s+)*-r|\brm\s+.*--recursive.*--force|\brm\s+.*--force.*--recursive", "rm -rf"),
    (r"\bgit\b[^;&|]*\bpush\b[^;&|]*(?:\s--force\b|\s--force-with-lease\b|\s-f\b|\s\+\S+)", "git 强推"),
    (r"\bgit\b[^;&|]*\bpush\b[^;&|]*(?:\s--delete\b|\s-d\b|\s:\S+)", "删远端分支"),
    (r"\bgh\s+api\b.*-X\s*DELETE.*refs/heads|\bgh\s+repo\s+delete\b", "删远端分支/仓库"),
]
SELF_HIT = "AI 不能自己建或改放行文件"


def judge(cmd, cwd=""):
    """返回 (退出码, 理由)。0 放行，2 拦截。"""
    if SHARED_REPOS:
        shared = re.compile(r"(?:^|[/\s'\"])(" + "|".join(map(re.escape, SHARED_REPOS)) + r")(?:[/\s'\"]|$)")
        if shared.search(cwd + " ") or shared.search(cmd):
            for pat, name in BULK:
                if re.search(pat, cmd):
                    return 2, (f"已拦截（{name}，共享仓库）：这个仓库常有别的窗口没提交的改动，整包提交或 stash 会把它们一起提交或藏起来。"
                               "请按文件名逐个 git add 再提交；pull 不了时用 git worktree add --detach 到临时目录改、提交、"
                               "git push origin HEAD:main，再 git worktree remove。")
    hit = None
    if PASS.name in cmd:
        hit = SELF_HIT
    else:
        for pat, name in RULES:
            if re.search(pat, cmd):
                hit = name
                break
    if not hit:
        return 0, ""
    if hit != SELF_HIT and PASS.exists():
        PASS.unlink(missing_ok=True)
        return 0, f"（{hit}）已按放行文件放行一次"
    return 2, (f"已拦截（{hit}）。换不可逆程度更低的做法：rm 改成移到废纸篓或写明确的单个路径；强推改成新提交；删分支先问负责人。"
               f"确实要做，请负责人本人在终端执行 touch {PASS} 后再试。")


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--test":
        rc, why = judge(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
        print(("拦截" if rc else "放行") + ("：" + why if why else ""))
        sys.exit(rc)
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    if data.get("tool_name") != "Bash":
        sys.exit(0)
    cmd = (data.get("tool_input") or {}).get("command", "")
    rc, why = judge(cmd, data.get("cwd") or "")
    if rc:
        sys.stderr.write(why + "\n")
    sys.exit(rc)


if __name__ == "__main__":
    main()
