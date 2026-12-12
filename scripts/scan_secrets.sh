#!/usr/bin/env bash
# Leak scan for this repo (run before every push, and before making it public).
#
#   scripts/scan_secrets.sh [repo_dir]
#
# Four passes; exit code 1 if any pass finds something:
#   1. gitleaks on the working tree (built-in rules + a few extra ones below)
#   2. gitleaks on the full git history (if .git exists)
#   3. generic personal-data patterns: real IPv4 addresses, Tailscale names, e-mail
#      addresses, phone numbers, chat-app ids, absolute home paths
#   4. a PRIVATE denylist of your own names/hosts/repos, read from
#      $HARNESS_DENYLIST or ~/.config/agent-harness/denylist.txt
#      (one extended regex per line, case-insensitive; keep this file OUT of the repo)
# Passes 3 and 4 also check file and directory names.
set -u
ROOT="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$ROOT" || exit 2
DENY="${HARNESS_DENYLIST:-$HOME/.config/agent-harness/denylist.txt}"
SELF="scripts/scan_secrets.sh"
fail=0
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

files() { # tracked files if git repo, else all files; skip .git and this script
  if [ -d .git ]; then git ls-files; git ls-files --others --exclude-standard; else find . -type f -not -path './.git/*' | sed 's#^\./##'; fi \
    | grep -v -x "$SELF" | sort -u
}
files > "$TMP/files"

section() { printf '\n== %s\n' "$1"; }

# ---------- 1/2 gitleaks ----------
cat > "$TMP/gitleaks.toml" <<'EOF'
title = "agent-harness leak scan"
[extend]
useDefault = true
[[rules]]
id = "url-with-token"
description = "URL carrying a token/key query parameter"
regex = '''https?://[^\s"'<>]*[?&](?:token|key|sub|password|passwd|secret)=[A-Za-z0-9_\-]{12,}'''
keywords = ["token=", "key=", "sub=", "password=", "passwd=", "secret="]
[[rules]]
id = "tailscale-auth-key"
description = "Tailscale auth key"
regex = '''tskey-[A-Za-z0-9\-]{10,}'''
keywords = ["tskey-"]
EOF
GL="$(command -v gitleaks || true)"
section "1. gitleaks (working tree)"
if [ -n "$GL" ]; then
  if "$GL" dir . --config "$TMP/gitleaks.toml" --no-banner --redact -v >"$TMP/gl1" 2>&1; then echo "clean"; else cat "$TMP/gl1"; fail=1; fi
else
  echo "gitleaks not installed (brew install gitleaks) — SKIPPED, treat as failure"; fail=1
fi
section "2. gitleaks (git history)"
if [ -n "$GL" ] && [ -d .git ]; then
  if "$GL" git . --config "$TMP/gitleaks.toml" --no-banner --redact -v >"$TMP/gl2" 2>&1; then echo "clean ($(git rev-list --count HEAD 2>/dev/null || echo 0) commits)"; else cat "$TMP/gl2"; fail=1; fi
else
  echo "no .git yet — skipped"
fi

# ---------- 3 generic patterns ----------
section "3. generic personal-data patterns"
# pattern|description ; allowed documentation values are filtered afterwards
# one pattern per line: <description><TAB><extended regex>
printf '%s\t%s\n' \
  "IPv4 address" '\b([0-9]{1,3}\.){3}[0-9]{1,3}\b' \
  "Tailscale MagicDNS name" '[a-z0-9-]+\.ts\.net' \
  "e-mail address" '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' \
  "mainland phone number" '(^|[^0-9])1[3-9][0-9]{9}([^0-9]|$)' \
  "Feishu/Lark id" '\b(oc|ou|on|cli)_[0-9a-f]{16,}\b' \
  "macOS home path" '/Users/[A-Za-z0-9._-]+' \
  "Linux home path" '/home/[A-Za-z0-9._-]+' \
  "Windows home path" 'C:\\Users\\[A-Za-z0-9._-]+' \
  "private key block" '-----BEGIN [A-Z ]*PRIVATE KEY-----' > "$TMP/generic"
ALLOW='127\.0\.0\.1|0\.0\.0\.0|192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|255\.255\.|100\.64\.0\.0/10|example\.(com|org|net)|noreply@|@anthropic\.com|/Users/you\b|/home/you\b|/home/user\b|C:\\Users\\you\b|git@github\.com'
g=0
while IFS=$'\t' read -r desc pat; do
  [ -z "$pat" ] && continue
  hits="$(xargs -I{} grep -HnIE -e "$pat" {} < "$TMP/files" 2>/dev/null | grep -vE "$ALLOW" || true)"
  if [ -n "$hits" ]; then echo "-- $desc"; echo "$hits" | head -50; g=1; fi
  names="$(grep -E -e "$pat" "$TMP/files" | grep -vE "$ALLOW" || true)"
  if [ -n "$names" ]; then echo "-- $desc (in file names)"; echo "$names"; g=1; fi
done < "$TMP/generic"
if [ $g -eq 0 ]; then echo "clean"; else fail=1; fi

# ---------- 4 private denylist ----------
section "4. private denylist ($DENY)"
if [ -f "$DENY" ]; then
  grep -vE '^\s*(#|$)' "$DENY" > "$TMP/deny"
  n=0
  while IFS= read -r pat; do
    hits="$(xargs -I{} grep -HniIE -- "$pat" {} < "$TMP/files" 2>/dev/null || true)"
    names="$(grep -iE -- "$pat" "$TMP/files" || true)"
    if [ -n "$hits$names" ]; then
      n=$((n+1)); echo "-- /$pat/"; [ -n "$hits" ] && echo "$hits" | head -20; [ -n "$names" ] && echo "   file names: $names"
    fi
  done < "$TMP/deny"
  if [ $n -eq 0 ]; then echo "clean ($(wc -l < "$TMP/deny" | tr -d ' ') patterns)"; else fail=1; fi
  if [ -d .git ]; then
    section "4b. private denylist over git history"
    m=0
    while IFS= read -r pat; do
      if git log --all -p -i -G "$pat" --format="%h" -- . ":!$SELF" 2>/dev/null | grep -q .; then m=$((m+1)); echo "-- /$pat/ appears in history: $(git log --all -i -G "$pat" --format="%h" -- . ":!$SELF" | tr '\n' ' ')"; fi
    done < "$TMP/deny"
    if [ $m -eq 0 ]; then echo "clean"; else fail=1; fi
  fi
else
  echo "no private denylist found — create one (see header). SKIPPED, treat as failure"; fail=1
fi

section "RESULT"
if [ $fail -eq 0 ]; then echo "PASS"; else echo "FAIL — review the hits above"; fi
exit $fail
