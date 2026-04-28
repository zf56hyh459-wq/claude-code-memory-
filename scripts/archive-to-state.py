#!/usr/bin/env python3
"""
archive-to-state.py — Auto-flow archived sessions back into the project's state file.

Daily launchd job (runs after auto-archive-session.py):
1. Read .scripts/.reflowed-uuids.txt — uuids whose archives have already been flowed
2. Scan archive_dir/*-Code.md for `<!-- session-uuid: xxx -->` markers
3. For new (un-flowed) archives, ask claude -p sonnet to merge them into a single
   "Last progress" section to prepend to state.md
4. Prepend that section after `## Last progress` heading in state.md
5. Append flowed uuids to the log

**v1 safety**: only prepends a new "Last progress" entry; does NOT modify
existing Completed / In progress / Open items / Decision log sections. Users can
manually promote prepended content into those sections at their discretion.

CLI:
    python3 archive-to-state.py
    python3 archive-to-state.py --dry-run
    python3 archive-to-state.py --since 2026-04-25  # ignore reflowed log
"""

import argparse
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _config import load_config, resolve  # noqa: E402


def load_reflowed_uuids(log_file: Path) -> set[str]:
    if not log_file.exists():
        return set()
    return {line.strip() for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()}


def append_reflowed_uuid(uuid8: str, log_file: Path):
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as f:
        f.write(uuid8 + "\n")


def discover_new_archives(archive_dir: Path, reflowed: set[str], since: datetime | None) -> list[dict]:
    archives = []
    for f in sorted(archive_dir.glob("*-Code.md")):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})-", f.name)
        if not m:
            continue
        archive_date = datetime.strptime(m.group(1), "%Y-%m-%d")
        if since and archive_date < since:
            continue
        body = f.read_text(encoding="utf-8")
        uuid_m = re.search(r"<!--\s*session-uuid:\s*([0-9a-f]{8})\s*-->", body)
        if not uuid_m:
            continue
        uuid8 = uuid_m.group(1)
        if uuid8 in reflowed:
            continue
        archives.append({"date": m.group(1), "uuid8": uuid8, "path": f, "body": body})
    return archives


PROMPT_EN = """You are the state-layer maintainer for a Claude Code project.

## Task

Below are N session archives (-Code.md), each already structured (Setup/Evolution/Conclusion/Why-it-changed + Open items + Rejected paths). Merge these N archives into **one new "Last progress" entry** to prepend under the `## Last progress` heading in state.md.

## Output format (strict)

```
{TODAY_DATE}: {combined topic, 4-15 words}

**Trigger**: {why this batch of work happened — merge the triggers from N archives}

**Core actions**:
1. **{first thread}**: {key actions in this thread, possibly multi-line}
2. **{second thread}**: {...}
...

**Intentionally not done**:
- {item 1 with reason}
- {item 2 with reason}

**Improvements closed**: {numbers or "None"}
**Improvements added**: {numbers or "None"}

See archives:
- [{archive-1 filename}](archive_dir/{archive-1 filename}) (uuid:{uuid8})
- [{archive-2 filename}](archive_dir/{archive-2 filename}) (uuid:{uuid8})
...
```

## Strict requirements

1. **Output ONLY markdown body** — no fences, no preamble
2. **Don't paraphrase verbatim from archives** — distill to "Last progress" altitude (each thread 2-4 lines)
3. **If N archives have very different topics** (e.g. one is feature work, one is bug fix), still merge into one section using "Core actions" subthreads — do NOT split into separate sections
4. **"Intentionally not done" must exist** — if truly nothing, write "- None significant"
5. **Don't fabricate** — only use content from the archive bodies

## Today's date

{TODAY_DATE}

## Archives to merge ({N})

{ARCHIVES_BLOCK}
"""

PROMPT_ZH = """你是 AIHub 中枢的状态层维护员。

## 你的任务

下面是 N 份 Code 工作存档(-Code.md),每篇都已结构化(起点/变化/终点/为什么变 + 待办 + 否决项)。请把这 N 篇 merge 成**一段新的"上次推进"**入口,准备 prepend 到状态.md 的"## 上次推进"标题之下(成为最新一日的推进记录)。

## 输出格式(严格遵守)

```
{TODAY_DATE}:{综合主题,4-15 字}

**起因**:{使用者为什么发起这批工作,合并 N 篇的起因}

**核心动作**:
1. **{第一条主线}**:{该主线下的关键动作}
2. **{第二条主线}**:{...}

**有意未做的**:
- {本批中明确否决或推迟的事项 1}

**待改进结项**:{编号或"无"}
**待改进新增**:{编号或"无"}

详见对话存档:
- [{archive-1 文件名}](archive_dir/{archive-1 文件名})(uuid:{uuid8})
```

## 严格要求

1. **输出仅 markdown 正文**
2. **不要从存档原文照搬** — 提炼到"上次推进"层级
3. **N 篇主题差异大也合并成一段**,用"核心动作"下的多个主线区分
4. **"有意未做的"必须存在**
5. **不要编造存档之外的内容**

## 当前日期

{TODAY_DATE}

## 待 merge 的存档({N} 份)

{ARCHIVES_BLOCK}
"""


