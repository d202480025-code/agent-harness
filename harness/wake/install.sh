#!/bin/bash
# 安装叫醒器：复制 wake.py 到 $AGENT_HOME/bin/，生成 launchd 项 com.example.harness.wake（每 600 秒）。可重复运行。
# 撤销：bash install.sh --undo（运行目录和日志保留）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
AH="${AGENT_HOME:-$HOME/agent-harness}"; LA="$HOME/Library/LaunchAgents"; L=com.example.harness.wake
if [ "${1:-}" = "--undo" ]; then
  launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
  rm -f "$LA/$L.plist"; echo "已卸载 $L"; exit 0
fi
[ -f "$AH/wake/config.json" ] || { echo "先把 examples/config/wake.example.json 复制成 $AH/wake/config.json 并改好"; exit 1; }
mkdir -p "$AH/bin" "$AH/logs" "$LA"
install -m 755 "$HERE/wake.py" "$AH/bin/wake.py"
sed -e "s#__AGENT_HOME__#$AH#g" -e "s#__HOME__#$HOME#g" "$HERE/$L.plist" > "$LA/$L.plist"
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
echo "已安装 $L。先试：python3 $AH/bin/wake.py --dry"
if [ -f "$AH/bin/breaker.py" ] && [ -f "$HERE/../breaker/install.sh" ]; then
  bash "$HERE/../breaker/install.sh" wake
fi
