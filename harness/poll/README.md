# poll：自动领活

`poll.py` 让多台机器上的无头 AI 编程 agent（Claude Code `claude -p`、Codex `codex exec`、Gemini/Antigravity `agy`）从 git 仓库里的 markdown 任务板上自己领活、执行、交付。

- 每台机器定时跑一次，建议每 5 分钟。没有可领的卡就直接退出，不调用模型，也不花额度。
- 抢单靠 git：谁先把"领取"推上去，卡就归谁。不需要中心调度服务。
- 只用 Python 标准库，Python 3.8 起。macOS、Linux、Windows 跑的是同一份代码。

设计取舍见 [DESIGN.md](DESIGN.md)。

## 它做什么

每一轮按下面的顺序走：

1. 把 `scan_repos` 里的仓库同步到 `$AGENT_HOME/repos/`，做法是 fetch 之后 `reset --hard origin/HEAD`。
2. 扫描所有文件名含"任务板"的 `.md`，挑出能领的卡。条件是：
   - 状态以"待领取"开头；
   - 执行方写了本机名，或者写的是"按需"、而且本机资源够。
3. 依次检查下面这些。任何一项不满足，这张卡本轮就先不领：
   - 有没有 `PAUSE` 或 `OWNER_BUSY`；
   - 待验收上限、进行中上限；
   - 本机有没有对应的引擎，额度还够不够；
   - 实时 CPU、内存、显存。
4. 为每张能领的卡起一个独立进程（`poll.py --run …`），数量不超过 `max_parallel`。这个进程会：
   - 在 `$AGENT_HOME/work/<编号>-<时间>/` 下重新克隆 `work_repos`；
   - 选好模型和思考强度，调用对应的引擎；
   - 执行期间每 2 分钟写一次心跳；
   - 遇到额度用完，换下一个账号或下一档模型。
5. Claude 和 Codex 由提示词让 agent 自己改任务板来领取、提交、推送。Gemini（agy）这三步由脚本代做：领取时推送成功才开跑，结束后替它提交、推送。
6. 推送遇到冲突：
   - 先 `pull --rebase`；
   - 还冲突，就以远端为底重放本次改动。任务板按编号合并行；其余文本两边都留（`git merge-file --union`）；二进制文件以自己为准。

## 任务板格式（怎么写才会被领）

任务板是一个普通 markdown 文件，文件名要含"任务板"，例如 `project-a/任务板.md`。表头必须有"编号"和"状态"两列，列名是中文，这是格式的一部分：

```markdown
待验收上限：5

| 编号 | 任务 | 执行方 | 状态 | 执行者 | 开始 | 任务文件 | 验收标准 |
|---|---|---|---|---|---|---|---|
| T-1 | 整理日志格式 | Codex（controller） | 待领取 | | | [T-1](tasks/T-1.md) | 输出 CSV |
| T-2 | 设计调度方案 | Claude Opus（controller） | 待领取（等依赖：T-1 已验收） | | | | |
| T-3 | 压测脚本 | 按需（CPU 8 核，内存 16G，Codex） | 待领取 | | | | |
| T-4 | 写使用说明 | Codex 或 Gemini（linux-a） | 待领取 | | | | |
```

### 状态

| 写法 | 效果 |
|---|---|
| `待领取` 开头 | 可以领 |
| `待领取（等…）`、`待领取（暂缓/先别/别领/勿领…）` | 不领。括号一开头就是这几个词才算 |
| 任意位置写了 `等依赖` 或 `等前提` | 不领 |
| `待领取（不用等…）`这类其他说明 | 不影响，照领 |
| `进行中`、`待验收`、`卡住`、`已验收` | 不领。由执行方或验收人改成这些状态 |

另外两条与状态有关的规则：

- 状态或执行方里写了"突击"的卡，不受"待验收上限"限制。
- 代领不接状态里写着"…后可领""等…完成"这类前提的卡。

### 执行方

执行方这一格决定三件事：谁领、用什么引擎、用什么模型。

**机器名**：格子里含本机的 `machine` 值，本机才领，例如 `Codex（controller）`。

**按需卡**：以"按需"开头，不写机器名，各机拿卡上的需求和自己的 `caps` 比对。可以写的需求有：

