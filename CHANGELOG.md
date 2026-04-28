# Changelog

## 0.1.0 (2026-04-28)

Initial release.

- `auto-archive-session.py`: launchd-driven session → markdown archive
- `archive-to-state.py`: launchd-driven archive → state file flow
- `query-code-sessions.py`: jsonl search for past Code sessions
- `query-conversations.py`: claude.ai Chat export search
- `session-start-hook.sh`: SessionStart hook injecting cross-session context
- `_config.py`: shared config loader with project-root auto-detect
- `install.sh` / `uninstall.sh`: macOS one-step setup
- Templates: `CLAUDE.md`, `state.md`, `inbox.md`, `improvements.md`, settings, launchd plists, config
- Bilingual prompts (English default + Chinese)
- `/recall` slash command
