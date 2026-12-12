#!/bin/bash
# 卸载自动领活（macOS）。加 --purge 连 $AGENT_HOME 和日志一起删（在跑的任务进程不会被杀：先 touch PAUSE 或 poll.py --stop）。
L=com.example.harness.poll
B="${AGENT_HOME:-$HOME/agent-harness}"
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$L.plist"
if [ "${1:-}" = "--purge" ]; then
  rm -r -f "$B" "$HOME/Library/Logs/agent-harness"
fi
echo "已卸载。"
