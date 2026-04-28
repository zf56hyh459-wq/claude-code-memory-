# claude-code-memory

> **给 [Claude Code](https://github.com/anthropics/claude-code) 加跨会话记忆。**
> 新开 Code 会话总是一片空白。这套工具让它"知道前情":自动把过去会话总结成结构化存档,自动回流到状态文件,启动时自动注入摘要。
>
> 架构:**静态层处理短期接续(自动注入,零打字),动态层处理深远历史(按需查询)。**
> 实测基线:**仅 hook 注入下 77% 命中率,加上完整启动必读 92-96%。**

[English README](./README.md)

---

## 问题

每次新开 Claude Code 都是冷启动:

- 不记得昨天决定了什么
- 不记得已经否决过的死路
- 每开新窗口都要重新交代上下文
- 重复的 brief 浪费时间精力

跨多天的项目尤其痛苦。你要么:
- 手工维护一份运行文档(高摩擦)
- 接受"每次冷启动"(失去工作动量)

## 方案:两层记忆架构

```
┌─────────────────────────────────────────────────────────────────┐
│  静态层(自动注入,使用者零打字)                                   │
│  ├── auto-archive:launchd 每天 4 次 → -Code.md 存档              │
│  ├── archive-to-state:launchd 每天 1 次 → 状态文件永远新鲜       │
│  └── SessionStart hook:每次新会话启动 → 注入摘要                 │
├─────────────────────────────────────────────────────────────────┤
│  动态层(按需,使用者说"之前/上次/记得"时触发)                    │
│  ├── query-code-sessions.py — 搜过去 Code 会话原文               │
│  ├── query-conversations.py — 搜 Chat(claude.ai)导出           │
│  └── /recall slash 命令 — 一键并行查                             │
└─────────────────────────────────────────────────────────────────┘
```

**静态层**处理日常场景(昨天/上周)。后台跑,使用者完全不感知。
**动态层**处理长尾(几个月前 / 特定关键词)。需要时主动调。

## 安装(macOS,30 秒)

```bash
git clone https://github.com/<你的账号>/claude-code-memory.git
cd claude-code-memory
bash install.sh --project-root /path/to/your/project
```

仅此而已。安装脚本会:
- 把 scripts/ 拷贝到 `<project>/.scripts/`
- 放置 `CLAUDE.md`、`docs/state.md`、`docs/inbox.md`、`docs/improvements.md` 模板(已存在则跳过)
- 生成 `claude-code-memory.config.json`
- 配置 `.claude/settings.json` 的 SessionStart hook
- 注册两个 launchd 作业(`auto-archive`、`archive-to-state`)
- 跑一次 dry-run 验证

打开新 Claude Code 窗口 — 启动时会看到注入的跨会话上下文。

## 工作原理(3 分钟读完)

### auto-archive-session.py

每天 4 次跑(可配置)。扫 `~/.claude/projects/<你的项目 slug>/*.jsonl`。对每个满足如下条件的会话:
- 还没归档(uuid 不在索引里)
- 不是当前进行中(最后活动 > 2 小时,可配置)
- 足够"重要"(>=8 user turns 且 (>=15 分钟 或 >=3 文件改动))

...调 `claude -p --model sonnet` 配结构化提示词。输出 markdown 存档到 `docs/code-archives/YYYY-MM-DD-<主题>-Code.md`,结构:

```markdown
# 2026-04-27 主题名

核心话题:**一句话核心总结**。

## 一、第一个话题
**起点**:讨论起点
**变化**:中间发生了什么、怎么演变
**终点**:最后决定了什么
**为什么变**:关键认知翻转点

## 二、第二个话题
...

## 待办事项
- ...

## 否决项 / 试过的死路
- ...
```

索引更新,按 uuid 去重,日期降序。

### archive-to-state.py

每天 04:00 跑(在 auto-archive 之后)。对未回流过的存档,调 `claude -p` merge 成一段新"上次推进",prepend 到 `docs/state.md`。`.scripts/.reflowed-uuids.txt` 防重复。

**安全策略**:**只 prepend 新条目,不修改既有的"已完成/进行中/待推进/关键决定记录"段**。你想要把 prepended 内容晋升到结构化段落,可以手动操作。

### session-start-hook.sh

由 `.claude/settings.json` SessionStart hook 触发。stdout ~6KB,Claude Code 注入到新会话。内容:

1. 最近 2 份存档摘要(标题 + 关键词 + 一句话 brief)
2. 最近 3 次会话末进展
3. 状态层快照(进行中、待推进、状态文件新鲜度检查)
4. 收件箱最新条目 + 待改进前 5 条
5. 强协议提醒("使用者一旦说'之前/上次/记得',先跑 query 脚本再答")

若 `state.md` 比最新存档老,hook 输出**滞后警告**,新会话知道要主动询问使用者。

### query-code-sessions.py / query-conversations.py

```bash
python3 .scripts/query-code-sessions.py --keyword "视频" --turns 2
python3 .scripts/query-code-sessions.py --date 2026-04-27
python3 .scripts/query-code-sessions.py --uuid 4f259de7  # dump 特定会话
python3 .scripts/query-code-sessions.py --list

python3 .scripts/query-conversations.py --keyword "..."  # Chat 导出
```

设计为通过 Agent(Explore 子任务)调用,避免污染主上下文。`/recall <关键词>` slash 命令把两路打包成一键并行。

## 配置

`claude-code-memory.config.json` 在项目根目录。所有 key 都可选,默认值如下:

```json
{
  "archive_dir": "docs/code-archives",
  "state_file": "docs/state.md",
  "claude_bin": "/Users/yourname/.local/bin/claude",
  "claude_model": "sonnet",
  "language": "zh",
  "importance": {
    "min_user_turns": 8,
    "min_duration_minutes": 15,
    "min_files_touched": 3,
    "ongoing_grace_hours": 2
  }
}
```

环境变量覆盖:`CCM_PROJECT_ROOT`、`CCM_CLAUDE_BIN`、`CCM_CLAUDE_MODEL`、`CCM_LANGUAGE`。

## 实测基线

用如下提示词测试新会话的跨会话衔接度:

> 不读任何额外文件,纯凭已载入信息回答:
> 1. 最近 3 次会话讨论了什么?
> 2. 最近 5 个明确决策及理由?
> 3. 否决的事 / 走过的死路?
> 4. 还 open 的事项?

每条 0/1/2 打分:

| 配置 | 总分 |
|---|---|
| **仅 Hook**(SessionStart 注入,不读其他)| **~77%** |
| **Hook + 完整启动必读**(读 CLAUDE.md 列出的 10 份文件)| **~92-96%** |

**解读**:仅靠 hook 注入,新会话已能准确回忆大部分决策和否决项。**Q4(待办)是最弱的**。`archive-to-state.py` 就是为了让 `state.md` 永远新鲜从而提升 Q4。

本数据基于单项目实测,你的实际命中率会有差异。可用 `examples/eval-prompt.md` 在自己项目重测。

## 同类对比

| 工具 | 方案 | 跟本项目的差异 |
|---|---|---|
| [Cline Memory Bank](https://github.com/cline/cline) | 维护结构化文档(projectbrief.md / activeContext.md 等)| 没有自动化"存档→状态"流;依赖 agent 主动写/维护 |
| [Letta](https://github.com/letta-ai/letta) | agent 自管理核心/归档记忆 | 基础设施重;在单 agent 进程内,非跨会话 |
| [mem0](https://github.com/mem0ai/mem0) | 向量 + 结构化记忆层 | API 化;为多应用记忆设计,不专注 Code 接续 |
| [Claude Code 自带 auto-memory](https://docs.claude.com/en/docs/claude-code/memory) | 仅记用户/反馈/项目元事实 | 显式禁止存对话内容 |

本项目**针对 Claude Code 跨会话连续性专门优化** — 利用 jsonl 格式、claude CLI、launchd 和 SessionStart hook 等其他工具不具备的集成点。

## 当前状态

- 0.1(当前):macOS 实测,单用户,中英文双语提示词
- 路线图:
  - [ ] Linux 支持(systemd timer 替代 launchd)
  - [ ] Windows 支持(Task Scheduler)
  - [ ] 多项目共享脚本(单一源)
  - [ ] 更智能的重要性判定(语义,不只是 turn 数)
  - [ ] 主题索引自动更新(目前手工)

## 许可证

MIT — 见 [LICENSE](./LICENSE)。

## 贡献

欢迎 issue。PR 尤其欢迎:
- Linux / Windows 支持
- 非 Code 用例的存档提示词改进
- bug 修复 / 边缘情况

本项目个人维护,best effort 响应,无 SLA。

## 致谢

源于探索"如何让 Claude Code 不每天早上从头开始"。两层架构(静态 + 动态)源于这个洞察:**纯动态查询太贵(打断工作节奏),纯静态注入又太局限(上下文窗口装不下所有历史)**。
