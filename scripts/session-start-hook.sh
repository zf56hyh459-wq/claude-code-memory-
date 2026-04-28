#!/usr/bin/env bash
# SessionStart hook for claude-code-memory
#
# Triggered by .claude/settings.json SessionStart hook config.
# stdout becomes additional system context injected into the new Claude Code
# session — letting it know the latest archive briefs, recent session progress,
# state-file health, and the "look-up-before-answering" protocol reminders.
#
# Total output should stay <8KB to avoid stealing main-context attention.

set -euo pipefail

# ============================================================
# Paths — auto-detect from cwd or honor CCM_PROJECT_ROOT env var
# ============================================================
ROOT="${CCM_PROJECT_ROOT:-$(pwd)}"

# Walk up to find a project root (presence of claude-code-memory.config.json or .claude/)
while [[ "$ROOT" != "/" ]]; do
    [[ -f "$ROOT/claude-code-memory.config.json" || -d "$ROOT/.claude" ]] && break
    ROOT="$(dirname "$ROOT")"
done

# Resolve config (with sensible defaults)
ARCHIVE_DIR="$ROOT/$(jq -r '.archive_dir // "docs/code-archives"' "$ROOT/claude-code-memory.config.json" 2>/dev/null || echo "docs/code-archives")"
INDEX_FILE="$ARCHIVE_DIR/index.md"
[[ -f "$ARCHIVE_DIR/索引.md" ]] && INDEX_FILE="$ARCHIVE_DIR/索引.md"

CODE_INDEX="$ROOT/$(jq -r '.code_session_index_file // "docs/code-archives/recent-sessions.md"' "$ROOT/claude-code-memory.config.json" 2>/dev/null || echo "docs/code-archives/recent-sessions.md")"
STATE_FILE="$ROOT/$(jq -r '.state_file // "docs/state.md"' "$ROOT/claude-code-memory.config.json" 2>/dev/null || echo "docs/state.md")"
INBOX_FILE="$ROOT/$(jq -r '.inbox_file // "docs/inbox.md"' "$ROOT/claude-code-memory.config.json" 2>/dev/null || echo "docs/inbox.md")"
IMPROVEMENTS_FILE="$ROOT/$(jq -r '.improvements_file // "docs/improvements.md"' "$ROOT/claude-code-memory.config.json" 2>/dev/null || echo "docs/improvements.md")"

cat <<'EOF'
=== Cross-session context (auto-injected by claude-code-memory SessionStart hook) ===

> The following is maintained automatically by claude-code-memory's launchd jobs
> + the daily code-session-index generator. It lets you answer continuity
> questions without first having to ask "what did we do last time?". Three
> blocks below in priority order: (1) recent archive briefs (2) recent session
> "last progress" lines (3) state-layer health & reminders.

EOF

# ============================================================
# 1. Latest 2 archive briefs
# ============================================================
echo "## Recent archives (briefs)"
echo ""
if [[ -f "$INDEX_FILE" ]]; then
    grep -E "^- [0-9]{4}-[0-9]{2}-[0-9]{2} \| Code \|" "$INDEX_FILE" | head -2 | \
    while IFS= read -r line; do
        date=$(echo "$line" | awk -F' \\| ' '{gsub(/^- /, "", $1); print $1}')
        fname=$(echo "$line" | awk -F' \\| ' '{print $3}')
        keywords=$(echo "$line" | awk -F' \\| ' '{print $4}')
        rest=$(echo "$line" | awk -F' \\| ' '{print $5}')
        brief=$(echo "$rest" | sed -E 's/ \[uuid:[0-9a-f]+\]$//')
        echo "**$date — $fname**"
        echo "- keywords: $keywords"
        echo "- brief: $brief"
        echo ""
    done
else
    echo "(archive index not yet present — auto-archive may not have run)"
    echo ""
fi

# ============================================================
# 2. Code daily session index — latest 3 entries
# ============================================================
echo "## Recent 3 sessions (last progress)"
echo ""
if [[ -f "$CODE_INDEX" ]]; then
    grep -E "^- \`[0-9]{2}:[0-9]{2}" "$CODE_INDEX" | head -3 | sed 's/^/  /'
    echo ""
else
    echo "(daily session index not yet generated)"
    echo ""
fi

