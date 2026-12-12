#!/bin/bash
# 巡检：先用 check.py 纯脚本查，有异常才起一次无头 Claude。
# 同一组异常不重复叫模型；平安无事时只在每天最后一轮由 summary.py 写一页巡检小结并推送。
# 注意：launchd 下变量名后紧跟中文字节会被当成变量名的一部分，set -u 直接退出，所以变量后接中文一律写 ${X}。
set -u
AGENT_HOME="${AGENT_HOME:-$HOME/agent-harness}"
B="$AGENT_HOME/patrol"; L="${PATROL_LOG_DIR:-$AGENT_HOME/logs/patrol}"; mkdir -p "$B/work" "$L"
CFG="${PATROL_CONFIG:-$B/config.json}"
HERE="$(cd "$(dirname "$0")" && pwd)"
NF="$HERE/notify.sh"
# 通知通道的环境变量（HARNESS_NOTIFY_CMD / HARNESS_NOTIFY_WEBHOOK）可放在这个文件里，权限设 600
[ -f "$AGENT_HOME/notify.env" ] && . "$AGENT_HOME/notify.env"
[ -e "$B/PAUSE" ] || [ -e "$AGENT_HOME/PAUSE" ] && { echo "$(date '+%F %T') 暂停中" >> "$L/patrol.log"; exit 0; }

cfg() { python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); v=c.get(sys.argv[2], sys.argv[3] if len(sys.argv)>3 else ""); print(" ".join(v) if isinstance(v,list) else v)' "$CFG" "$@"; }
OWNER_ORG="$(cfg github_owner your-org)"
REPOS="$(cfg repos context)"
CONTEXT="$(cfg context_repo context)"
REPORT="$(cfg report_path 状态/巡检.md)"
SUMMARY_HOUR="$(cfg summary_hour 07)"
export TZ="$(cfg timezone UTC)"
MODEL="$(cfg model opus)"; EFFORT="$(cfg effort medium)"
HOSTS="$(python3 -c 'import json,sys; print(" ".join(m["host"] for m in json.load(open(sys.argv[1])).get("machines",[]) if m.get("host")))' "$CFG")"
# 巡检可以用单独的 Claude 账号目录（不占主账号额度）；没设就用默认登录
[ -n "${PATROL_CLAUDE_CONFIG_DIR:-}" ] && export CLAUDE_CONFIG_DIR="$PATROL_CLAUDE_CONFIG_DIR"

W="$B/work/p-$(date +%Y%m%d-%H%M%S)"; mkdir -p "$W"; cd "$W"
for r in $REPOS; do
  git clone -q "https://github.com/${OWNER_ORG}/${r}.git" "$r" || { echo "$(date '+%F %T') 克隆 $r 失败" | tee -a "$L/patrol.log"; exit 1; }
