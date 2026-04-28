#!/usr/bin/env python3
"""
Shared config loader for claude-code-memory scripts.

Resolution order (first hit wins):
1. Environment variables (CCM_*)
2. claude-code-memory.config.json at project root
3. Sensible defaults

Project root = $CCM_PROJECT_ROOT, or upward search from cwd for the config file
or a .claude/ directory, or fall back to cwd itself.
"""

import json
import os
import re
from pathlib import Path

CONFIG_FILENAME = "claude-code-memory.config.json"


def find_project_root() -> Path:
    if env := os.environ.get("CCM_PROJECT_ROOT"):
        return Path(env).expanduser().resolve()
    cwd = Path.cwd()
    for d in [cwd, *cwd.parents]:
        if (d / CONFIG_FILENAME).exists() or (d / ".claude").exists():
            return d
    return cwd


def claude_projects_dir(project_root: Path) -> Path:
    """Compute Claude Code's per-project session dir.

    Claude Code stores session jsonl under
        ~/.claude/projects/-<slugified-absolute-path>/
    where the slug is the absolute path with `/` replaced by `-`.
    """
    if env := os.environ.get("CCM_PROJECTS_DIR"):
        return Path(env).expanduser()
    abspath = str(project_root.resolve())
    slug = "-" + re.sub(r"[^A-Za-z0-9]", "-", abspath).strip("-")
    return Path.home() / ".claude" / "projects" / slug


DEFAULTS = {
    "archive_dir": "docs/code-archives",
    "state_file": "docs/state.md",
    "index_file": "docs/code-archives/index.md",
    "improvements_file": "docs/improvements.md",
    "inbox_file": "docs/inbox.md",
    "code_session_index_file": "docs/code-archives/recent-sessions.md",
    "claude_bin": str(Path.home() / ".local" / "bin" / "claude"),
    "claude_model": "sonnet",
    "claude_timeout_seconds": 600,
    "language": "en",
    "importance": {
        "min_user_turns": 8,
        "min_duration_minutes": 15,
        "min_files_touched": 3,
        "ongoing_grace_hours": 2,
    },
    "max_input_chars": 200_000,
    "reflowed_log": ".scripts/.reflowed-uuids.txt",
}


def load_config(project_root: Path | None = None) -> dict:
    if project_root is None:
        project_root = find_project_root()
    cfg_path = project_root / CONFIG_FILENAME
    cfg = dict(DEFAULTS)
    cfg["importance"] = dict(DEFAULTS["importance"])  # deep copy
    if cfg_path.exists():
        try:
            user_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception as e:
            raise RuntimeError(f"failed to parse {cfg_path}: {e}")
        for k, v in user_cfg.items():
            if k == "importance" and isinstance(v, dict):
                cfg["importance"].update(v)
            else:
                cfg[k] = v
    # env overrides
    if env := os.environ.get("CCM_CLAUDE_BIN"):
        cfg["claude_bin"] = env
    if env := os.environ.get("CCM_CLAUDE_MODEL"):
        cfg["claude_model"] = env
    if env := os.environ.get("CCM_LANGUAGE"):
        cfg["language"] = env
    cfg["_project_root"] = project_root
    cfg["_projects_dir"] = claude_projects_dir(project_root)
    return cfg


def resolve(cfg: dict, key: str) -> Path:
    """Resolve a config-named path against project root."""
    raw = cfg.get(key)
    if raw is None:
        raise KeyError(f"missing config key: {key}")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = cfg["_project_root"] / p
    return p


if __name__ == "__main__":
    # CLI: print resolved config for debugging
    import sys
    cfg = load_config()
    print(json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in cfg.items()},
                     indent=2, ensure_ascii=False))