| 写法 | 含义 |
|---|---|
| `N 核` | CPU 核数 |
| `内存 NG` | 内存 |
| `显存 NG`，或只写 `显卡`/`GPU` | 显存（只写"显卡"按 1G 算） |
| `HPC`（或 `超算`） | 要能连超算 |
| `A100 N 张` | 超算上的 A100 张数，领前会查算力占用表 |

领到按需卡的机器，要把执行方改成 `按需（…）→机器名`。

**引擎**：格子里先出现的那个就是首选。

| 写法 | 引擎 |
|---|---|
| `Claude` | Claude Code |
| `Codex` | Codex |
| `Gemini`、`Hydrogen`、`Neon`、`Carbon` | Gemini（agy） |

- 写成 `Codex 或 Claude`：先用 Codex，Claude 作替补。
- 写了 `或 Gemini`、`/Gemini`、`可转 Gemini`：Codex 不可用时可以转给 Gemini。
- 写了 `必须 Codex`：只排队等 Codex，不转给别的引擎。

**模型和思考强度**：卡上写明了就照写；没写，按"任务"列的字样猜，见下表。

| 引擎 | 卡上可以写 | 没写时怎么猜 |
|---|---|---|
| Claude | `Haiku`、`Sonnet`、`Opus` | 要判断的活（设计、裁定、审稿、方案…）用 opus，机械活（取数、校验、格式、整理…）用 haiku，其余用 sonnet |
| Codex | `思考强度 低/中/高/最高`，或 `effort high` 这类写法 | 判断用 max，机械用 low，文档类用 medium，其余用 high |
| Gemini | `轻`、`Hydrogen`、`Neon`、`Carbon` | 判断用 `agy_claude_models.judge`（没配就用 default），机械或文档类用 light，其余用 default |

### 任务文件里的资源声明（可选）

"任务文件"列里链接的文件，如果有一行 `资源：本地 CPU 4 核，内存 8G`，那么即使这张卡写死了机器名，领之前也会看实时余量。

写了 `HPC` 或 `写作`、又没写 `本地` 的，不占本机的 CPU 和内存。

### 板级设置

| 写法 | 位置 | 作用 |
|---|---|---|
| `待验收上限：N` | 板文件里任意一行 | 待验收的卡到 N 张，就不领这块板的新卡，先让验收追上来。默认 8，写 0 表示不限 |
| 进行中上限 | context 仓库的 `line_limits_file` | 给每块板设同时"进行中"的上限，格式见 [line-limits.example.json](line-limits.example.json) |
| `priority_boards` | 配置 | 列出的板先领。这些板上的卡因资源不够没领上时，本轮不让别的板的卡占本机资源 |

几块板上出现同一个编号时，这个编号不领。

## 配置项

配置文件是 `$AGENT_HOME/config.json`：

- `AGENT_HOME` 默认是 `~/agent-harness`；
- 环境变量 `AGENT_CONFIG` 可以换文件名，Windows 外壳用的是 `poll-config.json`。

示例见 [examples/config/poll.example.json](../../examples/config/poll.example.json) 和 [poll.windows.example.json](../../examples/config/poll.windows.example.json)。以 `_` 开头的键会被忽略。

### 基本

