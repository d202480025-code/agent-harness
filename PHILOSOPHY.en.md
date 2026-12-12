# Design Philosophy

[中文](PHILOSOPHY.md)

This harness is a multi-agent system one person built from a few ordinary subscriptions (Claude, ChatGPT/Codex, Gemini) and a handful of spare machines. It has no central server, no database and no web UI of its own. All coordination goes through markdown files in a private GitHub repository, and all execution is handed to off-the-shelf command-line agents.

This page explains why. Each section states what we do, then the trade-off.

---

## 1. Stand on the shoulders of others first

Before writing anything we read the existing multi-agent frameworks and products. The conclusion: **each has something worth borrowing, and none could be used as-is.** The reason is mostly the same. They are either SDKs that call model APIs inside one process, or apps with one server per machine. Our constraints are heterogeneous CLI agents, billed by subscription, spread across several machines, with no always-on service in the middle.

Every row below was checked against the original page (December 2026).

| Project | Core pattern | What we borrowed | Why we did not use it directly |
|---|---|---|---|
| [Microsoft AutoGen](https://github.com/microsoft/autogen) → [Agent Framework](https://github.com/microsoft/agent-framework) | AutoGen had three layers: an event-driven Core, group-chat AgentChat, and Extensions. The repo is archived and points to its successor, Agent Framework (graph workflows with checkpointing, human-in-the-loop, time travel). | A small set of named patterns (sequential, concurrent, handoff, group); "every task card is a resumable checkpoint". | SDKs call model APIs from your own process; they cannot drive Claude Code / Codex / Gemini CLI sessions running on subscriptions. AutoGen itself is no longer maintained. |
| [CrewAI](https://docs.crewai.com/en/introduction) | A Flow owns deterministic process and state; a Crew is a team of role-playing agents running [sequentially or hierarchically](https://docs.crewai.com/en/concepts/processes), where a manager delegates and reviews output. | **Separate deterministic orchestration from autonomous work**: claiming, leases and the breaker are plain scripts; only the work on a card goes to an agent. A manager reviewing against criteria maps to our acceptance criteria on each card. | In-process Python framework; its agents are prompts plus tools, not external CLIs with their own sessions, quotas and sandboxes; no multi-machine or git-native state. |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/persistence) | Graph state is checkpointed every step (per thread_id). Calling [`interrupt()`](https://docs.langchain.com/oss/python/langgraph/interrupts) in a node pauses and waits indefinitely; `Command(resume=...)` continues, and the node re-runs from the top. | **A red-line approval is an interrupt**: the card stops at "blocked (owner must decide)", its state is in git, it waits indefinitely and resumes with the human's answer. Also two disciplines: steps that may re-run must be idempotent; short-term (per card) and long-term (shared) memory are separate. | Needs a checkpointer database and one runtime that owns the graph. Our "nodes" are long-lived CLI sessions on different machines, and git already is the checkpoint log. |
| [Cognition: Don't Build Multi-Agents](https://cognition.com/blog/dont-build-multi-agents) | Two principles: share full context, not just messages; "actions carry implicit decisions", so parallel agents with different assumptions produce conflicting results. Recommends a single-threaded agent by default, plus a dedicated compression model for long tasks. | Handoff files carry **decisions and reasons**, not just "done"; parallel cards get **non-overlapping write scopes** (one writer per page); nightly "dreaming" is our compression model. | Devin is a closed hosted product. The post argues against exactly our kind of parallel design, so we read it to understand the risks, not to copy it. |
| [OpenHands](https://github.com/All-Hands-AI/OpenHands) | Agent Canvas: a self-hosted console connected to several Agent Servers (laptop, VM, cloud), running its own agent or Claude Code, Codex, Gemini CLI; optional Docker container per conversation; a separate automation server for schedules and webhooks. | Treat each machine as a switchable executor; each card runs in an isolated workspace so failures leave no half-done state. | Every host needs a running Agent Server plus a web front end: a central-server model. We deliberately use only git and scheduled polling. |
| [stablyai/orca](https://github.com/stablyai/orca) | A desktop "agent IDE" that runs a fleet of CLI agents (Claude Code, Codex, Cursor, OpenCode, …) on your own subscriptions. A coordinator agent splits work and dispatches workers, one git worktree each; state lives in local SQLite. | Memory as **editable markdown files**; agents triggered by schedule or event; usage tracking across accounts (like our quota rotation). Reading its source we saw that a worker's "done" report is checked only against the dispatch id, not against whether the code actually reached downstream. That is why we insist on acceptance criteria on every card with a re-check the reviewer runs independently. | State lives inside the Orca app and its server, not in a git repo anyone can read and audit. It is GUI-first with a single coordinator; we did not find warm standby or owner-only red lines [Claude Opus 5.5 inference]. |
| [T3 Code](https://github.com/pingdotgg/t3code) | One local server runs the agents; desktop, web and mobile clients share the same threads; each thread can have its own worktree; switch model mid-thread or hand a thread to another agent; uses existing subscriptions. | "Switch engine on the same card": when Codex is out of quota, the same card continues on Gemini or Claude. | An interactive control surface, one server per machine; no task board, leases or autonomous cross-machine claiming. |
| [Anthropic: multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system) | Orchestrator-worker: a lead agent plans and runs 3–5 subagents in parallel, each with its own context, returning condensed findings. Beat single-agent by 90.2% on their internal eval at roughly 15× the tokens of chat. Subagents write outputs to external storage and return references. | Each card states **objective, output format, tool and source guidance, task boundaries**; effort is scaled explicitly to task size; **pass file paths and commit ids, not content**. The token cost is also why every scheduled role here is "script checks first, model only on change". | An API-level system inside one product with one model vendor: a pattern to copy, not software to install. The post itself notes coding has fewer truly parallel tasks than research. |
| [Anthropic: Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) | Workflows (fixed code paths) vs agents (model directs the process); five patterns; start simple, pause at checkpoints for human feedback, set stopping conditions. | Our breaker and red lines are its "stopping conditions plus human checkpoints"; workflows first, agents only where autonomy is needed. | Guidance, not software. |
| [Generative Agents (Park et al., 2023)](https://arxiv.org/abs/2304.03442) | Memory stream (complete natural-language record), reflection (periodically distilling memories into higher-level insights), retrieval-based planning; ablations show all three matter. | **Dreaming**: raw transcripts are the memory stream; the nightly run distils them into rules and state, each linked back to its source. | Research, not an engineering framework. |
| [MemGPT](https://arxiv.org/abs/2310.08560) / [Letta](https://github.com/letta-ai/letta) | "Virtual context management" modelled on OS memory tiers, paging data in and out. | Explicit hot memory (README and board, always loaded) vs cold memory (archives, searched on demand). | A stateful-agent platform with its own service. |
| [Claude Code subagents](https://code.claude.com/docs/en/sub-agents) and [hooks](https://code.claude.com/docs/en/hooks) | Subagents are markdown files with YAML front matter, each with its own context, tool allow-list and model. Hooks intercept events such as PreToolUse; only exit code 2 or deny blocks. **A crashing or timed-out hook lets the action through by default** unless set to fail closed. | The dangerous-command hook (`harness/guard`). Because hooks fail open by default, red lines are enforced by permission settings plus process, with the hook as an extra layer. | It is one of our execution engines, not the coordination layer. |
| [Vibe Kanban](https://github.com/BloopAI/vibe-kanban), [claude-squad](https://github.com/smtg-ai/claude-squad) | A kanban board for CLI agents (each workspace gets a branch, terminal and dev server); one tmux session plus one worktree per task. | One isolated workspace per card. Vibe Kanban's README says it is sunsetting, a reminder to **keep the board as markdown in git, so it outlives any tool.** | Single machine, interactive; no shared board or leases. |

**Where we sit**: all of the above can wrap heterogeneous CLI agents or subscription quota, but each keeps state inside its own app or server. We found no existing project that uses git as a cross-machine coordination bus with leases and owner-only red lines, so that is the only layer we built. Everything else (execution engines, subagents, hooks, worktrees) is off the shelf.

---

## 2. Memory: the repo is the single source of truth

- **One private context repo is the single source of truth.** Each agent's built-in memory (Claude Code memory, ChatGPT memory) is only a cache; on conflict the repo wins. Switching model, vendor or machine loses nothing, and every agent reads the same thing.
- **Layered by rate of change**: identity almost never changes, rules change occasionally, project state changes daily (generated by script, never hand-edited), the decision log is append-only. At startup an agent reads only the top-level README and board, and the rest on demand. The shorter the top layer, the better it is followed.
- **Raw transcripts live in a separate append-only repo.** The owner's messages are recorded verbatim; they are ground truth for every other layer.
- **Decision log plus rule candidates**: when the owner states a new rule, any session appends the verbatim quote to the decision log, tagged "rule candidate", and does not edit the README. Only the dreaming run writes the README, so the injected layer is not churned by a dozen sessions.
- **Dreaming**: a dedicated agent runs once a day over changes since last time. It corrects notes against raw transcripts, moves recurring rules up and details down, deletes stale statements, spot-checks the ledger, and runs a weekly 5-question self-test (including one question whose answer is not in the repo, to see whether it makes things up). This is the "reflection" of Generative Agents and the "compression model" Cognition describes.
- **Three kinds of rules**: *floor* rules never retire; *preference* rules change only when the owner says so; *patch* rules compensate for a specific model weakness, must state what they guard against, and are retired when evidence shows the model no longer fails that way. Otherwise rules only grow until nobody can read them all.
- **Everything an AI writes is tagged with the model.** Some mistakes are specific to one model; without the tag you cannot tell which patch is still needed for whom.

See [docs/memory.md](docs/memory.md).

## 3. GitHub as the multi-agent manager

- **The task board is a markdown table; a task card is a complete prompt.** Executors read only from the repo and depend on no chat context. Web chatbots, CLI agents and humans all read the same file.
- **A git push is a distributed lock.** Claiming a card means changing its status and pushing; the remote accepts only one fast-forward, so the second claimant is rejected, pulls, sees it was taken, and gives up. No service required.
- **Acceptance criteria live on the card.** 2–4 directly checkable criteria per card, at least one a *re-check*: the reviewer ignores the executor's output and re-runs a command that takes under ten minutes. "Done" must come with something verifiable.
- **Handoff files carry the conversation between roles**: the controller handoff (one line per item, deleted when done) and the operator inbox (task, criteria, status and write-back in one section). Files reflect only what is still open; history is in git.
- **Waker**: headless processes claim work on a timer. Interactive sessions do not watch the repo, so the waker calls a model only when it sees a new change, and forwards the claim instruction to the real session in the desktop app. At most two pokes per item, then escalate.
- **Concurrent commits**: one writer per page; on the board, touch only your own row; always `pull --rebase` before pushing and retry on rejection; each card runs in its own clone; on append-only files keep both sides. In practice this keeps conflicts near zero.
- **Cards state resource needs, not machines.** "On demand (8 CPU cores, 16 GB RAM, Codex)": each machine decides from its own capabilities and live load. Naming a machine ties the work to a box that may be busy or offline. In-progress cards hold a lease; expired leases are returned by the patrol.

See [docs/protocol.md](docs/protocol.md).

## 4. Human in the loop

- **Five red lines require the owner personally**: significant money, securities trades, irreversible deletion, formal external submission or sending, and expanding permissions. No agent acts on them, and **"the owner approved" relayed by another session does not count**: the verbatim quote must first be written to the decision log. This comes from a real incident in which one session's message was taken by another as the owner's consent.
- **Ask one thing at a time.** Each decision is prepared as a ready-to-approve item (options listed, recommendation given), at most three a day. For reversible items that touch no red line, state the recommendation and a deadline; **if there is no answer by then, the recommendation is carried out**. Human attention is the most expensive resource in the system.
- **Record words verbatim.** Rules and decisions come from the owner's own words; ambiguous wording is recorded as-is and raised, never interpreted on their behalf.
- **Headless executors never contact the human directly.** When blocked they write to the card's log and change its status; the answer flow or the responsible session answers in the repo. Only red lines and genuine business choices escalate to the person.

See [docs/rules.md](docs/rules.md).

## 5. Saving quota: many subscriptions, many machines

Multi-agent work is token-hungry (Anthropic reports roughly 15× chat). What we do:

1. **Scripts check first; models run only on change.** Claiming, waking, answering blocked cards, patrol and the board call no model in the steady state. With no work, the whole system spends almost nothing.
2. **Match engine and model to the job.** Planning and judgement go to strong reasoning models; recomputation, checking and formatting go to execution-oriented or small models; file-only work goes to engines that cannot run commands; reading and research go to web chatbots' scheduled tasks, which do not consume command-capable quota. With no model on the card, difficulty is guessed from the task title, and reasoning effort likewise.
3. **Fallback order and account rotation.** Execution cards fall back Codex → Gemini → a second Claude account; multiple accounts per engine are used in order; when all are exhausted the card returns to the queue until the reset time. The second Claude account stops taking execution cards above a weekly-usage threshold, leaving room for background roles.
4. **Circuit breaker.** Three consecutive failures for the same reason stop the job and notify once, instead of burning quota on retries. Quota failures (429, usage limit) are counted separately and retried at the reset time the error reports.
5. **No marathon sessions.** Sessions hand off directly to the next stage; the controller speaks only at "ready for the human" or "needs a decision"; each day ends with a handoff note and a fresh session; long sessions are rotated weekly.
6. **Expensive models by the call.** Key judgements get a short session on the strongest model with only the relevant material, closed when done.
7. **Keep machines busy, but on the bottleneck.** Before dispatching ask "who will verify this, and what does it unblock?" Just before a quota reset the rule relaxes: dispatch first, keep output as inventory.

## 6. No single point of failure: warm standby

The controller machine is a single point: the waker, the board and dispatch run there. So a second machine holds a **warm standby**:

- Installed and synced daily, **idle in normal times: no model calls, no quota**. Every script is wrapped in a `gate` that runs only when the takeover flag exists.
- Every five minutes the standby checks the controller's heartbeat. Only if the heartbeat is stale **and** several independent ssh paths fail does it ask the owner "take over?", at most once every six hours.
- **Takeover happens only when the owner personally replies "switch"**, and hand-back only on "switch back". During takeover, if the controller's heartbeat recovers for a while, it asks whether to hand back.
- Red lines still go to the owner during takeover.

Why not fully automatic hot standby: two machines that both think they are the controller would claim and push twice, which is worse than a short outage. The human only has to reply with one word, and telling "really down" from "network blip" is cheapest for a human.

## 7. Principles throughout

- **Fewer rules, more model judgement.** Before adding a review or gate, weigh cost against benefit and do not add it when unsure; prune existing ones by the same test.
- **"Done" comes with verifiable results.**
- **Use what exists.** We wrote only the coordination layer (a few thousand lines of standard-library Python); execution is all off-the-shelf CLIs.
- **One fact, one place.** Everywhere else links to it, so a change is made once.

---

*Written by Claude Opus 5.5 from the author's private system. Descriptions of external projects were checked against the original pages in December 2026.*
