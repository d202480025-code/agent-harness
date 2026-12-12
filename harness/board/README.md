# 看板生成（board）

把分散在各仓库里的项目状态和任务板汇总成一页**总看板 markdown**（默认 `context` 仓库的 `状态/总看板.md`），可选再生成一个只读网页，手机上也能看。改任务仍然走仓库，看板只读。

## 做什么

`build.py` 每轮（默认每 10 分钟）：

1. 把配置里的各仓库副本 `fetch` + `reset --hard origin/HEAD` 到最新（副本在 `<home>/repos/`，只读，不要在里面改东西）。
2. 汇总出总看板：
   - **待负责人**：`waiting_path`（默认 `状态/待负责人.md`）里 `## 待负责人` 下的列表，加上自动汇总的"卡在负责人"（项目"卡在谁"含负责人、任务板里执行方含负责人、状态"待负责人确认"、卡住且提到负责人、`dispatch_by_owner` 里要负责人下发的板的待领取卡）。
   - **当前优先级**：README 里 `当前优先级（日期）：①…②…` 那一行。
   - **项目行**：`sources_path`（默认 `状态/看板来源.md`）的项目表。填了"来源"（`仓库:路径`）的读该状态文件开头，没填的用表里手写的列并标"待项目窗口整理状态开头"。
   - **任务板**：所有仓库里文件名含"任务板"、表头有"编号""状态"列的 `.md`，按状态计数；卡住、待确认、待验收、进行中不超过 6 个时列出编号。
   - **到期提醒**：看板来源里带"日期""事项"列的表，过期一天后自动不显示。
3. 内容和上次一样就不提交；变了就以 `git_name`（默认"看板脚本"）的名义提交推送（被拒先 rebase 重试一次，再不行下一轮再来）。
4. 可选：写 `<home>/site/index.html`（要负责人做的事、全局、各任务板按状态分组可筛选、各板全表）和 `status.json`。`serve.py` 只读地提供这个目录。

### 状态文件开头怎么写才能被读出来

- 开头指一级标题之后、第一个二级标题（`## `）或 `<!--` 之前的部分，最多读 20 行。
- 写成 `- 键：值` 的列表。认得的键：`更新`（日期时间）、`下一步`、`卡在谁`、`截止`；其他键都按原样并进"当前状态"。
- 开头里的表格也会读：`下一步` 或 `要谁做什么` 列并进"下一步"，`卡在谁` 列并进"卡在谁"，其他列并进"当前状态"；"无""—"不显示。

新加任务板不用改代码：文件名含"任务板"、表头有"编号"列就会自动收录。

## 为什么这样设计

- **看板是生成物，来源是各项目自己的状态文件**：多个 AI 窗口同时手改一张大看板必然冲突、过期。每个项目只维护自己状态文件的开头，看板由脚本汇总，谁也不手改它（可配合 `harness/precommit` 拦截非脚本作者的修改）。
- **内容不变不提交**：看板里不写生成时间和提交号，只写"来源最近一次更新"，否则每轮都会产生一个无意义提交。
- **只读副本 + reset**：生成脚本永远不在副本里留改动，网络断了就用旧数据并在网页上标出警告。
- **只用标准库**：Python 3.9 起，任何机器（包括备机接班时）都能直接跑。

## 配置

复制 `examples/config/board.example.json` 到 `$AGENT_HOME/board/config.json`（或用 `BOARD_CONFIG` 指定）。没有配置文件时全用默认值。

| 字段 | 说明 |
|---|---|
| `github_owner`、`repos`、`context_repo` | 读哪些仓库；总看板写在 `context_repo` 里 |
| `home` | 看板根目录，下有 `repos/`、`site/` |
| `timezone` | 时间显示用的时区，默认 `UTC` |
| `owner_label` | 任务板里代表负责人的写法，默认"负责人" |
| `summary_path`、`sources_path`、`waiting_path`、`readme_path` | 各来源/产出文件在 context 仓库里的路径 |
| `git_name`、`git_email` | 自动提交的署名 |
| `dispatch_by_owner` | `{"仓库:任务板路径": "怎么下发"}`：这些板的待领取卡算作要负责人动手 |
| `highlight` | 可选：网页里额外显示某个状态文件的某一节 |
| `site_url` | 可选：网页版地址，写进总看板 |
| `html` | 是否生成网页，默认 `true`；命令行 `--no-html` 也可以关 |
| `bind`、`port` | `serve.py` 绑定地址（默认 `127.0.0.1`；可写具体 IP 或 `"tailscale"`）和端口 |

环境变量：`BOARD_HOME`、`BOARD_CONFIG`、`BOARD_NO_FETCH=1`、`BOARD_NO_PUSH=1`、`BOARD_GIT_NAME`（多台机器都可能生成时区分署名）。

GitHub 读写用本机已有的认证（钥匙串 / credential helper），网页和配置里没有任何密钥。

## 安装

```bash
mkdir -p ~/agent-harness/board
cp examples/config/board.example.json ~/agent-harness/board/config.json   # 按需改
bash harness/board/install.sh            # 定时生成 + 网页服务
bash harness/board/install.sh --no-serve # 只生成总看板
```

调试（不拉取、不推送，只在副本里写）：

```bash
BOARD_NO_FETCH=1 BOARD_NO_PUSH=1 BOARD_HOME=/tmp/board-test python3 harness/board/build.py
```

## 停止

```bash
bash harness/board/uninstall.sh          # 停用并删除定时项
bash harness/board/uninstall.sh --purge  # 再删仓库副本、网页和日志
```

停掉以后总看板就停在最后一次生成的样子。
