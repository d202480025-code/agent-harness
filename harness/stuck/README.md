# 卡住答复（stuck）

## 做什么

执行方（Codex、其他机器上的领活脚本、交互窗口）做任务遇到问题时，把任务板上那一行的状态改成"卡住"，并在任务文件末尾"执行记录"里写清卡在哪。卡住答复每 30 分钟用纯脚本扫一遍各仓库所有 `*任务板*.md`，只有出现**新的**卡住行时，才起一次无头 `claude -p` 去答复：

- 在授权范围内能定的（工程实现、技术绕路、按已有方案和规则就能答的）：在执行记录里追加答复，把状态改成"待领取（已答复）"，执行方会自动重领。
- 涉及科学或业务选择的（目标、边界、数据范围、模型、指标、阈值、验收标准）：不自己定，写进负责该项目的窗口的"待讨论"，任务保持卡住。
- 五类红线（重大财务、证券交易、不可逆删除、正式对外提交或发信、扩大权限），或只有负责人本人能做的（登录、扫码、输密码、线下手续）：写进 context 仓库的"待负责人"一节（最多 3 条），任务保持卡住。
- 标着"负责人暂停"的不动。

这些规则写在提示词里（见 `stuck.py` 的 `prompt_for`），转交去向由配置决定。

## 为什么这样设计

- **没有新卡住不花钱**：扫描是纯脚本。"新"指这一行上次不是卡住，或状态格、执行记录的内容变了（用签名比较）。一轮的所有新卡住合并成一次模型调用。
- **不会自己触发自己**：Claude 跑完后重新扫一遍，把当时仍是卡住的行记成基线，它写的"已转交""已登记"不会在下一轮再触发。
- **分级授权**：能定的直接答，让流水线不停；选择题和红线一律转给人或负责窗口，模型不越权。不确定的按转交处理，不猜。
- **权限收窄**：Claude 只能编辑本次工作目录里的新克隆、跑 git 和只读查看类命令；可选地 ssh 到指定机器只读查看。不跳过权限确认。单次最长 `timeout_s`；同一卡住连续失败 `max_fails` 次后，等它内容变化再试。
- **额度兜底**：可以让它用另一个账号跑（plist 里设 `CLAUDE_CONFIG_DIR`），不占主账号额度；该账号额度用完时，去掉这个变量用默认账号重跑一次。失败时把模型输出最后几行写进日志，熔断器据此认出额度类失败。

## 配置

复制 `examples/config/stuck.example.json` 到 `$AGENT_HOME/stuck/config.json`（或 `--config`、环境变量 `AGENT_STUCK_CONFIG`）。

| 键 | 含义 |
| --- | --- |
| `github_owner`、`remote` | 远端地址模板（`{owner}`、`{repo}`） |
| `repos` | 要扫的仓库 |
| `context_repo`、`rules_hint` | 放总规矩和"待负责人"的仓库；提示词里让 Claude 先读什么 |
| `owner_todo_file`、`owner_todo_section`、`owner_todo_max` | 待负责人文件、节名、最多几条 |
| `discuss_routes`、`discuss_default` | 选择类问题转到哪里：`[{match, target}]`，其余去默认处 |
| `ssh_readonly_hosts` | 允许只读 ssh 查看的主机别名（`~/.ssh/config` 里的），空表示不给 ssh |
| `model`、`effort`、`timeout_s` | 模型、思考强度、单次时限 |
| `max_fails`、`keep_work_days` | 同一签名最多失败次数；工作目录保留天数 |
| `timezone` | 日志和答复里的时间用哪个时区，默认 UTC |
| `commit_trailer` | 提交信息末尾附加的一行（可空） |
| `quota_fallback_default_account` | 副账号额度用完时是否用默认账号重跑 |

任务板格式：Markdown 表格，表头含「编号」「状态」，可选「任务文件」列（形如 `[X-1.md](任务/X-1.md)` 的链接，用来找执行记录）。

## 安装、暂停、撤销

```bash
mkdir -p ~/agent-harness/stuck
cp examples/config/stuck.example.json ~/agent-harness/stuck/config.json   # 改好
python3 harness/stuck/stuck.py --dry     # 只列出新卡住，不起 Claude、不记基线
bash harness/stuck/install.sh            # 装 launchd 项 com.example.harness.stuck；装过熔断器会自动重新套上
```

- 运行目录 `$AGENT_HOME/stuck/`：`repos/`（只读副本）、`work/`（每次答复一个新克隆）、`state.json`（基线）。
- 日志 `$AGENT_HOME/logs/stuck/`：`stuck-年-月.log` 每轮一行，`claude-时间.log` 是每次答复的提示词和输出。
- 暂停：`touch ~/agent-harness/stuck/PAUSE`（`~/agent-harness/PAUSE` 全体暂停也认）；删掉即恢复。
- 撤销：`bash harness/stuck/uninstall.sh`，再按需删 `~/agent-harness/stuck`。

## 自测（本地裸仓，不碰远端）

```bash
T=/tmp/stuck-test; mkdir -p $T
for r in context workhub; do
  git init -q --bare $T/$r.git
  git clone -q $T/$r.git $T/edit-$r && git -C $T/edit-$r commit -q --allow-empty -m init && git -C $T/edit-$r push -q origin HEAD
done
cd $T/edit-context
mkdir -p 设备/任务
printf '| 编号 | 任务 | 任务文件 | 执行方 | 状态 |\n|---|---|---|---|---|\n| T-1 | 自测 | [T-1.md](任务/T-1.md) | 测试，不领 | 卡住 |\n' > 设备/任务板.md
printf '# T-1\n\n## 执行记录\n\n- 卡住：日志目录用哪个？\n' > 设备/任务/T-1.md
git add -A && git commit -qm 假卡住 && git push -q origin HEAD
python3 <仓库>/harness/stuck/stuck.py --dry --home $T/home --logdir $T/logs --remote "file://$T/{repo}.git"
```

去掉 `--dry` 会真的起 Claude 并推到本地裸仓。
