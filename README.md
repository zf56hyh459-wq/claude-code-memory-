# claude-code-memory

> **Cross-session memory for [Claude Code](https://github.com/anthropics/claude-code).**
> A new Claude Code session starts cold. This makes it warm — auto-summarize past sessions into structured archives, auto-flow into a state file, and inject a digest at every session start.
>
> Architecture: **static layer for short-term continuity (auto-injected), dynamic layer for deep history (queried on demand).**
> Measured baseline: **77% recall hook-only, 92-96% with full startup reading.**

[中文 README](./README.zh-CN.md)

---

## The problem

Every new Claude Code session is a blank slate:

- Doesn't remember what you decided yesterday
- Doesn't remember the dead ends you already ruled out
- Has to be re-briefed every time you open a fresh window
- The user types the same context into every new session

For multi-day projects, this is brutal. You either:
- Maintain a running doc by hand (high friction)
- Resign to "Code starts cold every time" (loses work momentum)

## The solution: two-layer memory

```
┌─────────────────────────────────────────────────────────────────┐
│  Static layer (auto-injected, no typing)                         │
│  ├── auto-archive: launchd 4×/day → -Code.md archives           │
│  ├── archive-to-state: launchd 1×/day → state.md auto-fresh     │
│  └── SessionStart hook: every new session → context injected    │
├─────────────────────────────────────────────────────────────────┤
│  Dynamic layer (on-demand, when you mention "earlier / last time")│
│  ├── query-code-sessions.py — search past Code session jsonl    │
│  ├── query-conversations.py — search Chat (claude.ai) exports   │
│  └── /recall slash command — one-key parallel search            │
└─────────────────────────────────────────────────────────────────┘
```

**Static** handles the everyday case (yesterday/last week). It runs in the background, costs you nothing.
**Dynamic** handles the long tail (months ago / specific keyword). You invoke it when you need it.

## Install (macOS, 30 seconds)

```bash
git clone https://github.com/<your-account>/claude-code-memory.git
cd claude-code-memory
bash install.sh --project-root /path/to/your/project
```

That's it. The installer:
- Copies scripts to `<project>/.scripts/`
- Drops `CLAUDE.md`, `docs/state.md`, `docs/inbox.md`, `docs/improvements.md` (skipped if they exist)
- Generates `claude-code-memory.config.json`
- Installs the SessionStart hook into `.claude/settings.json`
- Registers two launchd jobs (`auto-archive`, `archive-to-state`)
- Runs a dry-run validation

Open a fresh Claude Code window in your project — you'll see the cross-session context block injected at startup.

## How it works (3-minute read)

### auto-archive-session.py

Runs 4×/day (configurable). Scans `~/.claude/projects/<your-project-slug>/*.jsonl`. For each session that:
- Hasn't been archived yet (uuid not in archive index)
- Isn't currently active (last activity > 2h ago — configurable)
- Is "important" (>=8 user turns AND >=15 min OR >=3 files modified)

...it calls `claude -p --model sonnet` with a structured prompt. Output: a markdown archive at `docs/code-archives/YYYY-MM-DD-<topic>-Code.md` with sections:

```markdown
# 2026-04-27 Topic name

Core: **One-sentence summary**.

## 1. First topic discussed
**Setup**: Initial state
**Evolution**: How the discussion evolved
**Conclusion**: What was decided
**Why it changed**: Key insight

## 2. Second topic
...

## Open items
- ...

## Rejected paths / dead ends
- ...
```

Index is updated, deduplicated by uuid, kept date-descending.

### archive-to-state.py

Runs 1×/day at 04:00 (after auto-archive). For new (un-flowed) archives, calls `claude -p` to merge them into a single new "Last progress" entry, prepended to `docs/state.md`. Idempotent via `.scripts/.reflowed-uuids.txt`.

**Safety**: only prepends a new entry; does NOT modify existing `Completed`, `In progress`, `Open items`, `Decision log` sections. You manually promote prepended content if you want it in the structured sections.

### session-start-hook.sh

Triggered by `.claude/settings.json` SessionStart hook. Outputs ~6KB to stdout, which Claude Code injects into the new session. Contents:

1. Latest 2 archive briefs (title + keywords + 1-line summary)
2. Latest 3 sessions (last progress lines from daily index)
3. State layer snapshot (in-progress, open items, last progress freshness check)
4. Inbox latest entry + open improvements top 5
5. Hard protocol reminder ("when user says 'earlier/last time/I remember', run query scripts before answering")

If `state.md` is older than the latest archive, the hook **emits a stale-warning** so the new session knows to ask the user about flowing.

### query-code-sessions.py / query-conversations.py

```bash
python3 .scripts/query-code-sessions.py --keyword "video" --turns 2
python3 .scripts/query-code-sessions.py --date 2026-04-27
python3 .scripts/query-code-sessions.py --uuid 4f259de7  # dump specific session
python3 .scripts/query-code-sessions.py --list

python3 .scripts/query-conversations.py --keyword "..."  # for Chat exports
```

Designed to be invoked from an Agent (Explore subagent) so that returning the result doesn't pollute the main context. The `/recall <keyword>` slash command wraps both into one parallel search.

## Configuration

`claude-code-memory.config.json` at project root. All keys optional, defaults shown:

```json
{
  "archive_dir": "docs/code-archives",
  "state_file": "docs/state.md",
  "claude_bin": "/Users/yourname/.local/bin/claude",
  "claude_model": "sonnet",
  "language": "en",
  "importance": {
    "min_user_turns": 8,
    "min_duration_minutes": 15,
    "min_files_touched": 3,
    "ongoing_grace_hours": 2
  }
}
```

Override at runtime via env vars: `CCM_PROJECT_ROOT`, `CCM_CLAUDE_BIN`, `CCM_CLAUDE_MODEL`, `CCM_LANGUAGE`.

## Measured performance

We tested cross-session continuity by giving a fresh Claude Code session this evaluation prompt:

> Without reading anything else, answer:
> 1. What were the last 3 sessions about?
> 2. What were the 5 most recent decisions and their reasons?
> 3. What were the rejected paths / dead ends?
> 4. What's still open / blocked?

Scoring 0/1/2 per item:

| Setup | Total score |
|---|---|
| **Hook only** (just the SessionStart injection, no extra reading) | **~77%** |
| **Hook + full startup reading** (CLAUDE.md says "read these 10 files") | **~92-96%** |

**Interpretation**: even with just the hook, the new session gets most decisions and rejected paths right. Open items are the weakest dimension (Q4) — that's what `archive-to-state.py` exists to fix by keeping `state.md` fresh.

This was measured on a single project; your mileage will vary. Re-run the eval on your own setup using `examples/eval-prompt.md`.

## Alternatives & how this compares

| Tool | Approach | Different from this |
|---|---|---|
| [Cline Memory Bank](https://github.com/cline/cline) | Maintains structured docs (projectbrief.md, activeContext.md, etc.) | No automated archive→state flow; relies on the agent to write/maintain |
| [Letta](https://github.com/letta-ai/letta) | Agent-managed core/archival memory | Heavier infra; works inside a single agent process, not cross-session |
| [mem0](https://github.com/mem0ai/mem0) | Vector + structured memory layer | API-based; designed for multi-app memory not Code-specific continuity |
| [Claude Code's auto-memory](https://docs.claude.com/en/docs/claude-code/memory) | User/feedback/project facts only | Explicitly excludes conversation content |

This project is **specifically optimized for Claude Code session continuity** — leverages jsonl format, claude CLI, launchd, and SessionStart hook integration that other tools don't.

## Status

- 0.1 (current): tested on macOS, single-user, English + Chinese prompts
- Roadmap:
  - [ ] Linux support (systemd timer instead of launchd)
  - [ ] Windows support (Task Scheduler)
  - [ ] Multi-project shared scripts (single source of truth)
  - [ ] Better importance detection (semantic, not just turn count)
  - [ ] Topic-index auto-update (currently manual)

## License

MIT — see [LICENSE](./LICENSE).

## Contributing

Issues welcome. PRs especially welcome for:
- Linux / Windows support
- Improvements to the archive prompt for non-Code use cases
- Bug fixes / edge cases

This project is solo-maintained on a best-effort basis. No SLA on response times.

## Acknowledgments

Built while exploring how to make Claude Code feel less like "starting from scratch every morning". The two-layer (static + dynamic) architecture emerged from the realization that pure dynamic-query is too costly (workflow disruption) and pure static-injection is too limited (context window).
