# 提交前检查（precommit）

全局 git pre-commit 钩子，装在每台机器的 `~/.harness-githooks/`，由 `git config --global core.hooksPath` 指过去。人和 AI 的每一次提交都会先过它。

## 做什么

| 检查 | 范围 | 说明 |
|---|---|---|
| 凭据 | 所有仓库 | 装了 [gitleaks](https://github.com/gitleaks/gitleaks) 就用它（一百多种内置规则 + `gitleaks.toml` 里补充的两条），没装时退回脚本内置的正则（GitHub/AWS/Google/Slack 令牌、`sk-` 密钥、私钥、age 私钥、带 token 的订阅链接、写死的口令等） |
| 生成文件 | 有 `context_marker` 文件的仓库 | `generated_files` 里的文件只允许指定作者提交，例如总看板只允许"看板脚本"（见 `harness/board`） |
| 决策日志来源标记 | 同上 | 决策日志新增条目必须带来源标记，例如 `[Claude Opus 记录]`、`[GPT Codex 实测]`、负责人原话 |

没通过时列出问题、退出码 1。检查通过后会接着跑仓库自己的 `.git/hooks/pre-commit`（全局 `hooksPath` 会盖住它，这里补上）。

## 为什么这样设计

- **全局钩子**：多台机器、多个 AI、很多仓库，挨个仓库装钩子一定会漏。全局 `core.hooksPath` 一次装好，新克隆的仓库自动生效。
- **凭据用 gitleaks、正则兜底**：自己写的正则覆盖面有限；gitleaks 规则多、维护活跃。但不是每台机器都装得上，所以保留内置正则，保证至少有基本防护。
- **生成文件只认脚本作者**：生成文件被手改后，下一轮生成会把手改覆盖掉，改的人还以为改成功了。直接在提交时拦下，提示去改来源。
- **决策日志要标来源**：多个模型和人一起写同一份日志，事后要能分清哪条是人拍板、哪条是模型推断。标记格式用正则配置，可以按自己的模型和角色改。
- **人可以绕过**：钩子是防手滑，不是权限控制。确认没问题时 `git commit --no-verify` 或 `AGENT_SKIP_CHECK=1`。AI 是否允许用 `--no-verify`，应当由提示词或 `harness/guard` 之类的钩子另行约束。

## 配置

可选的 `precommit.json`，和 `pre-commit` 放在同一目录（`install.sh` 可以帮你拷过去），格式见 `examples/config/precommit.example.json`：

| 字段 | 说明 |
|---|---|
| `context_marker` | 仓库根目录有这个文件才做第 2、3 项检查，默认 `决策日志.md` |
| `generated_files` | `{"路径": "允许的作者名片段"}`，默认 `{"状态/总看板.md": "看板脚本"}` |
| `decision_log` | 决策日志路径，默认 `决策日志.md` |
| `source_tag_regex` | 来源标记正则 |

环境变量：`AGENT_SKIP_CHECK=1` 跳过；`AGENT_CHECK_RANGE=<范围>` 检查一段提交历史（测试用）。

## 安装

```bash
# 可选：先装 gitleaks（从官方发布页下载，核对 sha256），放到 PATH 或 ~/.local/bin/
bash harness/precommit/install.sh
# 带自定义配置：
HARNESS_PRECOMMIT_CONFIG=/path/to/precommit.json bash harness/precommit/install.sh
```

装之前若已有全局 `core.hooksPath`，脚本会提示原来的值。建议装好后对已有仓库跑一次全量扫描：`gitleaks git -c ~/.harness-githooks/gitleaks.toml .`

## 停止

```bash
git config --global --unset core.hooksPath   # 停用（各仓库自己的 .git/hooks 恢复生效）
```

单次绕过：`git commit --no-verify`。
