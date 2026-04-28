#!/usr/bin/env bash
# claude-code-memory installer
#
# Usage:
#   bash install.sh                          # install into current directory
#   bash install.sh --project-root /path    # install into specified project
#   bash install.sh --skip-launchd          # don't install launchd jobs
#   bash install.sh --skip-templates        # don't drop CLAUDE.md / state.md / etc.
#
# What it does:
#   1. Validates environment (macOS, Python 3, claude CLI)
#   2. Copies scripts to <project>/.scripts/
#   3. Drops template CLAUDE.md / state.md / inbox.md / improvements.md (won't overwrite existing)
#   4. Generates claude-code-memory.config.json
#   5. Installs launchd plists with paths substituted (macOS only)
#   6. Configures .claude/settings.json with SessionStart hook
#   7. Runs validation (dry-run auto-archive)

set -euo pipefail

PROJECT_ROOT="$(pwd)"
SKIP_LAUNCHD=false
SKIP_TEMPLATES=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        --project-root) PROJECT_ROOT="$2"; shift 2 ;;
        --skip-launchd) SKIP_LAUNCHD=true; shift ;;
        --skip-templates) SKIP_TEMPLATES=true; shift ;;
        -h|--help) sed -n '/^# Usage:/,/^$/p' "$0" | sed 's/^# //; s/^#$//'; exit 0 ;;
        *) echo "unknown flag: $1" >&2; exit 1 ;;
    esac
done

PROJECT_ROOT="$(cd "$PROJECT_ROOT" && pwd)"
echo "Installing claude-code-memory to: $PROJECT_ROOT"
echo ""

INSTALLER_DIR="$(cd "$(dirname "$0")" && pwd)"
SCRIPTS_SRC="$INSTALLER_DIR/scripts"
TEMPLATES_SRC="$INSTALLER_DIR/templates"
LAUNCHD_SRC="$INSTALLER_DIR/launchd"
COMMANDS_SRC="$INSTALLER_DIR/.claude/commands"

# 1/6 validate
echo "1/6 Validating environment..."
if [[ "$(uname)" != "Darwin" ]]; then
    echo "  WARNING: only macOS is supported by this installer (launchd is macOS-specific)."
    echo "  Linux users: scripts work, but you'll need to set up systemd timers / cron yourself."
fi
command -v python3 >/dev/null || { echo "  ERROR: python3 not found" >&2; exit 1; }
CLAUDE_BIN="${CLAUDE_BIN:-$HOME/.local/bin/claude}"
[[ -x "$CLAUDE_BIN" ]] || {
    echo "  ERROR: claude CLI not at $CLAUDE_BIN" >&2
    echo "  Install Claude Code CLI first, or pass CLAUDE_BIN=/path/to/claude bash install.sh" >&2
    exit 1
}
echo "  OK: python3 + claude CLI ($CLAUDE_BIN)"

