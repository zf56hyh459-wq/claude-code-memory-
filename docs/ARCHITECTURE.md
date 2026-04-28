# Architecture deep-dive

This document explains the design rationale, the key insights that shaped the
system, and the trade-offs taken.

## The core insight: static vs dynamic, by time horizon

There are two ways to give a fresh agent context about past sessions:

1. **Static injection**: load a pre-prepared digest at session start (`SessionStart` hook, `CLAUDE.md`-driven reads)
2. **Dynamic query**: when the user mentions past topics, the agent runs a search script

A naive system picks one. This system uses **both**, divided by time horizon:

| Time horizon | Recommended layer | Why |
|---|---|---|
| Recent few days (high-frequency continuation) | Static | Saves the cost of typing a query line every time you continue work |
| Few weeks (medium-term state) | Static (state file, inbox, improvements) | Same — these are the "live state" of the project |
| Few months and older | Dynamic | Static can't fit it all (context window); user mentions specific topics anyway |

### Why this matters

Pure dynamic query has a hidden cost: **interrupting your work flow**. When you're focused on a coding task and have to stop to type "look up what we decided about X yesterday", the cognitive context switch is expensive. Static injection eliminates that for the high-frequency case.

Pure static injection hits a wall: the context window is finite. You can't load everything from the past three months at every session start without drowning in noise.

The two-layer design optimizes for the most common patterns: **recent stuff is automatic, deep history is on-demand**.

## Design decisions

### Why `claude -p sonnet` for archives, not Haiku

Trade-off: cost vs fidelity. Haiku is ~1/5 the cost but loses subtle reasoning. Cross-session memory is the foundation of every future session — paying $0.50/archive for higher fidelity is correct here.

### Why not embeddings / vector search

Two reasons:
1. The dataset is too small (typical user has 10s-100s of sessions, not millions). Naive grep + structured prompts beat embeddings at this scale.
2. The user already knows what they're searching for when they query. Semantic similarity adds little when the user can just type the keyword.

If/when datasets grow to thousands of sessions, embeddings become valuable. Future work.

### Why launchd, not a daemon process

- launchd is macOS-native, no extra process management
- Sessions are bursty (heavy work then idle); launchd's "wake up on schedule" matches this naturally
- A daemon process holding state in memory is overkill for a 4×/day job

Linux equivalent will be systemd timers (TBD).

### Why prepend-only state.md updates (not edit existing sections)

The state file has multiple structured sections (Completed, In Progress, Open Items, Decision Log). Asking an LLM to "merge new content into the right section" is high-risk:
- Hallucination: LLM adds entries to wrong sections
- Duplication: LLM doesn't notice existing similar entries
- Format drift: LLM rewrites your formatting style

So `archive-to-state.py` only **prepends** a new "Last progress" entry. The user manually promotes that content to the structured sections when ready. Lower automation, but predictable safety.

### Why importance threshold (>=8 user turns, etc.)

Without filtering, every test session ("hey claude, are you there?") would generate a noisy archive. Threshold tunes for: signal-bearing sessions only.

You'll occasionally lose a small-but-important session. Manual `auto-archive-session.py --uuid <prefix>` handles those.

### Why SessionStart hook output is ~6KB

Trade-off:
- Larger output = more context loaded = more "knows things" but also more attention dilution and token cost
- Smaller output = cheap startup but loses Q4 (open items / state) information

6KB is the empirical sweet spot from testing on a single project. Tuned by what the eval prompt scores.

## Files and responsibilities

```
.scripts/
├── _config.py              # Loads claude-code-memory.config.json + env overrides
├── auto-archive-session.py # Reads jsonl → calls claude → writes -Code.md + index
├── archive-to-state.py     # Reads new -Code.md → calls claude → prepends state.md
├── query-code-sessions.py  # Search jsonl by keyword/date/uuid (for /recall)
├── query-conversations.py  # Same but for Chat exports
└── session-start-hook.sh   # Reads index, state, inbox → outputs ~6KB context block

docs/
├── state.md               # In progress / Open / Last progress / Decision log
├── inbox.md               # Most recent execution-layer feedback
├── improvements.md        # Open improvement backlog
└── code-archives/
    ├── index.md           # All -Code archives, date-descending
    ├── recent-sessions.md # Daily-generated index (last N sessions, light)
    └── *-Code.md          # One per archived session

.claude/
├── settings.json          # Configures SessionStart hook
└── commands/
    └── recall.md          # /recall slash command

CLAUDE.md                  # Mandatory startup reading + cross-session protocol
claude-code-memory.config.json  # Per-project config

~/Library/LaunchAgents/
├── com.user.claude-code-memory.auto-archive.plist
└── com.user.claude-code-memory.archive-to-state.plist
```

## Failure modes & mitigation

| Failure | Symptom | Mitigation |
|---|---|---|
| Claude API down at archive time | launchd job fails | launchd retries on next schedule; manual `--uuid` rerun if urgent |
| Archive prompt produces invalid output | Parse error in script | Raw output saved to `/tmp/auto-archive-debug-<uuid>.md`; can manually fix prompt |
| state.md hand-edited mid-flow | reflow appends to wrong place | `## Last progress` heading is the anchor; as long as that exists, prepend works |
| Two windows open in the same project | Both write to the same archive index | Last-writer-wins; rare in practice; fixable by manual edit if it happens |
| User manually deletes an archive | reflow doesn't notice; uuid stays in `.reflowed-uuids.txt` | Run `archive-to-state.py --since <date>` to force re-flow |
| Project moved/renamed | Claude Code generates a new project slug; old archives orphaned | Manual: copy old archives to new location, run `auto-archive-session.py --since <old date>` |

## Performance & cost

Per archive: ~$0.50-1.00 (sonnet, 90KB prompt, 5KB output).
Per state-flow: ~$0.30-1.00 (depends on N archives merged).

Daily cost for a typical user (1-3 archives/day): **$1-5/day**.
Monthly: **$30-150**. Higher than free, but trivial compared to the time saved.

If cost is a concern, drop `claude_model` to `haiku` in config — quality drops noticeably for "Why it changed" reasoning, but saves ~5×.

## Roadmap

- [ ] Linux support (systemd timer + bash compat fixes)
- [ ] Windows support (Task Scheduler)
- [ ] Multi-project shared scripts directory (single source of truth)
- [ ] Smarter importance detection (semantic — currently turn-count based)
- [ ] Auto-update topic index from new archives
- [ ] Eval framework (so users can run their own A/B tests)
- [ ] CLI for manual `/recall` outside Claude Code
