#!/bin/bash
# 给按时间跑的 launchd 任务套上熔断：在原 ProgramArguments 前插入 `python3 breaker.py <任务名> --`。
# 任务名对应 ~/Library/LaunchAgents/com.example.harness.<任务名>.plist。可重复执行：已经套过的跳过。
# 常驻进程（隧道、代理、网页服务）没有"一轮"的概念，不要套。
# 用法：bash install.sh [任务名...]        不给任务名就读 $AGENT_HOME/breaker/config.json 里的 jobs
#       bash install.sh --undo [任务名...]  撤销
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
AH="${AGENT_HOME:-$HOME/agent-harness}"
BIN="$AH/bin/breaker.py"
PREFIX="${HARNESS_LABEL_PREFIX:-com.example.harness}"
UNDO=""; [ "${1:-}" = "--undo" ] && { UNDO=1; shift; }
mkdir -p "$AH/bin"
install -m 755 "$HERE/breaker.py" "$BIN"
JOBS="$*"
if [ -z "$JOBS" ] && [ -f "$AH/breaker/config.json" ]; then
  JOBS="$(/usr/bin/python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1])).get("jobs", [])))' "$AH/breaker/config.json")"
fi
[ -n "$JOBS" ] || { echo "没有要套的任务：给任务名参数，或在 breaker.json 里写 jobs"; exit 1; }
for j in $JOBS; do
  P="$HOME/Library/LaunchAgents/$PREFIX.$j.plist"
  [ -f "$P" ] || { echo "跳过 $j：没有 $P"; continue; }
  A1="$(plutil -extract ProgramArguments.1 raw -o - "$P" 2>/dev/null || true)"
  if [ -n "$UNDO" ]; then
    [ "$A1" = "$BIN" ] || { echo "$j 没套，跳过"; continue; }
    for _ in 1 2 3 4; do plutil -remove ProgramArguments.0 "$P"; done
  else
    [ "$A1" = "$BIN" ] && { echo "$j 已套过"; continue; }
    plutil -insert ProgramArguments.0 -string "--" "$P"
    plutil -insert ProgramArguments.0 -string "$j" "$P"
    plutil -insert ProgramArguments.0 -string "$BIN" "$P"
    plutil -insert ProgramArguments.0 -string /usr/bin/python3 "$P"
  fi
  launchctl bootout "gui/$(id -u)/$PREFIX.$j" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$P"
  echo "$j：$(plutil -extract ProgramArguments json -o - "$P")"
done
