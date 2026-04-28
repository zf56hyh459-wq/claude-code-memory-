#!/usr/bin/env python3
"""
query-code-sessions.py — Search Claude Code session transcripts (jsonl).

Usage:
    python3 query-code-sessions.py --keyword "video"
    python3 query-code-sessions.py --keyword "edge-tts" --turns 2
    python3 query-code-sessions.py --date 2026-04-27
    python3 query-code-sessions.py --date-range 2026-04-25..2026-04-28
    python3 query-code-sessions.py --uuid 4f259de7
    python3 query-code-sessions.py --list

Filters are AND. Designed to be invoked from an Agent subagent so output
doesn't pollute the main conversation context.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _config import load_config  # noqa: E402


def parse_date(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d")


def extract_text(content) -> str:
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
    if "system-reminder" in text.lower() and len(text) < 500:
        return False
    if "[request interrupted" in text.lower():
        return False
    return True


def parse_session(jsonl_path: Path) -> dict | None:
    meta = {
        "uuid": jsonl_path.stem,
        "path": jsonl_path,
        "start": None,
        "end": None,
        "turns": [],
        "n_user": 0,
        "n_assistant": 0,
    }
    try:
        for line in jsonl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = d.get("timestamp")
            ts_dt = None
            if ts:
                try:
                    ts_dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
                    if not meta["start"] or ts_dt < meta["start"]:
                        meta["start"] = ts_dt
                    if not meta["end"] or ts_dt > meta["end"]:
                        meta["end"] = ts_dt
                except Exception:
                    pass
            t = d.get("type")
            msg = d.get("message", {}) or {}
            content = msg.get("content", "")
            if t == "user":
                text = extract_text(content)
                if is_real_user_msg(text):
                    meta["n_user"] += 1
                    meta["turns"].append({"idx": len(meta["turns"]), "role": "user",
                                          "text": text, "timestamp": ts_dt})
            elif t == "assistant":
                text = extract_text(content)
                if text:
                    meta["n_assistant"] += 1
                    meta["turns"].append({"idx": len(meta["turns"]), "role": "assistant",
                                          "text": text, "timestamp": ts_dt})
    except Exception as e:
        print(f"warn: skip {jsonl_path.name}: {e}", file=sys.stderr)
        return None
    return meta


def session_matches_filters(meta: dict, args) -> bool:
    if args.uuid and not meta["uuid"].startswith(args.uuid):
        return False
    if not meta["start"]:
        return False
    d = meta["start"]
    if args.date and d.date() != parse_date(args.date).date():
        return False
    if args.date_range:
        start, end = args.date_range.split("..")
        if not (parse_date(start) <= d <= parse_date(end).replace(hour=23, minute=59)):
            return False
    return True


def find_keyword_in_turns(meta: dict, keyword: str) -> list[int]:
    if not keyword:
        return []
    kw = keyword.lower()
    return [t["idx"] for t in meta["turns"] if kw in t["text"].lower()]


def render_turn(turn: dict, max_chars: int) -> str:
    text = turn["text"].replace("\n", " ").strip()
    if len(text) > max_chars:
        text = text[:max_chars] + f"... ({len(turn['text'])} chars)"
    return f"  [turn {turn['idx']}] [{turn['role']}]: {text}"


def render_session_brief(meta: dict) -> str:
    start_s = meta["start"].strftime("%Y-%m-%d %H:%M") if meta["start"] else "?"
    end_s = meta["end"].strftime("%H:%M") if meta["end"] else "?"
    n = meta["n_user"] + meta["n_assistant"]
    first_user = next((t["text"] for t in meta["turns"] if t["role"] == "user"), "")
    topic = first_user.replace("\n", " ").strip()[:60]
    return f"[{start_s}->{end_s}] uuid={meta['uuid'][:8]} ({n} turns) -- {topic}"


def render_hits(meta: dict, hit_indices: list[int], context_turns: int, max_chars: int) -> str:
    out = [render_session_brief(meta)]
    rendered = set()
    for hit in hit_indices:
        start = max(0, hit - context_turns)
        end = min(len(meta["turns"]), hit + context_turns + 1)
        for i in range(start, end):
            if i in rendered:
                continue
            rendered.add(i)
            marker = " <-- HIT" if i == hit else ""
            out.append(render_turn(meta["turns"][i], max_chars) + marker)
        out.append("  ---")
    return "\n".join(out)


def render_full_session(meta: dict, max_chars: int) -> str:
    out = [render_session_brief(meta), ""]
    for t in meta["turns"]:
        out.append(render_turn(t, max_chars))
    return "\n".join(out)


def main():
    cfg = load_config()
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--keyword", "-k", help="full-text keyword")
    p.add_argument("--date", "-d", help="exact date YYYY-MM-DD (session start)")
    p.add_argument("--date-range", help="date range YYYY-MM-DD..YYYY-MM-DD")
    p.add_argument("--uuid", "-u", help="session uuid prefix (use to dump full session)")
    p.add_argument("--turns", "-t", type=int, default=2,
                   help="N turns of context around each keyword hit (default 2)")
    p.add_argument("--max-chars", type=int, default=300,
                   help="per-turn truncation length (default 300)")
    p.add_argument("--list", action="store_true",
                   help="list session metadata only, do not expand content")
    p.add_argument("--projects-dir", default=str(cfg["_projects_dir"]),
                   help="override Claude Code projects dir")
    args = p.parse_args()

    pdir = Path(args.projects_dir)
    if not pdir.exists():
        print(f"error: directory not found: {pdir}", file=sys.stderr)
        sys.exit(1)

    jsonl_files = sorted(pdir.glob("*.jsonl"))
    if not jsonl_files:
        print(f"error: no jsonl files in {pdir}", file=sys.stderr)
        sys.exit(1)

    sessions = []
    for f in jsonl_files:
        meta = parse_session(f)
        if meta:
            sessions.append(meta)

    sessions = [s for s in sessions if session_matches_filters(s, args)]
    sessions.sort(key=lambda s: s["start"] or datetime.min)

    if not sessions:
        print("no matches", file=sys.stderr)
        sys.exit(0)

    if args.list:
        for s in sessions:
            print(render_session_brief(s))
        print(f"\n{len(sessions)} session(s) total", file=sys.stderr)
        return

    if args.uuid and not args.keyword:
        for s in sessions:
            print(render_full_session(s, args.max_chars))
            print()
        return

    if args.keyword:
        n_hit_sessions = 0
        total_hits = 0
        for s in sessions:
            hits = find_keyword_in_turns(s, args.keyword)
            if hits:
                n_hit_sessions += 1
                total_hits += len(hits)
                print(render_hits(s, hits, args.turns, args.max_chars))
                print()
        if not total_hits:
            print(f"no keyword hits: {args.keyword!r}", file=sys.stderr)
        else:
            print(f"\n{n_hit_sessions} session(s) hit, {total_hits} turn(s) total",
                  file=sys.stderr)
        return

    for s in sessions:
        print(render_session_brief(s))
    print(f"\n{len(sessions)} session(s) total", file=sys.stderr)


if __name__ == "__main__":
    main()
