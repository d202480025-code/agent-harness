#!/bin/bash
# 安装自动领活（macOS launchd，每 300 秒跑一次）。建 $AGENT_HOME、放示例配置（已有就不覆盖）、装 launchd 项。可重复运行。
set -euo pipefail
B="${AGENT_HOME:-$HOME/agent-harness}"; LA="$HOME/Library/LaunchAgents"; HERE="$(cd "$(dirname "$0")" && pwd)"
L=com.example.harness.poll
mkdir -p "$B/repos" "$B/work" "$B/running" "$HOME/Library/Logs/agent-harness" "$LA"
if [ ! -f "$B/config.json" ]; then
  cp "$HERE/../../examples/config/poll.example.json" "$B/config.json"
  echo "已放示例配置 $B/config.json，请先改好 machine、github_owner、scan_repos 等再等下一轮。"
fi
sed -e "s#__HOME__#$HOME#g" -e "s#__POLL__#$HERE/poll.py#g" -e "s#__AGENT_HOME__#$B#g" "$HERE/$L.plist" > "$LA/$L.plist"
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
echo "已安装。暂停：touch $B/PAUSE；日志：$HOME/Library/Logs/agent-harness/ 和 config.json 里的 logdir"
