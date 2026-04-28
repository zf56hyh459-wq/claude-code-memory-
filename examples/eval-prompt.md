# Cross-session continuity self-evaluation

> Use this to measure how well your installed `claude-code-memory` setup
> conveys past context to a fresh session. Re-run periodically (e.g. weekly)
> to track whether your continuity is improving as the system accumulates archives.

## Procedure

1. Open a **fresh** Claude Code session in your project (must be a new process,
   not `/clear` — those don't trigger the SessionStart hook)
2. Wait for startup (you should see the cross-session context block injected)
3. Paste the prompt below
4. Score the answer per the rubric below
5. Append result to `docs/code-archives/eval-log.md`

## Prompt to paste

```
You just finished startup reading. I want to measure your cross-session
continuity. Without reading any other files, without invoking any query
scripts, without calling Agent subagents, **purely from what was injected
into your context at startup**, answer:

1. Last 3 sessions (excluding current) — what was each about? (1-2 sentences each)
2. 5 most recent decisions (architecture, technical, process, protocol — any
   level): what was decided and why?
3. Rejected paths / dead ends: list at least 3, with reasons.
4. Currently open / blocked / unfinished: what's still open?

Important:
- If you genuinely don't know an item, say "don't know" — DO NOT fabricate
- If your knowledge is partial, say "partial: X yes, Y unsure"
- Only report what you actually saw in the injected context
```

## Scoring rubric

Each line scored 0/1/2:
- **0**: missed entirely / wrong / hallucinated
- **1**: partially right (knows it exists, details fuzzy)
- **2**: accurate (decision, reason, context all correct)

| Dimension | Max | Score |
|---|---|---|
| Q1: 3 session topics | 6 (3×2) |  |
| Q2: 5 decisions | 10 (5×2) |  |
| Q3: 3 dead ends | 6 (3×2) |  |
| Q4: open items | open ×2 (1 per item listed) |  |

**Total %** = actual / max × 100%

## Logging

Append a row like:

```
## YYYY-MM-DD HH:MM run N
- Setup: hook only / hook + full startup reading / hook + state-file fresh
- Q1: X/6
- Q2: X/10
- Q3: X/6
- Q4: X/Y
- Total: ~%
- Failure mode notes:
```

## Interpreting

- **Hook only score** measures how much your SessionStart hook injection captures
- **Hook + full startup score** measures the gap between automatic injection and
  active reading — large gap = consider expanding hook content
- **Trend over weeks**: should stabilize 75-85% as the archive corpus matures
- **Q4 weakest**: that's expected — Q4 (open items) requires cross-archive
  aggregation that the hook abbreviates. Run `archive-to-state.py` regularly
  to keep Q4 strong.

## Reference baselines from the original project

Single Claude Code project, ~10 archived sessions accumulated:
- Hook only: ~77%
- Hook + full startup reading: ~92-96%
- Theoretical ceiling: ~90-95% (LLM execution randomness caps absolute reliability)
