#!/bin/bash
# 卸载看板：停掉并删除定时项；加 --purge 时连仓库副本、网页和日志一起删。
AGENT_HOME="${AGENT_HOME:-$HOME/agent-harness}"
if [ "$(uname)" = Darwin ]; then
  for n in build serve; do
    L="com.example.harness.board-$n"
    launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
    rm -f "$HOME/Library/LaunchAgents/$L.plist"
  done
else
  crontab -l 2>/dev/null | grep -v '# harness-board' | crontab -
fi
if [ "${1:-}" = "--purge" ]; then
  rm -rf "$AGENT_HOME/board/repos" "$AGENT_HOME/board/site" "$AGENT_HOME/logs/board"
fi
echo "已卸载。"
