#!/bin/bash
# 安装巡检定时任务。可重复运行。
#   macOS：装 launchd 项 com.example.harness.patrol
#   Linux：往当前用户 crontab 加一行（带标记 # harness-patrol）
# 撤销见 README.md「停止」。
set -euo pipefail
AGENT_HOME="${AGENT_HOME:-$HOME/agent-harness}"
HERE="$(cd "$(dirname "$0")" && pwd)"
B="$AGENT_HOME/patrol"; mkdir -p "$B" "$AGENT_HOME/logs/patrol"
[ -f "$B/config.json" ] || { echo "先把 examples/config/patrol.example.json 复制到 $B/config.json 并按本机改好"; exit 1; }
chmod +x "$HERE/patrol.sh" "$HERE/notify.sh"
if [ "$(uname)" = Darwin ]; then
  L=com.example.harness.patrol; LA="$HOME/Library/LaunchAgents"; mkdir -p "$LA"
  sed -e "s#__HOME__#$HOME#g" -e "s#__HERE__#$HERE#g" "$HERE/$L.plist" > "$LA/$L.plist"
  launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
  echo "已安装 ${L}。"
else
  ( crontab -l 2>/dev/null | grep -v '# harness-patrol'
    echo "15 * * * * AGENT_HOME=$AGENT_HOME /bin/bash $HERE/patrol.sh >> $AGENT_HOME/logs/patrol/cron.log 2>&1 # harness-patrol" ) | crontab -
  echo "已加入 crontab（每小时第 15 分钟）。"
fi
echo "暂停：touch $B/PAUSE；日志：$AGENT_HOME/logs/patrol/"
