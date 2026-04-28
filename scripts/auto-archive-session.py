#!/usr/bin/env python3
"""
auto-archive-session.py — Auto-summarize Claude Code sessions into structured archives.

Daily (or N-times-daily) launchd job:
1. Scan ~/.claude/projects/<project-slug>/*.jsonl for session transcripts
2. Filter: not yet archived, not currently active (end > now - grace), important enough
3. Extract clean text turns (user/assistant text only; tool calls summarized as 1-line each)
4. Call `claude -p` with prompt that produces structured markdown archive
5. Write archive to <project>/<archive_dir>/YYYY-MM-DD-<topic>-Code.md
6. Append entry to <archive_dir>/index.md (date-descending order, deduped)

CLI:
    python3 auto-archive-session.py            # normal run
    python3 auto-archive-session.py --dry-run  # preview without API calls
    python3 auto-archive-session.py --uuid <prefix>  # force re-archive a specific session
    python3 auto-archive-session.py --since 2026-04-25  # backfill from a date

Config: claude-code-memory.config.json at project root (see _config.py for keys).
"""

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _config import load_config, resolve  # noqa: E402

MAX_TOOL_RESULT_CHARS = 300


# ============================================================
# JSONL parsing
# ============================================================

def extract_text_from_content(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        out = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                t = c.get("text", "").strip()
                if t:
                    out.append(t)
        return " ".join(out)
    return ""


def is_real_user_msg(text: str) -> bool:
    if not text or len(text) < 5:
        return False
    if text.startswith("[Image"):
        return False
    if "[request interrupted" in text.lower():
        return False
    return True


def parse_session_full(jsonl_path: Path, project_root: Path) -> dict | None:
    meta = {
        "uuid": jsonl_path.stem,
        "uuid8": jsonl_path.stem[:8],
        "path": jsonl_path,
        "start": None,
        "end": None,
        "user_turns": 0,
        "asst_turns": 0,
        "files_touched": [],
        "tool_summary": [],
        "turns_text": [],
    }
    files_seen = set()
    project_marker = f"/{project_root.name}/"
    try:
        for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts = d.get("timestamp")
            if ts:
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
                    if not meta["start"] or dt < meta["start"]:
                        meta["start"] = dt
                    if not meta["end"] or dt > meta["end"]:
                        meta["end"] = dt
                except Exception:
                    pass

            t = d.get("type")
            msg = d.get("message", {}) or {}
            content = msg.get("content", "")

            if t == "user":
                text = extract_text_from_content(content)
                if is_real_user_msg(text):
                    meta["user_turns"] += 1
                    meta["turns_text"].append(("user", text))
            elif t == "assistant":
                meta["asst_turns"] += 1
                if isinstance(content, list):
                    for c in content:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "text":
                            tx = c.get("text", "").strip()
                            if tx:
                                meta["turns_text"].append(("assistant", tx))
                        elif c.get("type") == "tool_use":
                            tool_name = c.get("name", "")
                            inp = c.get("input", {}) or {}
                            if tool_name in ("Edit", "Write", "NotebookEdit"):
                                fp = inp.get("file_path", "")
                                if fp and project_marker in fp:
                                    rel = fp.split(project_marker, 1)[1]
                                    if rel not in files_seen:
                                        files_seen.add(rel)
                                        meta["files_touched"].append(rel)
                                meta["tool_summary"].append(f"{tool_name} {Path(fp).name}")
                            elif tool_name == "Bash":
                                cmd = inp.get("command", "")[:80]
                                meta["tool_summary"].append(f"Bash: {cmd}")
                            elif tool_name == "Read":
                                fp = inp.get("file_path", "")
                                meta["tool_summary"].append(f"Read {Path(fp).name}")
                            else:
                                meta["tool_summary"].append(tool_name)
    except Exception as e:
        print(f"warn: skip {jsonl_path.name}: {e}", file=sys.stderr)
        return None
    return meta


def is_important(meta: dict, cfg: dict) -> bool:
    if not meta["start"] or not meta["end"]:
        return False
    duration = (meta["end"] - meta["start"]).total_seconds() / 60
    if meta["user_turns"] < cfg["importance"]["min_user_turns"]:
        return False
    if (duration < cfg["importance"]["min_duration_minutes"]
            and len(meta["files_touched"]) < cfg["importance"]["min_files_touched"]):
        return False
    return True


def is_ongoing(meta: dict, cfg: dict) -> bool:
    if not meta["end"]:
        return True
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    return (now_utc - meta["end"]).total_seconds() < cfg["importance"]["ongoing_grace_hours"] * 3600


# ============================================================
# Archive index helpers
# ============================================================

def already_archived_uuids(index_file: Path) -> set[str]:
    if not index_file.exists():
        return set()
    return set(re.findall(r"\[uuid:([0-9a-f]{8})\]", index_file.read_text(encoding="utf-8")))


def render_session_for_llm(meta: dict, max_input_chars: int) -> str:
    parts = [
        f"Session start: {meta['start']}",
        f"Session end: {meta['end']}",
        f"User turns: {meta['user_turns']}, Assistant turns: {meta['asst_turns']}",
        f"Files modified: {', '.join(meta['files_touched'][:20]) or '(none)'}",
        f"Tool calls total: {len(meta['tool_summary'])}",
        "---",
        "",
    ]
    body = "\n".join(f"[{role}]: {text}\n" for role, text in meta["turns_text"])
    if len(body) > max_input_chars:
        head_n = int(max_input_chars * 0.6)
        tail_n = max_input_chars - head_n
        omitted = len(body) - max_input_chars
        body = body[:head_n] + f"\n\n[... {omitted} chars omitted in middle ...]\n\n" + body[-tail_n:]
    parts.append(body)
    return "\n".join(parts)


# ============================================================
# Prompts (English default; Chinese is in templates/prompts/)
# ============================================================

PROMPT_EN = """You are an archivist for Claude Code sessions.

## Task

Below is a Claude Code session transcript. Summarize it into a markdown archive whose purpose is **to let future Claude Code instances know what was decided, rejected, and left open in this session** — enabling cross-session continuity.

## Output format (strict)

```
# {YYYY-MM-DD} {short topic}

Core: **{one-sentence summary, bold}**.

---

## 1. {first topic}

**Setup**: {initial state, problem, starting understanding}
**Evolution**: {discussion / iteration / pivots — multi-step OK}
**Conclusion**: {what was decided / what state was reached}
**Why it changed**: {key insight that flipped the prior view — THE most important field}

## 2. {second topic}

(same shape)

...

---

## Open items

- {unfinished 1}
- {unfinished 2}
...

---

## Rejected paths / dead ends

- {rejected 1}: {why}
- {rejected 2}: {why}
...

---

<!-- AUTO_ARCHIVE_META
keywords: keyword1, keyword2, keyword3, keyword4, keyword5
brief: one sentence (<=80 chars) of the most central thing this session did
-->
```

## Strict requirements

1. **Every topic section MUST contain Setup/Evolution/Conclusion/Why-it-changed (4 fields)** — no exceptions
2. **The "Rejected paths / dead ends" section MUST exist** — list at least 1 item; if truly nothing, write "- None significant"
3. **The "Open items" section MUST exist** — if truly nothing, write "- None outstanding"
4. **The short topic in the title is 4-12 words** — must reflect substance (avoid generic phrases like "system improvements")
5. **The AUTO_ARCHIVE_META block MUST be at the very end** — keywords 5-8 items, brief ≤80 chars
6. **Output ONLY markdown body** — no explanations, no fence wrappers
7. **Style**: terse and direct; bold key insights; no filler adjectives

## Session date (use in title)

{SESSION_DATE}

## Session transcript

{SESSION_TEXT}
"""

PROMPT_ZH = """你是 Claude Code 会话档案员。

## 你的任务

下面是一段 Code 会话原文。请把它总结成一份 markdown 工作存档,目的是**让未来的 Code 实例**能借此 know 这次会话做了什么、决定了什么、否决了什么、还差什么 — 实现跨会话连续性。

## 输出格式(严格遵守)

```
# {YYYY-MM-DD} {简短主题}(Code 工作存档)

核心话题:**{一句话核心总结,加粗}**。

---

## 一、{第一个话题}

**起点**:{讨论的起点状态、问题、初始认知}
**变化**:{推演 / 试错 / 反复迭代过程,可写多步}
**终点**:{最后收敛到的决定 / 共识 / 状态}
**为什么变**:{关键认知翻转点,**这是最重要的**}

## 二、{第二个话题}

(同上格式)

...

---

## 待办事项

- {未完成 1}
...

---

## 否决项 / 试过的死路

- {否决 1}:{为什么否决}
...

---

<!-- AUTO_ARCHIVE_META
keywords: 关键词1, 关键词2, 关键词3, 关键词4, 关键词5
brief: 一句话(≤80 字)总结这次会话最核心的事
-->
```

## 严格要求

1. **每个话题段必须含起点/变化/终点/为什么变四要素**
2. **"否决项 / 试过的死路"段必须存在**:列至少 1 条;真没有就写"- 无明显否决项"
3. **"待办事项"段必须存在**:真没有就写"- 无未完成事项"
4. **标题中的"简短主题"4-12 字**
5. **AUTO_ARCHIVE_META 注释块必须放在最末**
6. 输出**仅 markdown 正文**

## 会话日期

{SESSION_DATE}

## 会话原文

{SESSION_TEXT}
"""


def get_prompt_template(language: str) -> str:
    if language == "zh" or language == "zh-CN":
        return PROMPT_ZH
    return PROMPT_EN


# ============================================================
# Claude CLI invocation
# ============================================================

def call_claude(prompt: str, cfg: dict, label: str = "") -> str:
    cmd = [cfg["claude_bin"], "-p",
           "--model", cfg["claude_model"],
           "--output-format", "text",
           "--disable-slash-commands",
           prompt]
    t0 = time.time()
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=cfg["claude_timeout_seconds"])
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"[{label}] claude timed out (>{cfg['claude_timeout_seconds']}s)")
    elapsed = time.time() - t0
    if result.returncode != 0:
        raise RuntimeError(f"[{label}] rc={result.returncode}: {result.stderr[:500]}")
    print(f"  [{label}] ok {elapsed:.1f}s, {len(result.stdout)} chars", file=sys.stderr)
    return result.stdout.strip()


