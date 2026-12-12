# 巡检（patrol）

定时检查整套多机协作是否在正常推进：各机的自动领任务还活着吗、任务板上有没有"进行中"却很久没动的卡、本机定时任务有没有失败。**平时只跑纯脚本，有异常才调一次模型**，所以平安无事的轮次不花额度。

## 做什么

每轮（默认每小时一次）：

1. 把配置里的仓库（规则/决策/任务板仓库 `context`、工作仓库 `workhub` 等）浅克隆到 `$AGENT_HOME/patrol/work/p-<时间>/`（3 天后自动删）。
2. 跑 `check.py`（纯脚本，不调模型），输出 `check.json`：
   - **anoms**（要叫模型）：本机定时任务退出码非 0、熔断已触发；某机自动领任务停了或连不上；"进行中"的卡超过 `overdue_hours` 小时没新提交（状态里带"后台"的用 `background_overdue_hours`；执行方是交互窗口或负责人的不算）；任务进程已跑超过 `stuck_claim_hours`、板上还是"待领取"（多半卡在领取前的 git 克隆）。
   - **acted**（脚本自己处理了）：Windows 计划任务停了超过 `poll_stale_min` 分钟又没有 PAUSE 的，脚本重启一次；下一轮还停着才算异常。
   - **stale**（只列）：项目状态文件开头的时间，比决策日志里提到它的最新条目还旧；可选的安排表（`arrangements_file`）里同理。
   - **tails**（只列）：`tail_boards` 里"已验收（待……）"的卡，和依赖都已验收却仍"未开始"的卡。
3. 有异常、且和上次叫模型时不是同一组异常 → 起一次无头 `claude -p`（提示词 `prompt.md` + `check.json`，最长 50 分钟，只给只读命令、对各机的 ssh、本轮克隆内的编辑权限）。模型回复里"需要负责人亲手做的事"有内容才发通知。
4. 每天 `summary_hour` 那一轮如果没叫模型，由 `summary.py` 写一页小结到 `context` 的 `report_path` 并推送。

## 为什么这样设计

- **先脚本、后模型**：绝大多数轮次什么事都没有，用模型从头查一遍既慢又费额度。脚本把"有没有事"判断掉，模型只处理脚本判断不了的"为什么、怎么办"。
- **同一组异常不重复叫**：异常列表取哈希记在 `last-anom`，没变化就不再叫，避免一个长期问题每小时烧一次额度。
- **自动修复只做一次**：重启计划任务这种低风险动作脚本自己做，但只做一次；再不好就交给模型和人，防止掩盖真问题。
- **stale / tails 只列不处理**：这两类是"可能忘了"，误报代价低、自动改代价高，所以只进报告。
- **可用单独账号**：设 `PATROL_CLAUDE_CONFIG_DIR` 让巡检用另一个 Claude 账号目录，不占主账号额度；该账号报额度用尽时自动用默认账号重跑一次（`fallback_default_account`）。

## 配置

复制 `examples/config/patrol.example.json` 到 `$AGENT_HOME/patrol/config.json`（`AGENT_HOME` 默认 `~/agent-harness`）。主要字段：

| 字段 | 说明 |
|---|---|
| `github_owner`、`repos`、`context_repo` | 克隆哪些仓库；`context_repo` 里有决策日志、看板来源、巡检报告 |
| `timezone` | 时间显示和 `summary_hour` 判断用的时区，默认 `UTC` |
| `owner_label` | 任务板"执行方""状态"里代表负责人的写法，默认"负责人" |
| `machines` | 各机：`name`、`host`（ssh 别名，本机写 `null`）、`os`（`linux`/`windows`）、`base`（运行目录）、`task`（Windows 计划任务名）、`author_pattern`（匹配该机提交作者的正则） |
| `job_prefix` / `systemd_unit_glob` | 本机要检查的 launchd 标签前缀 / systemd 用户单元通配 |
| `breaker_dir` | 熔断状态目录（`*.tripped` 文件），配合 `harness/breaker` |
| 各阈值 | `poll_stale_min`、`overdue_hours`、`background_overdue_hours`、`stuck_claim_hours`、`tail_hours` |
| `sources_path`、`decision_log`、`arrangements_file`、`tail_boards` | stale / tails 两项的来源 |

环境变量：

- `AGENT_HOME`、`PATROL_CONFIG`、`PATROL_LOG_DIR`：目录和配置位置。
- `PATROL_CLAUDE_CONFIG_DIR`：巡检用的 Claude 账号目录（可选）。
- `HARNESS_NOTIFY_CMD` 或 `HARNESS_NOTIFY_WEBHOOK`：通知通道，见 `notify.sh`。可写进 `$AGENT_HOME/notify.env`（权限 600），`patrol.sh` 会自动加载。

前提：主控机能用 `ssh <host>` 免密进各机（BatchMode）；`claude` CLI 已登录；GitHub 读写认证已配好（凭据由系统钥匙串或 credential helper 管，不进配置）。

## 安装

```bash
mkdir -p ~/agent-harness/patrol
cp examples/config/patrol.example.json ~/agent-harness/patrol/config.json   # 按本机改
bash harness/patrol/install.sh
```

macOS 装 launchd 项 `com.example.harness.patrol`；Linux 往 crontab 加一行（标记 `# harness-patrol`）。建议再套一层 `harness/breaker`，连续失败时自动停。

手动试跑一次：`bash harness/patrol/patrol.sh`；只看脚本检查结果：`python3 harness/patrol/check.py <含克隆的目录> <配置>`。

## 停止

- 暂停：`touch ~/agent-harness/patrol/PAUSE`（或全局 `~/agent-harness/PAUSE`），删掉即恢复。
- 卸载（macOS）：`launchctl bootout gui/$(id -u)/com.example.harness.patrol && rm ~/Library/LaunchAgents/com.example.harness.patrol.plist`
- 卸载（Linux）：`crontab -l | grep -v '# harness-patrol' | crontab -`
- 日志：`~/agent-harness/logs/patrol/`