| 键 | 默认 | 说明 |
|---|---|---|
| `machine` | 必填 | 本机名，用来匹配"执行方"列 |
| `engines` | 必填 | 本机能用的引擎，是 `["claude","codex","gemini"]` 的子集 |
| `default_engine` | — | 执行方没写引擎时用哪个 |
| `max_parallel` | 必填 | 同时最多跑几张卡 |
| `scan_repos` | 必填 | 扫哪些仓库的任务板 |
| `work_repos` | 同 `scan_repos` | 每张卡给执行方克隆哪些仓库 |
| `context_repo` | `"context"` | 放规则、进行中上限、算力占用表、额度告警的仓库 |
| `github_owner` | `"your-org"` | 仓库所属的组织或用户 |
| `repo_url_template` | `https://github.com/{owner}/{repo}.git` | 克隆地址模板。可以写 `git@github.com:{owner}/{repo}.git`，也可以写 `file:///path/{repo}.git` 用本地裸仓 |
| `timezone` | `"UTC"` | 写进任务板的时间用哪个时区。可写 IANA 名（需要 Python 3.9+），也可写 `UTC+8` |
| `prompt_preamble` | 先读 context 的 README | 提示词开头。`{context}` 会被替换成 context 仓库名 |
| `prompt_extra` | `""` | 追加在提示词末尾的本机说明，例如 git 路径、编码 |
| `proxy` / `no_proxy` | null / `localhost,127.0.0.1` | git 和各引擎走的 HTTP(S) 代理 |
| `logdir` | `$AGENT_HOME/logs` | 日志目录 |
| `timeout_hours` | 3 | 单张卡最长跑几小时 |
| `git_timeout` | 600 | 单条 git 命令的超时秒数。超时会杀掉进程树并重试一次 |
| `only` / `exclude` | null / [] | 只领、不领哪些编号（自测时用） |
| `notify_cmd` | null | 报警命令，调用方式是 `命令 标题 正文`。也可以用环境变量 `HARNESS_NOTIFY_CMD` 指定。webhook 之类的凭据由这个命令自己从环境变量或钥匙箱读取 |

### 资源与防超载

| 键 | 默认 | 说明 |
|---|---|---|
| `caps` | 无 | 本机有什么，例如 `{"cpu":8,"mem_gb":16,"gpu_mem_gb":0,"hpc":false}`。没有这一项的机器不领按需卡 |
| `ondemand_delay_min` | 0 | 按需卡第一次看到后，等几分钟才领。让路的机器设大一点 |
| `max_load` | 0.7 | CPU 占用（1 分钟负载 ÷ 核数）高于这个值时，不领按需卡和声明了资源的卡 |
| `mem_reserve_gb` | 2 | 领卡前要求：实时可用内存 ≥ 需求 + 这个值 |
| `gpu_reserve_gb` | 0 | 显存同理，额外留出的量 |
| `wip_default` | 8 | 板上没写"待验收上限"时用的默认值 |
| `priority_boards` | [] | `"仓库/路径前缀"` 列表，列出的板先领 |
| `line_limits_file` | `line-limits.json` | 进行中上限文件，路径相对 context 仓库 |
| `compute_table` | `status/compute.json` | 主控机生成的算力占用表，路径相对 context 仓库，可选。代领和 A100 判断要用它 |

### 引擎与账号

| 键 | 默认 | 说明 |
|---|---|---|
| `codex_accounts` | [] | 多个 `CODEX_HOME` 目录，按顺序用，额度用完换下一个。空表示用默认登录 |
| `codex_lock` | null | 另一套系统的 Codex 账号锁文件。被别人持锁的账号跳过 |
| `codex_model` | CLI 默认 | Codex 模型 |
| `codex_extra_args` | [] | 追加给 `codex exec` 的参数 |
| `claude_config_dir` | null | Claude 用哪个号（`CLAUDE_CONFIG_DIR`），通常设成替补号 |
| `claude_fallback_main` | false | 替补号额度用完后，是否退到默认登录的号 |
| `claude_floor_pct` | 60 | 替补号本周用量到这个百分比，就不再接执行卡，留给其他后台任务 |
| `claude_session_floor_pct` | 80 | 替补号 5 小时窗口的用量上限 |
| `claude_extra_allowed_tools` | [] | 追加给 `--allowedTools` 的规则，例如 `"Bash(ssh linux-a *)"` |
| `gemini_accounts` | [] | 多个"假家目录"，每个里面放该号登录后的 `.gemini`。按顺序用 |
| `gemini_models` | light/default/carbon | 各档对应的模型名 |
| `agy_claude_models` | {} | agy 号里附带的 Claude 额度，例如 `{"default":"…","judge":"…"}`。Gemini 额度用完后接着用 |
| `gemini_run_commands` | false | 是否允许 agy 跑终端命令（`--dangerously-skip-permissions`）。这是扩大权限，确认后逐台打开 |
| `gemini_light_only` | false | 本机 Gemini 号只有轻模型时设为 true，只接 light 档的卡 |
| `gemini_floor_pct` | 10 | Gemini 剩余额度低于这个百分比，就算没额度 |
| `quota_report` | false | 记录 Codex 额度恢复时间。期间 Codex 卡排队，每 30 分钟试跑一句看是否提前恢复；并把状态和每日用量写进 context 仓库 |
| `quota_alert_file` | `status/quota-alerts.md` | 额度告警表，路径相对 context 仓库。表头要有：机器、账号、状态、撞限额时间、预计恢复、撞的任务；每日用量表要有：日期、机器、起了几个任务、合计运行时长、tokens used 合计 |
| `account_label` | `""` | 写进额度表的账号说明，例如 `account-1` |

