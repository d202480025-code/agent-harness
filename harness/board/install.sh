#!/bin/bash
# 安装看板：克隆各仓库的只读副本，装定时生成（每 10 分钟）和可选的网页服务。可重复运行。
#   bash install.sh            生成 + 网页服务
#   bash install.sh --no-serve 只定时生成总看板
# macOS 用 launchd；Linux 往 crontab 加带标记 # harness-board 的行（网页服务请自行用 systemd 常驻 serve.py）。
set -euo pipefail
AGENT_HOME="${AGENT_HOME:-$HOME/agent-harness}"; HERE="$(cd "$(dirname "$0")" && pwd)"
CFG="${BOARD_CONFIG:-$AGENT_HOME/board/config.json}"
[ -f "$CFG" ] || { echo "先把 examples/config/board.example.json 复制到 $CFG 并改好"; exit 1; }
B="$(python3 -c 'import json,os,sys; c=json.load(open(sys.argv[1])); print(os.path.expanduser(c.get("home", sys.argv[2])))' "$CFG" "$AGENT_HOME/board")"
ORG="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("github_owner","your-org"))' "$CFG")"
REPOS="$(python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); print(" ".join(c.get("repos",[c.get("context_repo","context")])))' "$CFG")"
mkdir -p "$B/repos" "$B/site" "$AGENT_HOME/logs/board"
for r in $REPOS; do
  [ -d "$B/repos/$r/.git" ] || git clone -q "https://github.com/$ORG/$r.git" "$B/repos/$r"
  git -C "$B/repos/$r" fetch -q origin && git -C "$B/repos/$r" reset -q --hard origin/HEAD
done
JOBS="build"; [ "${1:-}" = "--no-serve" ] || JOBS="build serve"
if [ "$(uname)" = Darwin ]; then
  LA="$HOME/Library/LaunchAgents"; mkdir -p "$LA"
  for n in $JOBS; do
    L="com.example.harness.board-$n"
    sed -e "s#__HOME__#$HOME#g" -e "s#__HERE__#$HERE#g" "$HERE/$L.plist" > "$LA/$L.plist"
    launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
    launchctl bootstrap "gui/$(id -u)" "$LA/$L.plist"
  done
else
  ( crontab -l 2>/dev/null | grep -v '# harness-board'
    echo "*/10 * * * * AGENT_HOME=$AGENT_HOME /usr/bin/env python3 $HERE/build.py >> $AGENT_HOME/logs/board/build.log 2>&1 # harness-board" ) | crontab -
  case "$JOBS" in *serve*) echo "Linux 上网页服务请用 systemd 用户服务常驻：python3 $HERE/serve.py";; esac
fi
echo "已安装：$JOBS"
