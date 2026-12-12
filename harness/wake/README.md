# 叫醒器（wake）

## 做什么

桌面 App 里开着好几个交互窗口（会话），各管一块事。任务板上写给某个窗口的活，或者交接文件里写给主控机的话，如果没人去提醒，就要等负责人手动转一句"去领某某任务"。叫醒器替负责人做这一步：

- 定时（默认每 10 分钟）把自己的只读克隆对齐远端，只看三类变化：
  1. 交接文件（默认 `状态/主控交接.md`）的「## 给本机」一节出现新行 → 叫醒收件窗口（`inbox_window`）。
  2. 任务板里状态以「待领取」开头、执行方写了「窗口」或「交互」的行 → 按执行方里的关键词找到对应窗口，发通用领取句。
  3. 配了 `owner` 的任务板上，状态以「已验收（待」或「待验收」开头、叫醒器看到它已满 `age_s` 秒的行 → 叫醒该板负责窗口去验收或补后续一步。第一次运行时已有的这类积压不追叫。
- 状态里带 `skip_pattern`（默认「暂停、卡住、等负责人、搁置」）的行不碰。

## 为什么这样设计

- **没变化不花钱**：扫描是纯脚本（git + 正则读 Markdown 表格），只有真要叫醒时才调一次模型。一轮里所有要叫的合成一次调用。
- **叫的是真窗口**：无头 `claude -p` 只放行 `ListAgents`、`SendMessage` 两个工具，它在本机会话列表里找标题匹配的会话，用会话间消息原样转发。被叫醒的就是桌面 App 里那个带着完整上下文的窗口，而不是另起一个新会话。模型权限只有这两个工具，转发之外什么也做不了。
- **不打扰正在忙的窗口**：目标显示 busy 或找不到就不发，`busy_wait_s` 秒内不再为它调模型。
- **有上限、会升级**：同一件事（同一行、同一状态）最多叫 `max_wakes` 次（默认 2），两次至少隔 `retry_s` 秒；叫满还没动，就在交接文件「## 给主控」写一行交给人或主控窗口，之后不再管。状态一变或行没了，这件事就结束，重新计数。

## 配置

复制 `examples/config/wake.example.json` 到 `$AGENT_HOME/wake/config.json`（`AGENT_HOME` 默认 `~/agent-harness`；也可用 `--config` 或环境变量 `AGENT_WAKE_CONFIG` 指定）。

| 键 | 含义 |
| --- | --- |
| `github_owner` / `remote` | 远端地址模板，`{owner}`、`{repo}` 会被替换。自测时可写 `file:///path/{repo}.git` |
| `model` | 转发用的模型，转发很简单，用便宜的就够 |
| `context_repo` | 放交接文件的仓库 |
| `handoff_file`、`inbox_section`、`escalate_section` | 交接文件路径、收件一节标题、升级一节标题（不带 `## `） |
| `inbox_window` | 收件一节的新行叫醒谁（`windows` 里的键）；`null` 表示不看交接文件 |
| `windows` | 窗口对照：`name` 是会话列表里标题的开头，`keys` 是任务板「执行方」里认它的关键词。换窗口时改这里 |
| `boards` | 要看的任务板：`repo`、`path`，可选 `owner`（配了才做第 3 类验收提醒） |
| `skip_pattern` | 状态里出现就不碰的正则 |
| `max_wakes`、`retry_s`、`age_s`、`busy_wait_s` | 次数上限、重叫间隔、验收类等待时长、目标忙时的冷却 |
| `pause_file` | 暂停文件名 |

任务板格式：Markdown 表格，表头至少有「编号」「执行方」「状态」三列（第一列是「编号」）。

## 安装

```bash
mkdir -p ~/agent-harness/wake
cp examples/config/wake.example.json ~/agent-harness/wake/config.json   # 改好
python3 harness/wake/wake.py --dry      # 只打印要叫谁，不调模型、不改状态
bash harness/wake/install.sh            # 装 launchd 项 com.example.harness.wake
```

需要：`git`（能访问各仓库）、`claude` 命令行已登录。装过熔断器（`harness/breaker`）的话，`install.sh` 会自动给它套上。

## 日志、暂停、停止

- 日志：`$AGENT_HOME/logs/wake.log`（每次调模型、每次叫醒一行；`AGENT_LOG_DIR` 可改目录）。统计调模型次数：`grep -c 调模型一次 ~/agent-harness/logs/wake.log`。
- 状态：`$AGENT_HOME/wake/state.json`，删掉等于从头开始（首轮不追叫已有的验收积压）。
- 暂停：`touch ~/agent-harness/PAUSE`（全体暂停）或 `touch ~/agent-harness/wake/PAUSE`；删掉即恢复。
- 停止：`bash harness/wake/install.sh --undo`。