### 代领（只配在主控机）

| 键 | 说明 |
|---|---|
| `proxy_for` | `{"机器名": "ssh 主机别名"}`。满足下面三个条件的待领取卡，由本机领下，命令经 `ssh` 到那台去跑：<br>1. 卡写的是那台机器；<br>2. 那台接不了：没 Codex、Codex 没额度，或没登 Gemini；<br>3. 算力占用表的空转检查确认那台空着。<br>本机选引擎的顺序是：本机 Codex，然后 Gemini，最后 Claude 替补号。**代领时 Codex 不带沙箱跑**，因为要 ssh 出去；不接受这一点就别配这一项 |
| `proxy_wait_min` | 空转持续多少分钟才代领，默认 10 |
| `proxy_doc_only` | 只代领不用跑命令的轻文档活 |
| `proxy_notes` | `{"机器名": "说明"}`，写进提示词，告诉 agent 那台机器的系统、Python 路径、作业提交方式 |
| `proxy_extra_tools` | `{"机器名": [allowedTools…]}`，代领这台的卡时，给 Claude 额外放行的工具 |
| `light_doc_machine` | 简单文件活先留给这台的 Gemini，15 分钟没人接再代领 |

### Windows 专用

| 键 | 说明 |
|---|---|
| `git_exe` / `codex_exe` / `agy_exe` | 程序的绝对路径（不在 PATH 上时填）。也可以用环境变量 `AGENT_GIT`、`AGENT_CODEX`、`AGENT_AGY` |
| `clone_reference` | 任务克隆借用本机 repos 副本的对象（`--reference-if-able … --dissociate`），慢网络下省流量 |
| `git_author` | `{"name","email"}`，写进任务克隆的本地 git 配置 |
| `codex_safe_dirs` | Codex 沙箱以另一个用户运行时，只对本轮克隆设 `safe.directory` |
| `win_priority` | 设为 `"idle"` 时任务用最低优先级，默认是低于正常 |
| `reserve_cores` | 给前台留几个核，用作业对象给任务进程树的 CPU 设硬上限 |
| `owner_policy` | `{"cpu_pct":30,"gpu_pct":40}`：负责人自己的程序（不算本脚本的进程树）占用超过门槛时，不派新活 |
| `owner_heavy_procs` | 重活进程名列表。这些进程开着时不派新活 |
| `yield_if_user_active_min` | 负责人最近 N 分钟内动过键盘鼠标，就不派新活 |
| `report_user_idle` | 在 `--status` 里上报键盘鼠标空闲了多少分钟 |
| `gpu_total_gb` / `gpu_name` | 非 NVIDIA 显卡时，用性能计数器采占用，总显存取这里 |
| `compute_node` | 本机另有可远程起作业的计算节点（例如 WSL），原样上报 |

## 运行时文件（都在 `$AGENT_HOME`）

| 路径 | 内容 |
|---|---|
| `config.json` | 本机配置。**不要提交到仓库** |
| `repos/` | 扫描用的副本。每轮都会 `reset --hard`，不要在里面改东西 |
| `work/<编号>-<时间>/` | 每张卡的工作目录。整棵树 3 天没动就自动清掉 |
| `running/<编号>.pid` | 在跑的登记，内容是 `pid 引擎 日志路径 [birth=…]` |
| `running/<编号>.hb` | 心跳 |
| `running/<编号>.need.json` | 按需卡的资源占用账 |
| `running/<编号>.job.json` | 这张卡来自哪个仓库、哪块板 |
| `status.json` | 本轮的本机状态，`--status` 会读它 |
| `quota.json`、`agy_quota.json`、`claude_usage.json`、`gemini_usage.json` | 额度缓存 |
| `PAUSE` | 有这个文件就不领新卡 |
| `OWNER_BUSY` | 负责人自用标记。有这个文件就不领新卡 |

