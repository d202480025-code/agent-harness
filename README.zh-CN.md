# agent-harness

[English](README.md) · [设计哲学](PHILOSOPHY.md) · [Design philosophy](PHILOSOPHY.en.md)

一套不需要服务器的多 agent 协作骨架：让**多台机器上的多个命令行 agent（Claude Code、Codex CLI、Gemini CLI）**协同干活，全部协调都走一个私有 GitHub 仓库里的 markdown 文件。

- **git 就是总线。** 任务板是 markdown 表格，任务卡是带验收标准的完整提示词。领卡就是改状态并推送；远端只接受一个快进，`git push` 就是锁。
- **纯脚本先查，有变化才调模型。** 领活、叫醒、卡住答复、巡检、看板都是标准库 Python，只在真有变化时调一次模型。没活时几乎不花额度。
- **多订阅、多机器。** 任务卡写资源需求，不点名机器。每台机器的 `poll.py` 拿需求和本机能力、实时负载比对，按难度选引擎和模型，额度用完换账号、换线（Codex → Gemini → Claude 第二号）。
- **人只在要紧处出现。** 五类红线必须本人点头；其余一次问一件，做成能直接点头的成品，或写明推荐、到期按推荐办。
- **记忆在仓库里。** 各 agent 自带的记忆只当缓存；每天一次"做梦"把决策日志和原始记录整理进一份很短的 README。
- **去单点。** 另一台机器放温备，只有本人回复"切"才接班。

全部是 Python 3.8+ 标准库和 shell。没有数据库、Web 服务和 SDK 依赖。

![架构](docs/architecture.svg)

## 目录

| 路径 | 做什么 |
|---|---|
| [`harness/poll/`](harness/poll/) | 每台机器的领活脚本：扫任务板、按能力和负载领卡、在独立克隆里起 `claude -p` / `codex exec` / Gemini、租约、换线、多账号轮换、防超载、Windows 支持 |
| [`harness/wake/`](harness/wake/) | 叫醒器：交接文件或任务板需要**交互窗口**接手时，把领取句转给桌面 App 里那个窗口（最多叫两次，再升级） |
| [`harness/breaker/`](harness/breaker/) | 熔断器：包在每个定时任务外面，同一原因连续失败 3 次就停；半开重试；额度类失败等重置 |
| [`harness/stuck/`](harness/stuck/) | 卡住答复：新出现"卡住"才起一次模型，能定的答复，业务选择和红线转到对应位置 |
| [`harness/ledger/`](harness/ledger/) | 记账员：每小时读各窗口会话，记下负责人的原话、规则候选和决定 |
| [`harness/patrol/`](harness/patrol/) | 夜间巡检：脚本查过期租约、停掉的任务、熔断；有异常才让模型写摘要 |
| [`harness/board/`](harness/board/) | 看板生成：从各项目状态文件开头和所有任务板汇总出总看板 |
| [`harness/standby/`](harness/standby/) | 温备：开关壳、心跳检查、本人确认才接班 |
| [`harness/guard/`](harness/guard/) | Claude Code PreToolUse 钩子，拦危险命令（`rm -rf`、强推等） |
| [`harness/precommit/`](harness/precommit/) | 提交前凭据扫描（gitleaks） |
| [`skills/dispatch/`](skills/dispatch/) | 派活技能：怎么写任务卡、怎么派 |
| [`templates/context-repo/`](templates/context-repo/) | context 仓库骨架：含开工收工规矩的 README、任务板、任务卡、主控交接、总控收件箱、待负责人、决策日志 |
| [`docs/`](docs/) | [协作协议](docs/protocol.md) · [规矩和红线](docs/rules.md) · [角色和窗口](docs/roles.md) · [记忆和做梦](docs/memory.md) |
| [`examples/config/`](examples/config/) | 各组件的示例配置 |
| [`scripts/scan_secrets.sh`](scripts/scan_secrets.sh) | 公开本仓库前用的泄露扫描 |

## 上手（一台机器，15 分钟）

1. **建 context 仓库。** 在 GitHub 建一个私有仓库（比如 `your-org/context`），把 `templates/context-repo/` 复制进去，改 README 第 1 节（你是谁）和第 3 节（红线），推送。
2. **装领活脚本。**
   ```bash
   mkdir -p ~/agent-harness && cp examples/config/poll.example.json ~/agent-harness/config.json
   # 改：github_owner、scan_repos、machine、engines、caps、timezone
   python3 harness/poll/poll.py --dry      # 只列出会领哪些卡，不起进程
   ```
3. **让一张卡可领。** 模板里的 `T-01` 已经是"待领取"、执行方是按需卡。跑一次 `python3 harness/poll/poll.py`，它应该领到 T-01，在 `~/agent-harness/work/` 里做完，把状态改成"待验收"推回去。
4. **定时跑。** macOS 用 `harness/poll/install_mac.sh`（launchd，每 5 分钟）；Linux 加一行 cron；Windows 见 `harness/poll/windows/`。
5. **其余按需加**：熔断器包住每个任务；用桌面交互窗口的话装叫醒器；再加卡住答复、巡检、看板。每个组件的 README 都写了安装和停止方法。`touch ~/agent-harness/PAUSE` 全体暂停。

加机器：每台装一份 `poll.py`，配自己的 `machine` 和 `caps`。机器之间只通过仓库协调。

## 说明

这是一个人日常在用的体系（六台机器、三家 AI 订阅）脱敏后的核心部分，作为参考设计分享。路径、引擎和提示词请按自己的环境改。

## 许可证

[MIT](LICENSE)。
