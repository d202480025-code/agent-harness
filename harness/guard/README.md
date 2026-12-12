# 危险命令钩子（guard）

Claude Code 的 PreToolUse 钩子：AI 每次要执行 Bash 命令前先过一遍，不可逆的危险命令直接拦下，并告诉 AI 换什么更安全的做法。

## 做什么

| 类别 | 拦什么 | 怎么放行 |
|---|---|---|
| 不可逆操作（任何目录） | `rm -rf`（含 `-r -f`、`--recursive --force` 等写法）、`git push --force/-f/--force-with-lease/+refspec`、`git push --delete/-d/:branch`、`gh api -X DELETE …refs/heads`、`gh repo delete` | 负责人本人 `touch ~/.claude/allow-once`，放行下一条，文件随即自动删除 |
| 共享仓库整包操作（`shared_repos` 里的仓库） | `git commit -a/--all`、`git add -A/--all/.`、`git stash` | 不放行；按文件名 `git add <文件>` 即可 |
| 自我放行 | 命令里出现放行文件名 | 不放行 |

拦截时退出码 2，理由写到 stderr，Claude Code 会把它回给模型；其他命令退出码 0，不影响正常使用。非 Bash 工具直接放行。

## 为什么这样设计

- **钩子比提示词可靠**：提示词里写"不要强推"，模型偶尔还是会做；钩子在执行前由 harness 强制检查，模型绕不过去。
- **只拦不可逆的**：普通 `rm 单个文件`、普通 `git push` 都放行。拦得太多会让 AI 和人都习惯性绕过，反而失去意义。
- **拦了要给出路**：拒绝理由里直接写替代做法（移到废纸篓、写明确路径、新提交代替强推），AI 通常能自己改道继续。
- **共享仓库单独一类**：多个 AI 窗口共用一个工作副本时，`git add -A` / `commit -a` / `stash` 会把别的窗口没提交的改动一起提交或藏起来，这类事故很难察觉。按文件名提交没有任何代价，所以这一类不设放行。
- **放行必须由人在终端做、且只管一次**：放行文件用完即删；命令里出现放行文件名就拦，防止 AI 给自己放行。

## 配置

`~/.claude/guard.json`（或用环境变量 `GUARD_CONFIG` 指定），格式见 `examples/config/guard.example.json`：

| 字段 | 说明 |
|---|---|
| `allow_once_file` | 放行文件路径，默认 `~/.claude/allow-once` |
| `shared_repos` | 共享仓库的目录名列表；cwd 或命令里出现这些目录名时启用第 2 类检查。不配就不启用 |

## 安装

1. 把本目录放到固定位置（例如 `~/agent-harness/harness/guard/`）。
2. 复制配置：`cp examples/config/guard.example.json ~/.claude/guard.json`，按需改。
3. 把 `settings.example.json` 里的 `hooks` 段合并进 `~/.claude/settings.json`（全局）或项目的 `.claude/settings.json`，`command` 改成 `guard.py` 的实际路径。多个 Claude 账号目录（`CLAUDE_CONFIG_DIR`）各自的 `settings.json` 都要加。
4. 自测：

```bash
python3 guard.py --test "ls -la"                         # 放行
python3 guard.py --test "git push --force origin main"   # 拦截
python3 guard.py --test "git add -A" /path/to/context    # 第 3 个参数当作 cwd
echo '{"tool_name":"Bash","tool_input":{"command":"git push -f"}}' | python3 guard.py; echo $?   # 2
```

## 停止

从 `settings.json` 里删掉对应的 `PreToolUse` 条目即可（新会话生效）。临时放行一条命令用 `touch ~/.claude/allow-once`。