done
CHK="$W/check.json"
python3 "$HERE/check.py" "$W" "$CFG" > "$CHK" || { echo "$(date '+%F %T') check.py 出错" | tee -a "$L/patrol.log"; exit 1; }
N=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["anoms"]))' "$CHK")
KEY=$(python3 -c 'import json,sys,hashlib; print(hashlib.sha1("\n".join(sorted(json.load(open(sys.argv[1]))["anoms"])).encode()).hexdigest()[:12])' "$CHK")
LASTRUN=0; [ "$(date +%H)" = "$SUMMARY_HOUR" ] && LASTRUN=1
RC=0; CALLED=0
if [ "$N" -gt 0 ] && [ "$KEY" != "$(cat "$B/last-anom" 2>/dev/null)" ]; then
  CALLED=1
  LOG="$L/claude-$(date +%Y%m%d-%H%M%S).log"
  echo "$(date '+%F %T') 有 $N 项异常（${KEY}），叫模型，日志 $LOG" >> "$L/patrol.log"
  # 模型只拿只读类命令和对各机的 ssh；写只限本轮克隆
  A=(Read Glob Grep "Edit(/$W/**)" "Bash(git *)" "Bash(cd *)" "Bash(launchctl list*)" "Bash(systemctl --user status*)"
     "Bash(ls *)" "Bash(cat *)" "Bash(head *)" "Bash(tail *)" "Bash(grep *)" "Bash(date*)" "Bash(TZ=*)" "Bash(wc *)" "Bash(find *)")
  for h in $HOSTS; do A+=("Bash(ssh $h *)"); done
  ask() { perl -e 'alarm 3000; exec @ARGV' claude -p "$(cat "$HERE/prompt.md"; echo; echo '## 脚本这一轮查到的（check.json）'; cat "$CHK")" \
    --model "$MODEL" --effort "$EFFORT" --add-dir "$W" --allowedTools "${A[@]}" --output-format text < /dev/null > "$LOG" 2>&1; }
  ask; RC=$?
  # 兜底：单独账号报额度用完时，当场改用默认账号重跑一次（默认账号要 unset，不能设成 ~/.claude）
  if [ $RC -ne 0 ] && [ -n "${PATROL_CLAUDE_CONFIG_DIR:-}" ] && [ "$(cfg fallback_default_account true | tr A-Z a-z)" = true ] \
     && grep -Eiq 'hit your .{0,20}limit|usage.?limit|rate.?limit|Too Many Requests' "$LOG"; then
    mv "$LOG" "${LOG%.log}-account2.log"
    echo "$(date '+%F %T') 巡检账号额度不足，改用默认账号重跑一次" | tee -a "$L/patrol.log"
    ( unset CLAUDE_CONFIG_DIR; ask ); RC=$?
    echo "$(date '+%F %T') 默认账号重跑结束，退出码 $RC" | tee -a "$L/patrol.log"
  fi
  echo "$(date '+%F %T') 模型结束，退出码 $RC" >> "$L/patrol.log"
  [ $RC -ne 0 ] && tail -3 "$LOG" | sed "s/^/$(date '+%F %T') 模型输出：/"  # 进 launchd/cron 日志，熔断据此认出额度类失败
  [ $RC -eq 0 ] && echo "$KEY" > "$B/last-anom"
  # 只有"需要负责人亲手做的事"有内容时才通知
  if [ $RC -ne 0 ]; then
    "$NF" "巡检" "巡检没有正常结束（退出码 ${RC}），日志 $LOG"
  else
    NEED="$(awk '/需要负责人亲手做的事/{f=1;next} f' "$LOG" | grep -E '^[[:space:]]*([-*]|[0-9]+[.、])' | grep -v -E '^[[:space:]]*[-*][[:space:]]*(无|没有)')"
    [ -n "$NEED" ] && { grep -m1 '结论' "$LOG" | tr -d '*'; echo; echo "需要你做的："; echo "$NEED"; } | "$NF" "巡检"
  fi
elif [ "$N" -gt 0 ]; then
  echo "$(date '+%F %T') 异常和上次叫模型时一样（${KEY}，$N 项），不重复叫" >> "$L/patrol.log"
else
  rm -f "$B/last-anom"
  echo "$(date '+%F %T') 脚本检查无异常" >> "$L/patrol.log"
fi
# 每天最后一轮：这一轮没叫模型的话，由脚本写一页小结
if [ $LASTRUN = 1 ] && [ $CALLED = 0 ]; then
  mkdir -p "$(dirname "$W/$CONTEXT/$REPORT")"
  python3 "$HERE/summary.py" "$CHK" "$L/patrol.log" > "$W/$CONTEXT/$REPORT"
  cd "$W/$CONTEXT" && git add -- "$REPORT" && \
    git commit -q -m "巡检：小结（脚本，未用模型）" -- "$REPORT" && \
    { git push -q || { git pull -q --rebase && git push -q; }; } && echo "$(date '+%F %T') 小结已推送" >> "$L/patrol.log"
fi
find "$B/work" -maxdepth 1 -name 'p-*' -mtime +3 -exec rm -rf {} + 2>/dev/null
exit $RC