# 2/6 scripts
echo ""
echo "2/6 Copying scripts to $PROJECT_ROOT/.scripts/..."
mkdir -p "$PROJECT_ROOT/.scripts"
# Use explicit globs (no __pycache__, no *.pyc, no .DS_Store)
for f in "$SCRIPTS_SRC"/*.py "$SCRIPTS_SRC"/*.sh; do
    [[ -f "$f" ]] && cp "$f" "$PROJECT_ROOT/.scripts/"
done
chmod +x "$PROJECT_ROOT/.scripts"/*.{py,sh} 2>/dev/null || true
echo "  OK"

# Slash command
mkdir -p "$PROJECT_ROOT/.claude/commands"
[[ -f "$COMMANDS_SRC/recall.md" ]] && cp "$COMMANDS_SRC/recall.md" "$PROJECT_ROOT/.claude/commands/"

# 3/6 templates
if [[ "$SKIP_TEMPLATES" == "false" ]]; then
    echo ""
    echo "3/6 Dropping templates (won't overwrite existing files)..."
    DOCS="$PROJECT_ROOT/docs"
    mkdir -p "$DOCS/code-archives"
    [[ -f "$DOCS/state.md" ]] || { cp "$TEMPLATES_SRC/state.md.template" "$DOCS/state.md"; echo "  + docs/state.md"; }
    [[ -f "$DOCS/inbox.md" ]] || { cp "$TEMPLATES_SRC/inbox.md.template" "$DOCS/inbox.md"; echo "  + docs/inbox.md"; }
    [[ -f "$DOCS/improvements.md" ]] || { cp "$TEMPLATES_SRC/improvements.md.template" "$DOCS/improvements.md"; echo "  + docs/improvements.md"; }
    [[ -f "$PROJECT_ROOT/CLAUDE.md" ]] || { cp "$TEMPLATES_SRC/CLAUDE.md.template" "$PROJECT_ROOT/CLAUDE.md"; echo "  + CLAUDE.md"; }
else
    echo ""
    echo "3/6 Skipping templates (--skip-templates)"
fi

# 4/6 config
echo ""
echo "4/6 Generating config..."
CONFIG_FILE="$PROJECT_ROOT/claude-code-memory.config.json"
if [[ ! -f "$CONFIG_FILE" ]]; then
    sed "s|/Users/\$(whoami)/.local/bin/claude|$CLAUDE_BIN|g" \
        "$TEMPLATES_SRC/claude-code-memory.config.json.template" > "$CONFIG_FILE"
    echo "  + $CONFIG_FILE"
else
    echo "  - $CONFIG_FILE already exists, leaving as-is"
fi

# 5/6 SessionStart hook
echo ""
echo "5/6 Configuring SessionStart hook..."
mkdir -p "$PROJECT_ROOT/.claude"
SETTINGS_FILE="$PROJECT_ROOT/.claude/settings.json"
if [[ -f "$SETTINGS_FILE" ]]; then
    echo "  WARNING: $SETTINGS_FILE already exists. Manual merge required:"
    echo "    Add the 'hooks.SessionStart' block from $TEMPLATES_SRC/settings.json.template"
else
    sed "s|<PROJECT_ROOT>|$PROJECT_ROOT|g" \
        "$TEMPLATES_SRC/settings.json.template" > "$SETTINGS_FILE"
    echo "  + $SETTINGS_FILE"
fi

# 6/6 launchd
echo ""
if [[ "$SKIP_LAUNCHD" == "false" && "$(uname)" == "Darwin" ]]; then
    echo "6/6 Installing launchd jobs..."
    LAUNCH_DIR="$HOME/Library/LaunchAgents"
    mkdir -p "$LAUNCH_DIR"

    for plist in com.user.claude-code-memory.auto-archive com.user.claude-code-memory.archive-to-state; do
        TARGET="$LAUNCH_DIR/$plist.plist"
        if [[ -f "$TARGET" ]]; then
            launchctl unload "$TARGET" 2>/dev/null || true
        fi
        sed -e "s|<PROJECT_ROOT>|$PROJECT_ROOT|g" \
            -e "s|<HOME>|$HOME|g" \
            "$LAUNCHD_SRC/$plist.plist.template" > "$TARGET"
        launchctl bootstrap "gui/$(id -u)" "$TARGET" 2>&1 | grep -v "already" || true
        echo "  + $plist"
    done
else
    echo "6/6 Skipping launchd"
fi

# Validation
echo ""
echo "==== Validation: dry-run auto-archive ===="
cd "$PROJECT_ROOT"
python3 .scripts/auto-archive-session.py --dry-run 2>&1 | head -15 || true

cat <<EOF

==== DONE ====

Next steps:
  1. Edit $PROJECT_ROOT/CLAUDE.md to describe your actual project
  2. Optionally edit $CONFIG_FILE (paths / model / language)
  3. Close any open Claude Code window in this project, then open a new one —
     you'll see the cross-session context block injected at startup
  4. Verify launchd jobs:
     launchctl list | grep com.user.claude-code-memory

To uninstall:
  bash uninstall.sh --project-root $PROJECT_ROOT
EOF
