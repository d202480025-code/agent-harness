#!/bin/bash
# 安装记账员：复制 ledger.py 到 $AGENT_HOME/bin/，装 launchd 项 com.example.harness.ledger（每小时第 17 分）。可重复运行。
# 撤销：bash install.sh --undo（运行目录和日志保留）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
AH="${AGENT_HOME:-$HOME/agent-harness}"; LA="$HOME/Library/LaunchAgents"; L=com.example.harness.ledger
if [ "${1:-}" = "--undo" ]; then
  launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
  rm -f "$LA/$L.plist"; echo "已卸载 $L"; exit 0
fi
[ -f "$AH/ledger/config.json" ] || { echo "先把 examples/config/ledger.example.json 复制成 $AH/ledger/config.json 并改好"; exit 1; }
mkdir -p "$AH/bin" "$AH/logs" "$LA"
install -m 755 "$HERE/ledger.py" "$AH/bin/ledger.py"
sed -e "s#__AGENT_HOME__#$AH#g" -e "s#__HOME__#$HOME#g" "$HERE/$L.plist" > "$LA/$L.plist"
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
echo "已安装 $L。先试：python3 $AH/bin/ledger.py --dry"
if [ -f "$AH/bin/breaker.py" ] && [ -f "$HERE/../breaker/install.sh" ]; then
  bash "$HERE/../breaker/install.sh" ledger
fi
