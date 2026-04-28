#!/usr/bin/env bash
# claude-code-memory uninstaller
#
# Usage:
#   bash uninstall.sh [--project-root /path]
#
# Removes:
#   - launchd jobs
#   - <project>/.scripts/{auto-archive-session.py,archive-to-state.py,query-code-sessions.py,session-start-hook.sh,_config.py}
#   - <project>/.claude/commands/recall.md (only this file)
#   - <project>/.claude/settings.json's SessionStart hook entry (warns instead of auto-merging)
#
# Does NOT remove (your data):
#   - docs/code-archives/
#   - docs/state.md / inbox.md / improvements.md
#   - CLAUDE.md
#   - claude-code-memory.config.json

set -euo pipefail

PROJECT_ROOT="$(pwd)"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --project-root) PROJECT_ROOT="$2"; shift 2 ;;
        *) echo "unknown flag: $1" >&2; exit 1 ;;
    esac
done
PROJECT_ROOT="$(cd "$PROJECT_ROOT" && pwd)"
echo "Uninstalling from: $PROJECT_ROOT"

# launchd
LAUNCH_DIR="$HOME/Library/LaunchAgents"
for plist in com.user.claude-code-memory.auto-archive com.user.claude-code-memory.archive-to-state; do
    TARGET="$LAUNCH_DIR/$plist.plist"
    if [[ -f "$TARGET" ]]; then
        launchctl unload "$TARGET" 2>/dev/null || true
        rm "$TARGET"
        echo "  - removed $plist"
    fi
done

# scripts
for f in auto-archive-session.py archive-to-state.py query-code-sessions.py session-start-hook.sh _config.py; do
    [[ -f "$PROJECT_ROOT/.scripts/$f" ]] && rm "$PROJECT_ROOT/.scripts/$f" && echo "  - removed .scripts/$f"
done

# slash command
[[ -f "$PROJECT_ROOT/.claude/commands/recall.md" ]] && rm "$PROJECT_ROOT/.claude/commands/recall.md" && echo "  - removed .claude/commands/recall.md"

# settings
SETTINGS_FILE="$PROJECT_ROOT/.claude/settings.json"
if [[ -f "$SETTINGS_FILE" ]] && grep -q "session-start-hook.sh" "$SETTINGS_FILE"; then
    echo ""
    echo "  WARNING: $SETTINGS_FILE still contains the SessionStart hook reference."
    echo "  Edit manually to remove it (or delete the file if it has no other content)."
fi

cat <<EOF

==== DONE ====

Your data is preserved:
  - $PROJECT_ROOT/docs/code-archives/  (your archives)
  - $PROJECT_ROOT/docs/state.md
  - $PROJECT_ROOT/CLAUDE.md
  - $PROJECT_ROOT/claude-code-memory.config.json

Delete those manually if you want a clean slate.
EOF