# ============================================================
# Output parser
# ============================================================

def parse_archive_output(md: str) -> dict:
    lines = md.splitlines()
    title_idx = -1
    title_pattern = re.compile(r"^#\s+(\d{4}-\d{2}-\d{2})\s+(.+)$")
    for i, line in enumerate(lines):
        if title_pattern.match(line):
            title_idx = i
            break
    if title_idx < 0:
        raise ValueError(f"no title line matching '# YYYY-MM-DD ...' found (first 200 chars: {md[:200]!r})")

    body = "\n".join(lines[title_idx:])
    body = re.sub(r"\n```\s*$", "", body.rstrip())

    title_line = lines[title_idx].lstrip("# ").strip()
    m = title_pattern.match(lines[title_idx])
    date_str = m.group(1)
    topic = m.group(2).strip()
    # strip trailing parenthesized suffix in any language
    topic = re.sub(r"\s*[((][^))]+[))]\s*$", "", topic).strip()

    meta_match = re.search(
        r"<!--\s*AUTO_ARCHIVE_META\s*\n+"
        r"keywords:\s*(.+?)\s*\n+"
        r"brief:\s*(.+?)\s*\n+"
        r"-->",
        body, re.DOTALL,
    )
    if not meta_match:
        raise ValueError(f"AUTO_ARCHIVE_META block missing (last 300 chars: {body[-300:]!r})")
    return {
        "date": date_str,
        "topic": topic,
        "title": title_line,
        "keywords": meta_match.group(1).strip(),
        "brief": meta_match.group(2).strip(),
        "body": body,
    }