def call_claude(prompt: str, cfg: dict, label: str = "") -> str:
    cmd = [cfg["claude_bin"], "-p", "--model", cfg["claude_model"],
           "--output-format", "text", "--disable-slash-commands", prompt]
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


def prepend_to_state(new_section: str, uuids: list[str], state_file: Path):
    if not state_file.exists():
        raise RuntimeError(f"state file not found: {state_file}")
    s = state_file.read_text(encoding="utf-8")
    today = datetime.now().strftime("%Y-%m-%d")
    flowed_marker = f"<!-- auto-flowed {today} uuids:{','.join(uuids)} -->"
    block = f"\n{flowed_marker}\n\n{new_section.strip()}\n\n---\n"
    # Match either "## Last progress" or "## 上次推进"
    pat = re.compile(r"(## (?:Last progress|上次推进)\s*\n)", re.MULTILINE)
    if not pat.search(s):
        raise RuntimeError("no '## Last progress' / '## 上次推进' heading found in state file")
    new_s = pat.sub(r"\1" + block, s, count=1)
    state_file.write_text(new_s, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--since", help="reprocess archives from this date (ignores reflowed log)")
    ap.add_argument("--language", help="override config language (en / zh)")
    ap.add_argument("--project-root", help="override project root")
    args = ap.parse_args()

    cfg = load_config(Path(args.project_root).expanduser() if args.project_root else None)
    if args.language:
        cfg["language"] = args.language

    archive_dir = resolve(cfg, "archive_dir")
    state_file = resolve(cfg, "state_file")
    reflowed_log = cfg["_project_root"] / cfg["reflowed_log"]

    if not archive_dir.exists():
        print(f"error: archive dir not found: {archive_dir}", file=sys.stderr)
        sys.exit(1)

    if args.since:
        reflowed = set()
        since_dt = datetime.strptime(args.since, "%Y-%m-%d")
    else:
        reflowed = load_reflowed_uuids(reflowed_log)
        since_dt = None

    archives = discover_new_archives(archive_dir, reflowed, since_dt)
    print(f"scan: {len(reflowed)} already flowed, {len(archives)} pending", file=sys.stderr)

    if not archives:
        print("nothing to flow.", file=sys.stderr)
        return

    print("\npending archives:", file=sys.stderr)
    for a in archives:
        print(f"  - [{a['uuid8']}] {a['date']} {a['path'].name}", file=sys.stderr)

    if args.dry_run:
        print("\n--dry-run, exiting.", file=sys.stderr)
        return

    today_date = datetime.now().strftime("%Y-%m-%d")
    archives_block = "\n\n---\n\n".join(
        f"### Archive {i+1}/{len(archives)}: {a['path'].name} (uuid:{a['uuid8']})\n\n{a['body']}"
        for i, a in enumerate(archives)
    )
    tpl = PROMPT_ZH if cfg["language"] in ("zh", "zh-CN") else PROMPT_EN
    prompt = tpl \
        .replace("{TODAY_DATE}", today_date) \
        .replace("{N}", str(len(archives))) \
        .replace("{ARCHIVES_BLOCK}", archives_block)

    print(f"\nfeeding claude ({cfg['claude_model']}): prompt={len(prompt)} chars, {len(archives)} archives",
          file=sys.stderr)

    try:
        new_section = call_claude(prompt, cfg, label=f"reflow-{today_date}")
    except Exception as e:
        print(f"error: claude call failed: {e}", file=sys.stderr)
        sys.exit(1)

    uuids = [a["uuid8"] for a in archives]
    prepend_to_state(new_section, uuids, state_file)
    for a in archives:
        append_reflowed_uuid(a["uuid8"], reflowed_log)

    print(f"\nok: prepended to {state_file}, {len(archives)} uuid(s) added to reflowed log",
          file=sys.stderr)


if __name__ == "__main__":
    main()
