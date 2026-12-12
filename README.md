# agent-harness

[中文说明](README.zh-CN.md) · [Design philosophy](PHILOSOPHY.en.md) · [设计哲学](PHILOSOPHY.md)

A small, serverless harness for running **several CLI coding agents (Claude Code, Codex CLI, Gemini CLI) across several machines**, coordinated entirely through markdown files in a private GitHub repository.

- **Git is the bus.** Task boards are markdown tables; a task card is a complete prompt with acceptance criteria. Claiming a card means editing its status and pushing; the remote accepts one fast-forward, so `git push` is the lock.
- **Scripts first, models on change.** Every scheduled role (claiming, waking, answering blocked cards, patrol, board) is plain Python that calls a model only when something actually changed. Idle cost is near zero.
- **Many subscriptions, many machines.** Cards state resource needs, not machine names. Each machine's `poll.py` compares the need to its own capabilities and live load, picks an engine and model by difficulty, and rotates accounts when quota runs out (Codex → Gemini → a second Claude account).
- **Human in the loop where it matters.** Five red-line categories need the owner personally; everything else is asked one question at a time, as a ready-to-approve item, or done by default after a deadline.
- **Memory lives in the repo.** Each agent's built-in memory is just a cache. A daily "dreaming" run consolidates the decision log and raw transcripts into a short injected README.
- **No single point of failure.** A warm standby on a second machine takes over only when the owner replies "switch".

Everything is standard-library Python 3.8+ and shell. No database, no web server, no SDK.

![architecture](docs/architecture.svg)

## What is in here

| Path | What it does |
|---|---|
| [`harness/poll/`](harness/poll/) | Per-machine claimer: scan boards, claim by caps and load, run `claude -p` / `codex exec` / Gemini in a fresh clone, leases, engine fallback, account rotation, overload guard, Windows support |
| [`harness/wake/`](harness/wake/) | Waker: when a handoff file or board row needs an *interactive* session, forward the instruction to that desktop session (max two pokes, then escalate) |
| [`harness/breaker/`](harness/breaker/) | Circuit breaker wrapped around every scheduled job: stop after 3 identical failures, half-open retry, quota errors wait for reset |
| [`harness/stuck/`](harness/stuck/) | Answers newly blocked cards: decide what can be decided, route business choices and red lines to the right place |
| [`harness/ledger/`](harness/ledger/) | Ledger: reads session transcripts hourly and records the owner's verbatim rules and decisions |
| [`harness/patrol/`](harness/patrol/) | Nightly patrol: script checks for stale leases, dead jobs, tripped breakers; model writes a summary only on anomalies |
| [`harness/board/`](harness/board/) | Generates the status board from each project's status header and all task boards |
| [`harness/standby/`](harness/standby/) | Warm standby: gated scripts, heartbeat check, owner-confirmed takeover |
| [`harness/guard/`](harness/guard/) | Claude Code PreToolUse hook blocking dangerous commands (`rm -rf`, force push, …) |
| [`harness/precommit/`](harness/precommit/) | Pre-commit secret scan (gitleaks) for every repo |
| [`skills/dispatch/`](skills/dispatch/) | Agent skill: how to write a task card and dispatch it |
| [`templates/context-repo/`](templates/context-repo/) | Skeleton of the context repo: README with startup/shutdown rules, task board, task card, handoff file, operator inbox, owner queue, decision log |
| [`docs/`](docs/) | [Protocol](docs/protocol.md) · [Rules & red lines](docs/rules.md) · [Roles](docs/roles.md) · [Memory & dreaming](docs/memory.md) |
| [`examples/config/`](examples/config/) | Example config for every component |
| [`scripts/scan_secrets.sh`](scripts/scan_secrets.sh) | Leak scan used before publishing this repo |

## Quick start (one machine, 15 minutes)

1. **Create your context repo.** Make a private GitHub repo (say `your-org/context`) and copy `templates/context-repo/` into it. Edit the README's section 1 (who you are) and section 3 (red lines). Push.
2. **Install the claimer.**
   ```bash
   mkdir -p ~/agent-harness && cp examples/config/poll.example.json ~/agent-harness/config.json
   # edit: github_owner, scan_repos, machine, engines, caps, timezone
   python3 harness/poll/poll.py --dry      # lists the cards it would claim, starts nothing
   ```
3. **Make one card claimable.** In your context repo, the sample `T-01` is already `待领取` (ready) with an on-demand executor. Run `python3 harness/poll/poll.py` once; it should claim T-01, run it in `~/agent-harness/work/`, and push the result with status `待验收` (awaiting review).
4. **Schedule it.** macOS: `harness/poll/install_mac.sh` (launchd, every 5 minutes). Linux: a cron line. Windows: see `harness/poll/windows/`.
5. **Add the rest as you need them**: breaker around every job, waker if you use interactive desktop sessions, stuck-answerer, patrol, board. Each component's README has install and stop instructions. `touch ~/agent-harness/PAUSE` pauses everything.

More machines: install `poll.py` on each with its own `machine` name and `caps`. They coordinate only through the repo.

## Board columns and statuses are in Chinese

The protocol keeps its original Chinese column names (`编号 | 任务 | 任务文件 | 执行方 | 状态 | …`) and status words (`待领取` ready, `进行中` in progress, `卡住` blocked, `待验收` awaiting review, `已验收` accepted). The scripts parse them by name. See [docs/protocol.md](docs/protocol.md) for the full state machine; renaming them means changing the constants at the top of each script.

## Status

This is the sanitized core of a system that has run daily for one person across six machines and three AI subscriptions. It is shared as a reference design; expect to adapt paths, engines and prompts to your setup.

## License

[MIT](LICENSE).
