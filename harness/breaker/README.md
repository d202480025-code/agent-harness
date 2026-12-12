# 熔断器（breaker）

## 做什么

包在每个定时任务的原命令外面：

```
python3 breaker.py <任务名> -- <原命令> [参数...]
```

原命令照常跑、输出原样转给 launchd 日志。同一个原因连续失败 `limit` 次（默认 3）就熔断，通知一次，之后的轮次只打一行 `[熔断] …`、退出码 0，不再反复跑、反复报错、反复花模型额度。

熔断后分三种处理：

| 名单 | 熔断后 | 适合 |
| --- | --- | --- |
| `auto` | 半开重试：每 `retry_s` 秒（默认 30 分钟）试一次；原因像断网的，网络一通（能连上 `probe_hosts`）就立刻试；成功自动恢复并通知；满 `hard_s`（默认 24 小时）还没好才转人工 | 便宜、频繁、多半因网络抖动失败的任务（领任务、看板生成、通知监听、叫醒器） |
| `daily` | 每 `daily_s` 秒（默认 24 小时）自动试一次，成功就解除并通知，不转人工 | 一次要花较多模型额度的任务（夜间整理、卡住答复、巡检、记账员） |
| 没列名 | 一直停，等人 `--reset` | 失败了就该人看的任务 |

额度类失败（429、usage limit、rate limit 等）单独算，所有任务都适用：不计入连续失败，等到报错里给的重置时间（认不出就 1 小时，外加 2 分钟余量）再试；连续 `limit` 次额度失败才真熔断。

## 为什么这样设计

- **"同一原因"才算**：原因 = 退出码 + 输出里最后一条像报错的行，把数字、哈希、时间抹掉后比较。偶发的不同错误不会累积成熔断，真卡在同一个地方才停。成功一次计数清零。
- **只通知状态变化**：熔断时一次、恢复时一次、转人工时一次，不会每轮刷屏。
- **额度不是故障**：订阅额度用完是正常现象，按重置时间等待即可，不该把任务打成"坏了"。被包的任务要把模型报错原文打到输出里，熔断器才认得出。
- **不碰原任务**：熔断器不改原脚本，只改 plist 的 ProgramArguments，撤销就是把前四个参数删掉。

## 配置

复制 `examples/config/breaker.example.json` 到 `$AGENT_HOME/breaker/config.json`（或用环境变量 `AGENT_BREAKER_CONFIG` 指定）。没有配置文件时用默认值，所有任务都按"没列名"处理。

| 键 | 含义 |
| --- | --- |
| `limit` | 连续几次同因失败就熔断 |
| `auto`、`daily` | 两种自动重试名单（任务名） |
| `retry_s`、`hard_s`、`daily_s` | 半开重试间隔、转人工时限、daily 重试间隔 |
| `probe_hosts` | 判断网络是否恢复时尝试连接的主机（443 端口） |
| `jobs` | `install.sh` 不带参数时要套的任务名 |
| `state_dir` | 可选，状态目录，默认 `$AGENT_HOME/state/breaker` |

环境变量（写在被包任务的 plist `EnvironmentVariables` 里，值不要进仓库）：

- `HARNESS_NOTIFY_CMD`：通知命令，调用方式 `<命令> <标题> <正文>`。推荐写一个小脚本，从钥匙串或钥匙箱取 webhook 再发。
- `HARNESS_NOTIFY_WEBHOOK`：直接 POST `{"title": ..., "text": ...}` 到这个地址。
- `HARNESS_HEARTBEAT_CMD`：可选心跳命令，调用方式 `<命令> <任务名> start`，后台发，不拖慢任务。可接 healthchecks 一类"该来没来"的监控，弥补熔断器管不到的情况（机器掉线、定时项被卸掉）。
- `BREAKER_DRY=1`：演练，通知只打印不发。

## 安装

先按各组件的 README 装好它们的 launchd 项（Label 形如 `com.example.harness.<任务名>`），再：

```bash
mkdir -p ~/agent-harness/breaker
cp examples/config/breaker.example.json ~/agent-harness/breaker/config.json   # 改 jobs 等
bash harness/breaker/install.sh            # 套 jobs 里的全部任务
bash harness/breaker/install.sh wake stuck # 或只套指定任务
```

`install.sh` 把 `breaker.py` 复制到 `$AGENT_HOME/bin/`，用 `plutil` 在 ProgramArguments 前插入四个参数，再重新加载该项；可重复执行，已套过的跳过。Label 前缀可用 `HARNESS_LABEL_PREFIX` 改。被包之后的样子见 `com.example.harness.wrapped-job.example.plist`。注意：重装某个组件的 plist 会把包装覆盖掉，重装后再跑一次 `install.sh <任务名>`。

## 查看、恢复、停止

- 看全部状态：`python3 ~/agent-harness/bin/breaker.py --status`
- 修好后恢复：`python3 ~/agent-harness/bin/breaker.py --reset <任务名>`
- 撤掉包装：`bash harness/breaker/install.sh --undo [任务名...]`