## 安装

先装好要用的 CLI（`claude`、`codex`、`agy`），并在本机登录。再确认本机能免交互地 `git push` 到任务仓库：用 SSH key 或凭据管理器都行，凭据不要写进配置。

### macOS（launchd）

```bash
cd harness/poll
./install_mac.sh            # 建 ~/agent-harness，放示例配置（已有就不覆盖），装 com.example.harness.poll，每 300 秒跑一次
vi ~/agent-harness/config.json
AGENT_HOME=~/agent-harness python3 poll.py --dry   # 先看会领哪些
./uninstall_mac.sh          # 卸载；加 --purge 连 ~/agent-harness 一起删
```

### Linux（cron）

```bash
mkdir -p ~/agent-harness && cp examples/config/poll.example.json ~/agent-harness/config.json  # 再改
crontab -e
# 加一行（路径换成本仓库实际位置）：
*/5 * * * * AGENT_HOME=$HOME/agent-harness /usr/bin/python3 /path/to/agent-harness/harness/poll/poll.py >> $HOME/agent-harness/cron.log 2>&1
```

用 systemd timer 也可以，`OnCalendar=*:0/5` 即可。脚本自己用 `poll.lock` 防止重入。

### Windows（计划任务）

1. 建 `%USERPROFILE%\agent-harness\`，放入：
   - `poll.ps1`（来自 `windows/`）；
   - `poll.py`，或者用环境变量 `AGENT_POLL_PY` 指向仓库副本；
   - `poll-config.json`（从 `poll.windows.example.json` 改）。
2. Python 可以放在 `agent-harness\python\`（免安装版），也可以在 PATH 上。
3. 建计划任务，每 5 分钟运行：
   ```powershell
   $a = New-ScheduledTaskAction -Execute powershell.exe -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$env:USERPROFILE\agent-harness\poll.ps1`""
   $t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
   Register-ScheduledTask -TaskName agent-harness-poll -Action $a -Trigger $t
   ```
   不想看到闪窗，可以经一个 `wscript` 调用的 `.vbs` 再包一层。

注意：在 SSH 会话里手动跑 poll.py，通常读不到 Windows 凭据库，拉不了仓库。要真跑，用 `Start-ScheduledTask agent-harness-poll`；SSH 里只适合跑 `--count`、`--status`。

## 暂停和停止

| 想做什么 | 怎么做 |
|---|---|
| 暂停领新卡（在跑的照常跑完） | `touch $AGENT_HOME/PAUSE`。删掉这个文件就恢复 |
| 本机自用一段时间 | `touch $AGENT_HOME/OWNER_BUSY` |
| 立即停止 | 先放 `PAUSE`，再 `python3 poll.py --stop`：在跑的卡在任务板上改成"卡住（负责人暂停，进程已结束，恢复后改回待领取）"并推送，然后结束进程树 |
| 看在跑几个 | `python3 poll.py --count` |
| 本机状态 | `python3 poll.py --status`（JSON） |
| 不再定时运行 | macOS 用 `uninstall_mac.sh`；Linux 删掉 crontab 那一行；Windows 运行 `Unregister-ScheduledTask agent-harness-poll` |

## 安全提示

- Claude 只放行一组有限的工具：读文件、编辑工作目录、git、gh、只读 shell 命令，再加上 `claude_extra_allowed_tools`。
- Codex 默认在 workspace-write 沙箱里跑，开了网络。
- 两处会放宽权限，确认后再开：
  - 代领时 Codex 不带沙箱跑；
  - `gemini_run_commands` 让 agy 跑命令时会跳过审批。
- 内置的停止规则（`STOP_RULES`）写进每张卡的提示词，要求 agent 遇到下面这些事写"卡住"并停下：登录、密码、财务、不可逆删除、对外提交、扩大权限。这一条只约束提示词，不是强制隔离。