# ============================================================
# Filename + index management
# ============================================================

def safe_filename_part(s: str) -> str:
    s = s.replace("/", "-").replace("\\", "-").replace(":", "-")
    s = re.sub(r'[<>"|?*\x00-\x1f]', "", s)
    return s.strip()


def write_archive(parsed: dict, uuid8: str, archive_dir: Path) -> Path:
    fname = f"{parsed['date']}-{safe_filename_part(parsed['topic'])}-Code.md"
    fpath = archive_dir / fname
    fpath.parent.mkdir(parents=True, exist_ok=True)
    body = parsed["body"]
    if f"uuid:{uuid8}" not in body:
        body += f"\n\n<!-- session-uuid: {uuid8} -->\n"
    fpath.write_text(body, encoding="utf-8")
    return fpath


def append_index_entry(parsed: dict, fname: str, uuid8: str, index_file: Path):
    """Insert into index.md keeping date-descending order."""
    index_file.parent.mkdir(parents=True, exist_ok=True)
    if not index_file.exists():
        index_file.write_text(
            "# Archive Index\n\n## Archives (date-descending)\n\n",
            encoding="utf-8",
        )
    s = index_file.read_text(encoding="utf-8")
    new_line = (
        f"- {parsed['date']} | Code | {fname} | "
        f"{parsed['keywords']} | {parsed['brief']} [uuid:{uuid8}]"
    )
    new_date = parsed["date"]

    lines = s.splitlines()
    # find section header (en or zh — match either form)
    section_idx = -1
    for i, ln in enumerate(lines):
        if ln.startswith("## Archives") or ln.startswith("## 存档列表"):
            section_idx = i
            break
    if section_idx < 0:
        index_file.write_text(s.rstrip() + "\n\n" + new_line + "\n", encoding="utf-8")
        return

    insert_idx = -1
    entry_pat = re.compile(r"^- (\d{4}-\d{2}-\d{2}) ")
    for i in range(section_idx + 1, len(lines)):
        m = entry_pat.match(lines[i])
        if m and m.group(1) < new_date:
            insert_idx = i
            break

    if insert_idx < 0:
        last_entry_idx = -1
        for i in range(section_idx + 1, len(lines)):
            if entry_pat.match(lines[i]):
                last_entry_idx = i
        if last_entry_idx >= 0:
            insert_idx = last_entry_idx + 1
        else:
            insert_idx = section_idx + 1
            while insert_idx < len(lines) and not lines[insert_idx].strip():
                insert_idx += 1

    lines.insert(insert_idx, new_line)
    index_file.write_text("\n".join(lines) + ("\n" if not s.endswith("\n") else ""),
                          encoding="utf-8")


