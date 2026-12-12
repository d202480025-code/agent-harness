#!/bin/bash
# 装提交前检查：拷到 ~/.harness-githooks，设全局 core.hooksPath。每台机器各跑一次，可重复运行。
# 有同目录以外的配置时：HARNESS_PRECOMMIT_CONFIG=<precommit.json 路径> bash install.sh
set -e
D="${HARNESS_HOOKS_DIR:-$HOME/.harness-githooks}"; HERE="$(cd "$(dirname "$0")" && pwd)"; mkdir -p "$D"
cp "$HERE/pre-commit" "$HERE/gitleaks.toml" "$D/"; chmod +x "$D/pre-commit"
[ -n "${HARNESS_PRECOMMIT_CONFIG:-}" ] && cp "$HARNESS_PRECOMMIT_CONFIG" "$D/precommit.json"
command -v gitleaks >/dev/null || [ -x "$HOME/.local/bin/gitleaks" ] || echo "提醒：本机没装 gitleaks，凭据检查会退回内置正则。装法见同目录 README.md"
old="$(git config --global core.hooksPath || true)"
[ -n "$old" ] && [ "$old" != "$D" ] && echo "提醒：原来的全局 core.hooksPath 是 $old，已改为 $D"
git config --global core.hooksPath "$D"
echo "已装：$D/pre-commit"
