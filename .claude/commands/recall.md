---
description: Search past Code or Chat sessions for a keyword or date
---

User wants to look up history: `$ARGUMENTS`

**Hard constraint**: Use Agent (Explore subagent) to call the scripts below.
Don't Read jsonl directly in the main context (single jsonl can be >10MB).

In the subagent, **search BOTH paths in parallel**:

1. **Code session history** (this machine's jsonl):
   ```bash
   python3 .scripts/query-code-sessions.py --keyword "$ARGUMENTS" --turns 2
   ```
   If `$ARGUMENTS` looks like a date (YYYY-MM-DD), prefer:
   ```bash
   python3 .scripts/query-code-sessions.py --date "$ARGUMENTS"
   ```

2. **Chat session history** (claude.ai exports, auto-scans all `data-*` exports):
   ```bash
   python3 .scripts/query-conversations.py --keyword "$ARGUMENTS" --turns 2
   ```

When the subagent returns:
- For each hit, return only a 200-400 char summary, tagged with `[source: Code uuid:xxxxxxxx]` or `[source: Chat YYYY-MM-DD title]`
- **Do NOT dump full original text back into the main context** (anti-pattern)
- If neither path hits, say plainly "no matches for `$ARGUMENTS` in the system" — don't fabricate

After receiving the subagent summaries, answer the user's actual question.
