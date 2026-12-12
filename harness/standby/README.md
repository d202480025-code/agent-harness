# 温备主控（standby）

主控机（controller）挂了时，让一台备机（standby）接班跑关键的定时任务。**平时备机上什么都不跑、不调模型、不耗额度**；主控机断线够久且所有远程通道都进不去，才通知负责人；**负责人本人回复「切」才接班**，主控机恢复后回复「切回」交回。

## 做什么

| 文件 | 在哪台跑 | 作用 |
|---|---|---|
| `beat` | 主控机，每分钟 | 经 ssh 往备机写心跳 `"<时间戳> up"` |
| `check` | 备机，cron 每 5 分钟 | 心跳超过 `heartbeat_timeout_min` 没更新，**而且** `probe_hosts` 里每条 ssh 通道都进不去，才通知"回「切」就接班"（同一次断线每 `ask_interval_hours` 最多提醒一次）；接班中心跳恢复满 `recover_min`，通知"回「切回」" |
| `standby on/off/status/sync` | 备机 | 总开关。`on` 建 `ACTIVE`、`off` 删 `ACTIVE`，都会发通知；`sync` 把 `sync_repos` 各副本拉到最新 |
| `gate <名> -- <命令>` | 备机 | 开关壳：只有 `ACTIVE` 存在，或 `drill/<名>` 存在（只演练这一项）时才执行命令，否则直接退出 |
| `notify` | 备机 | 通用通知；演练时自动在正文前加「【演练，不用管】」 |

## 为什么这样设计

- **温备而不是热备**：两台机器同时跑同一套自动化，会抢任务、重复推送、双倍耗额度。备机上的任务全部套 `gate`，没切换就等于没装。
- **"挂了"要两个条件同时满足**：心跳停可能只是心跳脚本自己坏了或网络抖动；再加上"多条独立 ssh 通道都进不去"，误报就很少。只要有一条通道能进，就说明主控机活着，应该去修而不是切。
- **切换由人决定**：自动切换在网络分区时会出现两边都以为自己是主控。通知只是提问，负责人本人回复「切」才运行 `standby on`；收消息的机器人或其他 AI 窗口可以代为执行命令，但必须以负责人本人的回复为准。
- **能演练**：`drill/<任务名>` 只打开单项，通知也会带演练标记，不打扰真正的值守。
- **纯 bash + 标准工具**：备机长期闲置，依赖越少越不容易在需要时才发现坏了。

若主控机同时承担其他机器的网络出口（代理、出口节点等），备机需自备出口，否则接班后一些任务会因为连不上外网而失败。

## 配置

备机上：`$STANDBY_HOME`（默认 `~/harness-standby`）下放 `config.json`，格式见 `examples/config/standby.example.json`：

| 字段 | 说明 |
|---|---|
| `heartbeat_file` | 心跳文件路径（`beat` 写、`check` 读） |
| `heartbeat_timeout_min` | 心跳多久没更新开始怀疑，默认 30 |
| `probe_hosts` | 从备机进主控机的 ssh 别名列表，尽量走不同通道（例如 VPN 地址、内网地址、跳板） |
| `ask_interval_hours` | 同一次断线的提醒间隔，默认 6 |
| `recover_min` | 心跳恢复多久后问"切回"，默认 10 |
| `sync_repos` | `standby sync` 要同步的仓库副本路径 |

通知通道：在 `$STANDBY_HOME/notify.env`（权限 600）里设 `HARNESS_NOTIFY_CMD` 或 `HARNESS_NOTIFY_WEBHOOK`，见 `notify` 开头说明。都不设时只打印到 stderr。

## 安装

备机：

```bash
mkdir -p ~/harness-standby/repos
cp harness/standby/{gate,standby,check,notify} ~/harness-standby/   # standby、check 会 cd 到这里调用 ./notify
cp examples/config/standby.example.json ~/harness-standby/config.json   # 按实际改
# 各仓库副本克隆到 ~/harness-standby/repos/ 下
```

备机 crontab 示例（行尾带标记，方便撤销）：

```cron
*/5 * * * * $HOME/harness-standby/check # harness-standby
50 4 * * *  $HOME/harness-standby/standby sync # harness-standby
*/10 * * * * $HOME/harness-standby/gate board -- env BOARD_GIT_NAME=看板脚本-standby python3 /path/to/harness/board/build.py # harness-standby
```

接班时要跑的任务都照第三行的样子套 `gate <名> --`。

主控机 crontab（或 launchd）每分钟写心跳：

```cron
* * * * * /path/to/harness/standby/beat standby # harness-beat
```

需要的工具：bash、python3、ssh、`timeout`（coreutils）；有 `flock` 就用，没有时自动退回 mkdir 锁。

演练：`mkdir -p ~/harness-standby/drill && touch ~/harness-standby/drill/board`，只让看板这一项跑起来，看日志 `~/harness-standby/logs/board.log`；演练完删掉 `drill/board`。

## 停止

- 交回：`~/harness-standby/standby off`（或从别的机器 `ssh standby ~/harness-standby/standby off`）。
- 停掉判断和同步：`crontab -l | grep -v '# harness-standby' | crontab -`；主控机上同样去掉 `# harness-beat` 那一行。
- 整套移除：再把 `~/harness-standby` 挪走。
