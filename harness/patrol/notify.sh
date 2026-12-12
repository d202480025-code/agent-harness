#!/bin/bash
# 通用通知适配器：notify.sh <标题> [正文]；不给正文时从 stdin 读。
# 按顺序选通道（都从环境变量读，脚本里不留任何 ID 或地址）：
#   HARNESS_NOTIFY_CMD      一条命令，标题作第 1 个参数，正文走 stdin（接 IM 机器人、邮件、ntfy 等都行）
#   HARNESS_NOTIFY_WEBHOOK  一个 URL，POST JSON {"title": ..., "text": ...}
#   都没设：打印到 stderr，退出码 0（不让通知失败拖垮主流程）
title="${1:-harness}"
if [ $# -ge 2 ]; then body="$2"; else body="$(cat)"; fi
if [ -n "${HARNESS_NOTIFY_CMD:-}" ]; then
  printf '%s\n' "$body" | bash -c "$HARNESS_NOTIFY_CMD \"\$@\"" _ "$title"
elif [ -n "${HARNESS_NOTIFY_WEBHOOK:-}" ]; then
  python3 - "$title" "$body" <<'PY'
import json, os, sys, urllib.request
req = urllib.request.Request(os.environ["HARNESS_NOTIFY_WEBHOOK"],
                             json.dumps({"title": sys.argv[1], "text": sys.argv[2]}, ensure_ascii=False).encode(),
                             {"Content-Type": "application/json; charset=utf-8"})
urllib.request.urlopen(req, timeout=20).read()
PY
else
  printf '[notify] %s: %s\n' "$title" "$body" >&2
fi