# ============================================================
# Main
# ============================================================

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="preview without claude calls or file writes")
    ap.add_argument("--uuid", help="force-process a specific uuid prefix (skips already-archived check)")
    ap.add_argument("--since", help="backfill from this date (YYYY-MM-DD)")
    ap.add_argument("--language", help="override config language (en / zh)")
    ap.add_argument("--project-root", help="override CCM_PROJECT_ROOT")
    args = ap.parse_args()

    cfg = load_config(Path(args.project_root).expanduser() if args.project_root else None)
    if args.language:
        cfg["language"] = args.language

    projects_dir = cfg["_projects_dir"]
    if not projects_dir.exists():
        # Not a fatal error — fresh install or project never opened in Claude Code yet
        print(f"info: Claude Code projects dir not found yet: {projects_dir}", file=sys.stderr)
        print(f"  (resolved from project root: {cfg['_project_root']})", file=sys.stderr)
        print(f"  This is normal if you haven't opened this project in Claude Code yet.", file=sys.stderr)
        print(f"  Once you have at least one Claude Code session here, this dir will exist.", file=sys.stderr)
        return

    archive_dir = resolve(cfg, "archive_dir")
    index_file = resolve(cfg, "index_file")

    archived = set() if args.uuid else already_archived_uuids(index_file)
    since_date = datetime.strptime(args.since, "%Y-%m-%d").date() if args.since else None

    jsonl_files = sorted(projects_dir.glob("*.jsonl"))
    print(f"scanning {len(jsonl_files)} jsonl ({len(archived)} already archived)...",
          file=sys.stderr)

    candidates = []
    for f in jsonl_files:
        meta = parse_session_full(f, cfg["_project_root"])
        if not meta or not meta["start"]:
            continue
        if args.uuid:
            if not meta["uuid"].startswith(args.uuid):
                continue
        else:
            if meta["uuid8"] in archived:
                continue
            if is_ongoing(meta, cfg):
                continue
            if not is_important(meta, cfg):
                continue
            if since_date and meta["start"].date() < since_date:
                continue
        candidates.append(meta)

    print(f"\n{len(candidates)} session(s) to archive:", file=sys.stderr)
    for m in candidates:
        topic = next((t for r, t in m["turns_text"] if r == "user"), "")[:50]
        duration = (m["end"] - m["start"]).total_seconds() / 60 if m["end"] else 0
        print(f"  - [{m['uuid8']}] {m['start']} ({duration:.0f}m, "
              f"{m['user_turns']}u/{m['asst_turns']}a, {len(m['files_touched'])} files) "
              f"-> {topic!r}", file=sys.stderr)

    if args.dry_run:
        print("\n--dry-run, exiting.", file=sys.stderr)
        return

    if not candidates:
        return

    prompt_tpl = get_prompt_template(cfg["language"])
    success, fail = 0, 0
    for m in candidates:
        print(f"\n[{m['uuid8']}] generating archive...", file=sys.stderr)
        try:
            session_text = render_session_for_llm(m, cfg["max_input_chars"])
            prompt = prompt_tpl \
                .replace("{SESSION_DATE}", m["start"].strftime("%Y-%m-%d")) \
                .replace("{SESSION_TEXT}", session_text)
            md = call_claude(prompt, cfg, label=m["uuid8"])
            try:
                parsed = parse_archive_output(md)
            except ValueError as ve:
                debug_path = Path(f"/tmp/auto-archive-debug-{m['uuid8']}.md")
                debug_path.write_text(md, encoding="utf-8")
                raise RuntimeError(f"{ve} (raw saved to {debug_path})") from ve
            fpath = write_archive(parsed, m["uuid8"], archive_dir)
            append_index_entry(parsed, fpath.name, m["uuid8"], index_file)
            print(f"  wrote {fpath}", file=sys.stderr)
            success += 1
        except Exception as e:
            print(f"  failed: {e}", file=sys.stderr)
            fail += 1

    print(f"\ndone: {success} succeeded, {fail} failed", file=sys.stderr)


if __name__ == "__main__":
    main()