# ============================================================
# 3. State layer snapshot + freshness check
# ============================================================
echo "## State layer snapshot"
echo ""
if [[ -f "$STATE_FILE" ]]; then
    echo "**In progress:**"
    awk '/^## (In progress|进行中)/{flag=1;next} /^## /{flag=0} flag' "$STATE_FILE" | grep -E "^- " | head -6
    echo ""
    echo "**Open items:**"
    awk '/^## (Open items|待推进)/{flag=1;next} /^## /{flag=0} flag' "$STATE_FILE" | grep -E "^- " | head -6
    echo ""
    last_progress_date=$(awk '/^## (Last progress|上次推进)/{flag=1;next} flag && /^[0-9]{4}-[0-9]{2}-[0-9]{2}/{print substr($0,1,10);exit}' "$STATE_FILE")
    if [[ -n "$last_progress_date" ]]; then
        today=$(date +%Y-%m-%d)
        latest_archive_date=$(grep -oE "^- 20[0-9]{2}-[0-9]{2}-[0-9]{2} \| Code" "$INDEX_FILE" 2>/dev/null | head -1 | grep -oE "20[0-9]{2}-[0-9]{2}-[0-9]{2}")
        if [[ -n "$latest_archive_date" && "$latest_archive_date" > "$last_progress_date" ]]; then
            archive_days=$(( ( $(date -j -f "%Y-%m-%d" "$latest_archive_date" +%s 2>/dev/null || date -d "$latest_archive_date" +%s) - $(date -j -f "%Y-%m-%d" "$last_progress_date" +%s 2>/dev/null || date -d "$last_progress_date" +%s) ) / 86400 ))
            echo "WARNING: state file is stale — latest archive $latest_archive_date but Last-progress is $last_progress_date (gap: $archive_days days)"
            echo "   Recommendation: ask the user whether to manually flow new archives into state, or run \`archive-to-state.py --since $last_progress_date\`"
            echo ""
        else
            echo "State Last-progress: $last_progress_date (current)"
            echo ""
        fi
    fi
fi

if [[ -f "$INBOX_FILE" ]]; then
    echo "**Inbox most recent entry:**"
    # Stop at next `## ` heading OR `---` separator (both are valid section breaks)
    awk '/^## (Last execution|最近一次执行)/{flag=1;print;next} flag && (/^---$/ || /^## /){flag=0} flag' "$INBOX_FILE" | head -6
    echo ""
fi

if [[ -f "$IMPROVEMENTS_FILE" ]]; then
    echo "**Open improvements (top 5):**"
    awk '/^## (In progress|进行中)/{flag=1;next} /^## (Closed|已结项)/{flag=0} flag && /^### [0-9]+\./' "$IMPROVEMENTS_FILE" | head -5 | sed 's/^### /  - /'
    echo ""
fi

# ============================================================
# 4. Missing-archive warning
# ============================================================
echo "## Missing-archive warning"
echo ""
if [[ -f "$CODE_INDEX" && -f "$INDEX_FILE" ]]; then
    recent_uuids=$(grep -oE '\[[0-9a-f]{8}\]' "$CODE_INDEX" | head -5 | tr -d '[]')
    missing=""
    for u in $recent_uuids; do
        if ! grep -q "uuid:$u" "$INDEX_FILE"; then
            missing="$missing $u"
        fi
    done
    if [[ -n "$missing" ]]; then
        echo "Recent sessions still pending archive (next launchd run will pick them up; emergency: run \`auto-archive-session.py --uuid <prefix>\` manually):"
        for u in $missing; do
            echo "  - $u"
        done
        echo ""
    else
        echo "OK: latest 5 sessions all archived"
        echo ""
    fi
else
    echo "(not enough data to check)"
    echo ""
fi

# ============================================================
# 5. Hard protocol reminders
# ============================================================
cat <<'EOF'
## Post-startup protocol (binding, not optional)

1. **Whenever the user says "earlier / last time / I remember / we discussed X / before / previously" or any pronoun referring to past sessions, run query scripts BEFORE answering — never answer from impression alone**:
   - Code session history -> `python3 .scripts/query-code-sessions.py --keyword "<X>"`
   - Chat history (claude.ai exports) -> `python3 .scripts/query-conversations.py --keyword "<X>"`
   - **Use Agent (Explore) subagent**, not direct Read on jsonl, to avoid main-context pollution

2. **If you have not read the full startup-required files (only loaded CLAUDE.md + this hook), Q4-class questions (open items, blocks, in-progress) will be missing a major chunk** — when you encounter such questions, read state.md / inbox / improvements.md first

3. **If this hook showed a "state file is stale" warning above, proactively ask the user whether to flow new archives — do NOT pretend the state layer is current**

EOF

echo "=== Cross-session context block end ==="
