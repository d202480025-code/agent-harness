#!/bin/bash
# 卸掉 launchd 项 com.example.harness.stuck。运行目录 $AGENT_HOME/stuck 和日志保留，要删自己删。
L=com.example.harness.stuck
launchctl bootout "gui/$(id -u)/$L" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$L.plist"
echo "已卸载 ${L}。"
