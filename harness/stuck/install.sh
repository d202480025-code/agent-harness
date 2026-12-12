#!/bin/bash
# 安装卡住答复：复制 stuck.py 到 $AGENT_HOME/bin/，建运行目录，装 launchd 项 com.example.harness.stuck（每 1800 秒）。可重复运行。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
AH="${AGENT_HOME:-$HOME/agent-harness}"; LA="$HOME/Library/LaunchAgents"; L=com.example.harness.stuck
[ -f "$AH/stuck/config.json" ] || { echo "先把 examples/config/stuck.example.json 复制成 $AH/stuck/config.json 并改好"; exit 1; }
mkdir -p "$AH/bin" "$AH/stuck/repos" "$AH/stuck/work" "$AH/logs/stuck" "$LA"
install -m 755 "$HERE/stuck.py" "$AH/bin/stuck.py"
sed -e "s#__AGENT_HOME__#$AH#g" -e "s#__HOME__#$HOME#g" "$HERE/$L.plist" > "$LA/$L.plist"
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
echo "已安装 ${L}。暂停：touch $AH/stuck/PAUSE；日志：$AH/logs/stuck/"
# 重装 plist 会覆盖熔断包装；装过熔断器就重新套上
if [ -f "$AH/bin/breaker.py" ] && [ -f "$HERE/../breaker/install.sh" ]; then
  bash "$HERE/../breaker/install.sh" stuck
fi
