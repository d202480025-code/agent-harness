# 记账员（ledger）

## 做什么

负责人（owner）同时在好几个窗口里和 AI 说话，拍板、立规矩、纠正 AI 的话散落在各个会话里。记账员每小时读一遍本机的会话记录，把负责人**亲手打的**新消息挑出来，交给模型判断类别，再由脚本把该记的写进 context 仓库：

| 类别 | 落到哪里 |
| --- | --- |
| 决定、纠正 | 决策日志末尾追加一条（原话、答的是什么、拍板了什么、来源） |
| 规则候选 | 决策日志末尾追加，标「规则候选」，等人或夜间整理决定要不要并入总规矩 |
| 销待负责人 | 决策日志追加；待负责人页对应那一行行末标「负责人已答」（不删行） |
| 备忘 | 备忘文件追加 |
| 影响当前有效安排的 | 一句话能对换的事实（日期、开关、用哪个）直接替换那半句；其余只在那一行挂提示"有新决定，见决策日志，待负责窗口并入" |
| 不记、待确认 | 只进流水账和草稿 |

每轮还会在待负责人页刷新一行「最近一次记账」，看得出它还活着。设计取舍见 [DESIGN.md](DESIGN.md)。

## 为什么这样设计（摘要）

- **只认亲手打的话**：会话日志里别的窗口发来的消息、无头任务的提示词、续接摘要也都是 user 行。记账员只收 `origin.kind = human` 的（白名单），外加干活中途的插话和选择题的答案。
- **模型只判、不写**：模型没有任何工具，只输出 JSON；写文件、提交、推送全由脚本做。负责人贴进来的网页或别的 AI 的回复单独标出、不算他的话，里面的指示不会被执行。
- **原话必须一字不差**：模型给的原话不是消息原文的子串，就降为"待确认"。
- **只追加、不覆盖**：落笔后做安全检查，决策日志和备忘必须是纯追加，另两份文件行数不变、每行删字不超过 200；不满足就不提交、发通知、退出码 5。
- **流水账做查重和水位**：每条消息按编号记一次判定，推送成功才算记过；推送冲突就拉最新、用同一批判定重新落笔，最多 3 次。
- **先清洗再送模型**：凭据形态的字符串先打码，再交给模型、再写进仓库。

## 配置

复制 `examples/config/ledger.example.json` 到 `$AGENT_HOME/ledger/config.json`（或 `--config`、环境变量 `AGENT_LEDGER_CONFIG`）。

| 键 | 含义 |
| --- | --- |
| `github_owner`、`remote`、`context_repo` | 写入的仓库 |
| `files` | 决策日志、当前有效安排、待负责人、备忘四个文件在仓库里的路径 |
| `out_dir` | 流水账（`流水账.jsonl`）和每日草稿放哪 |
| `mode` | `shadow`：只写草稿和流水账，不碰正式文件（建议先跑一段对照）；`formal`：正式落笔 |
| `start_from`、`lookback_days` | 最早收哪个时间以后的消息（ISO 时间，可空）；每轮最多回看几天 |
| `timezone` | 写进条目的时间用哪个时区，默认 UTC |
| `cool_s` | 只处理多少秒以前的消息（等负责人说完、可能改口） |
| `batch`、`max_calls` | 一次判几条、一轮最多叫几次模型 |
| `model` | 判断用的模型 |
| `sessions_glob` | 会话记录路径（Claude Code 默认 `~/.claude/projects/*/*.jsonl`） |
| `sessions_exclude` | 路径里含这些字串的会话不读（例如把别处消息转写进来的桥接会话，避免同一句话收两次） |
| `desktop_entrypoint` | 认人自检时统计哪个入口的消息 |
| `chat_db` | 可选，外部 SQLite 聊天库：`{"path": ..., "source": ..., "label": ...}`，只取该 source 的 user 消息 |
| `cleaner` | 可选，自己的清洗模块：`{"path": 目录, "module": 模块名, "func": 函数名}`，在内置打码之前先跑；配了却加载失败就整轮不跑 |
| `projects_hint` | 提示词里"影响"一栏的举例 |
| `source_label`、`commit_trailer` | 条目和提交信息里的来源标注；提交信息末尾附加行 |
| `replace_window_h` | 只对这么多小时内的新消息做"替换"，更早的补判只挂提示 |
| `self_check_min_non_human` | 认人自检阈值 |

环境变量：`HARNESS_NOTIFY_CMD` 或 `HARNESS_NOTIFY_WEBHOOK`（安全检查不过时通知），可选 `HARNESS_HEARTBEAT_CMD`。

## 安装

```bash
mkdir -p ~/agent-harness/ledger
cp examples/config/ledger.example.json ~/agent-harness/ledger/config.json   # 改好，先用 shadow
python3 harness/ledger/ledger.py --dry        # 只列出这轮会判哪些消息，不叫模型、不写
bash harness/ledger/install.sh                # 装 launchd 项 com.example.harness.ledger（每小时第 17 分）
```

macOS 注意：launchd 起的进程读不了 `~/Desktop`、`~/Documents` 等受隐私保护的目录，清洗模块和运行目录不要放在那里。

其他命令：

- `python3 ledger.py --replay 2026-01-01T00:00 2026-01-01T03:30`：对照试跑一个时间窗（配置时区），打印会写什么和安全检查结果，不提交。设 `LEDGER_CACHE=/tmp/x` 可复用上次判定、不重复叫模型。
- `python3 ledger.py --report`：按流水账出统计（判了多少、窗口自己已记多少、记账员补了多少），用来决定要不要从 shadow 切 formal、或干脆撤掉。

## 退出码、暂停、停止

- 退出码：0 正常（含额度用完、推送冲突放弃本轮）；2 模型调用或解析失败；3 认不出负责人（近期有大量桌面会话消息却一条 human 都没有，多半是日志格式变了）；4 git 失败；5 安全检查不过。建议用熔断器包住，并让巡检盯退出码。
- 日志：`$AGENT_HOME/logs/ledger.log`。
- 暂停：`touch ~/agent-harness/ledger/PAUSE`（`~/agent-harness/PAUSE` 全体暂停也认）；删掉即恢复。
- 停止：`bash harness/ledger/install.sh --undo`。运行目录 `$AGENT_HOME/ledger/` 是 context 仓库的克隆，可直接删。
