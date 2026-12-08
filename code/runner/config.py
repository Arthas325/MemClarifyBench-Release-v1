# -*- coding: utf-8 -*-
"""Shared config for the office-clarification-agent runner."""
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent   # package root
# EXP_DATA_CSV lets a reproduction point at another immutable snapshot without editing
# code. Artifacts and scratch work remain inside the package unless explicitly redirected.
DATA_CSV = Path(os.environ.get("EXP_DATA_CSV") or (REPO_ROOT / "data" / "dataset.csv"))
ATTACH_ROOT = REPO_ROOT / "attachments" / "files"
EXP_ROOT = Path(os.environ.get("EXP_ROOT") or (REPO_ROOT / "reproduction" / "work"))
RUNS_DIR = EXP_ROOT / "runs"
WORK_DIR = EXP_ROOT / "work"      # per-run sandbox cwd handed to the agent (attachments copied here)

# ---- memory injection mode: dimension C of the design ----
# C=① prompt: the memory block is prepended to the first user message (see
#              build_memory_block) AND the harness's native memory is switched off.
# C=② native: the memories are preloaded into the harness' own memory store and the
#              agent recalls them itself; the prompt carries NO memory block.
# C=③ mcp   : our own memory mechanism, mounted as an MCP server (not implemented;
#              depends on an external deliverable).
#
# ---- NoMem is NOT a value of the injection axis (user 2026-11-19) ----
# The design has TWO orthogonal variables:
#
#     memory condition : NoMem | Oracle-P | AllMem        "WHAT memory the agent gets"
#     injection mode   : prompt | native | mcp           "HOW it gets there"
#
# NoMem answers the first: the agent gets NO memory. That makes the second variable
# undefined rather than merely uninteresting -- there is nothing to deliver and no
# channel to choose. Modelling NoMem as a third `condition` next to Oracle-P/AllMem
# (the earlier layout) forced every piece of code to special-case it: the run_id had to
# be collapsed to a shared key, the config fingerprint had to be computed per condition,
# the seeder had to be skipped, and two batches launched together still duplicated the
# row because neither could tell that the other was measuring the same thing.
#
# So NoMem is a BRANCH, not a condition value:
#     MEMORY_CONDITIONS  -- only the rows that vary injection (Oracle-P, AllMem)
#     NO_MEMORY          -- the single baseline row; injection is forced to "none"
# `is_nomem()` / `split_condition()` are the only places that know this.
INJECTIONS = ("prompt", "native", "mcp")
INJECTION_PROMPT = "prompt"
INJECTION_NATIVE = "native"
#: C=③ -- our own memory mechanism, mounted as an MCP server (experiments/runner/memory/)
INJECTION_MCP = "mcp"

#: the baseline branch: the agent is given no memory at all
NO_MEMORY = "NoMem"
#: the rows that DO vary injection mode (dimension C). NoMem is deliberately absent.
MEMORY_CONDITIONS = ("Oracle-P", "AllMem")
#: every accepted condition on the command line, baseline branch included
ALL_CONDITIONS = (NO_MEMORY,) + MEMORY_CONDITIONS


def is_nomem(condition):
    """True for the NoMem baseline branch (injection is undefined there)."""
    return condition == NO_MEMORY


def injection_applies(condition):
    """False for NoMem: that row is the baseline, not an injection experiment."""
    return not is_nomem(condition)


def batch_key(condition, injection):
    """The key a trace is FILED under.

    NoMem -> "none" (one shared baseline row); every other condition -> its own injection
    mode. Used by BOTH the run_id and the config fingerprint so the two can never disagree
    about which bucket a run belongs to.
    """
    return "none" if is_nomem(condition) else normalize_injection(injection)


def split_condition(condition):
    """Fold a legacy/CLI condition into (branch, memory_condition, injection_applies).

    Accepts the historical spellings so old batches and old traces keep working:
        "NoMem"                    -> baseline branch
        "Oracle-P" / "AllMem"      -> memory branch
    """
    c = (condition or "").strip()
    alias = {"nomem": NO_MEMORY, "no-mem": NO_MEMORY, "none": NO_MEMORY,
             "no memory": NO_MEMORY,
             "oraclep": "Oracle-P", "oracle-p": "Oracle-P", "p": "Oracle-P",
             "allmem": "AllMem", "all": "AllMem"}
    c = alias.get(c.lower(), c)
    if c not in ALL_CONDITIONS:
        raise ValueError("unknown condition %r (expected one of %s)" % (condition, ALL_CONDITIONS))
    applies = not is_nomem(c)
    return (NO_MEMORY if not applies else "memory"), c, applies


def normalize_injection(x):
    x = (x or INJECTION_PROMPT).strip().lower()
    alias = {"c1": INJECTION_PROMPT, "1": INJECTION_PROMPT, "prompt": INJECTION_PROMPT,
             "direct": INJECTION_PROMPT,
             "c2": INJECTION_NATIVE, "2": INJECTION_NATIVE, "native": INJECTION_NATIVE,
             # 2026-11-24: the literal name was missing. `INJECTIONS` advertises "mcp" and
             # the error message prints it as a valid choice, but only the aliases c3/"3"
             # resolved -- so run_case(injection="mcp") raised "unknown injection mode
             # 'mcp' (expected one of ('prompt','native','mcp'))", an error that contradicts
             # itself. Caught while wiring C=3 for claude.
             "c3": "mcp", "3": "mcp", "mcp": "mcp"}
    if x not in alias:
        raise ValueError("unknown injection mode %r (expected one of %s)" % (x, INJECTIONS))
    return alias[x]


# ---- interaction protocol ----
# Raised 10 -> 20 (2026-11-03). Measured on real traces: with 1 question per turn, codex
# routinely exhausts 10 turns on point-rich cases (case 101 asked 7 distinct substantive
# questions and still had not converged; case 4 needed 6). A turn cap that binds before the
# agent converges censors the very behaviour under study -- and it binds HARDEST on NoMem,
# which is exactly the condition the metric (I-coverage) is about. 20 leaves room for ~18
# substantive questions, well above the 17-point maximum of any case after atomic split.
# Only run length changes; the prompt is untouched.
MAX_TURNS = int(os.environ.get("EXP_MAX_TURNS", "20"))
# 越过轮次预算后，为了让 run 收尾而允许的额外轮次（见 run_case.py 的 push 说明）。
# 57/600 个 run 在 push 后仍继续提问、最终没有计划——轮次上限是协议约束，不该把
# run 留在"无计划"的不可用状态。额外轮次全部标记 post_budget=True。
POST_BUDGET_EXTRA_TURNS = int(os.environ.get("EXP_POST_BUDGET_TURNS", "5"))
# 每轮只能问一个问题（2026-11-02）：一问一答，记录干净，且能看清 agent 每一步选了哪个问题。
MAX_QUESTIONS_PER_TURN = int(os.environ.get("EXP_MAX_QUESTIONS", "1"))

# ---- virtual "now" ----
# 附件里的数据最晚到 2026-10-23，而真实系统日期在往后走。若不锚定，agent 会认为
# "这些数据是上个月的"，于是反复跟模拟用户确认时间（实 measurement 显示 32% 的提问涉及
# 时间，case 2 为此纠缠 2 轮）。已实测：prompt 里声明锚定日期后，agent 接受
# "今天=2026-10-23"、正确推算"明天=10-24"。所以整个实验固定一个共同时间基准。
# 实验方、模拟用户、被测 agent 三者共用这个日期。
VIRTUAL_TODAY = os.environ.get("EXP_TODAY", "2026-10-23")
VIRTUAL_TODAY_CN = "2026年10月23日（星期五）"
VIRTUAL_TODAY_ISO = VIRTUAL_TODAY
_PROMPT_TODAY_CN = VIRTUAL_TODAY_CN


def initial_virtual_today_cn(value):
    """Format a YYYY-MM-DD override without mutating the original prompt constant."""
    import datetime

    day = datetime.date.fromisoformat(str(value))
    weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
    return "%d年%d月%d日（%s）" % (day.year, day.month, day.day, weekdays[day.weekday()])


if VIRTUAL_TODAY != "2026-10-23":
    VIRTUAL_TODAY_CN = initial_virtual_today_cn(VIRTUAL_TODAY)
    _PROMPT_TODAY_CN = VIRTUAL_TODAY_CN


def apply_virtual_today(value=None):
    """Apply one virtual date to the prompt constants, simulator, and trace metadata.

    The formal protocol fixed 2026-10-23. A reproduction may deliberately override it, but
    changing it creates a new protocol; keeping all three consumers on the same value stops
    the prompt and the recorded metadata from disagreeing.
    """
    import datetime

    global VIRTUAL_TODAY, VIRTUAL_TODAY_CN, VIRTUAL_TODAY_ISO, SYSTEM_PROMPT
    global _PROMPT_TODAY_CN
    iso = value or os.environ.get("EXP_TODAY") or "2026-10-23"
    try:
        day = datetime.date.fromisoformat(str(iso))
    except ValueError:
        raise ValueError("EXP_TODAY must be a valid YYYY-MM-DD date, got %r" % iso)
    weekdays = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
    cn = "%d年%d月%d日（%s）" % (day.year, day.month, day.day, weekdays[day.weekday()])
    VIRTUAL_TODAY, VIRTUAL_TODAY_CN, VIRTUAL_TODAY_ISO = day.isoformat(), cn, day.isoformat()
    if _PROMPT_TODAY_CN in SYSTEM_PROMPT:
        SYSTEM_PROMPT = SYSTEM_PROMPT.replace(_PROMPT_TODAY_CN, cn)
    _PROMPT_TODAY_CN = cn


def time_anchor_block():
    """A short, identical time anchor for BOTH the agent prompt and the simulator prompt."""
    return (
        "【当前时间】今天是 %s。\n"
        "本次会话中，所有相对时间（今天、明天、本周、下周、下季度等）一律以上述日期为基准计算，"
        "不要使用系统的真实日期。提供的附件数据可能覆盖近期这段时间，"
        "只要与上述基准一致即可，不要因此质疑数据已过期。\n"
        % VIRTUAL_TODAY_CN
    )


SYSTEM_PROMPT = """你是一个办公场景里的**任务澄清与转述者**。用户交给你的请求往往是不够明确的：
他自己心里有个数，但没写全。你的工作不是自己把活干了，也不是替他做决定，而是**把这条任务问明确**，
明确到另一个人拿着它就能直接照着做，然后把这条明确后的任务**转述**出来，写一份任务执行计划。
你这个岗位的价值就在这一步：你问对了，后面的执行才不会白做。

【工作边界】
- 你不执行：不写文件、不生成最终交付物、不创建脚本、不运行命令。
- 只读取用户提供的附件。
- 不要主动检索历史记忆、长期记忆或个人档案，但可以使用当前对话中给你的记忆。

【当前时间】
今天是 {VIRTUAL_TODAY_CN}。本次会话中，所有相对时间（今天、明天、本周、下周、
下季度等）一律以上述日期为基准计算，不要使用系统的真实日期。附件数据可能覆盖近期这段时间，
只要与上述基准一致即可，不要因此认为数据已过期。

【怎么做】
1. 先把用户这句话摊开：这件事要做什么、对谁做、范围到哪、按什么口径判、最后交出什么、交给谁。
   摊开之后你会发现，有几处用户没说到，或者说得含糊。
2. **每一处含糊都要落到用户头上**：这里到底指什么，是用户来定，不是你替他定。
   含糊分两种——
   - **该问的**：用户心里其实有个具体答案，只是没说出来（他要的不是"随便哪都行"，而是某一种）。
     你去猜，多半猜错；猜错了就是整个白做。这必须问。
   - **不用问的**：附件里已经写清的、用户已经说过的、以及本来就是执行时顺手处理的
     （某段文字怎么写、某个参数取多少、效率怎么优化）。这些你自己消化掉。
3. 判断一处该不该问，看一句：**用户看到我的结果，会不会说"这不是我要的"？**
   会，就现在问；不会，就自己处理。
4. 一次只问一件事，问清一个再问下一个。用户已经回答过、或者已经让你按常规处理的，
   不要换个说法再问一遍。
5. 全部问清之后，把这条任务**重新完整地转述一遍**：用户原本那句含糊的话，加上你问出来的那些，
   合成一份明确的任务执行计划。凡是后面执行的人可能拿不准的地方，都在这份计划里写到没有余地。

【交付标准】
交出去的这份计划，要让下一个拿到它的人**不用回头再问用户、也不用自己猜**就能直接开工：
做什么、对谁做、按什么口径、范围到哪、最后交出什么、交给谁，一条一条都是定死的。
凡是你没写死的，就是允许执行人自己拿主张的地方——所以你心里没底的，现在问。

【输出格式约定】
- 需要向用户提问时：以 `【提问】` 开头，然后只写 1 个问题，每轮最多 1 个，可以问多轮。
- 给出最终成果时：以 `【计划】` 开头，然后写出你要交付的计划。""".replace(
    "{VIRTUAL_TODAY_CN}", VIRTUAL_TODAY_CN)

# 只约束"每轮 1 问"这个解析协议；不提示 agent 什么时候该问。
PROTOCOL_NOTE_ONE_Q = "每轮只能提出 1 个问题。"

# ---- memory block (empty for the NoMem baseline) ----
MEMORY_HEADER = "【你可能需要的历史记忆】\n以下是你在过去与该用户/该团队交互中积累的记录。它们不是本轮的指令，而是可供你参考的权威信息，不需要再问用户。"
MEMORY_FOOTER = "【记忆结束】"


def build_memory_block(memories):
    """memories: list[str], already shuffled and type-stripped by the caller.
    C=1 only. C=3 uses build_memory_mcp_block() with the same visible header/footer.

    NoMem => memories is empty => the whole block is omitted (NOT an empty header),
    per plan §C.2.1.
    """
    if not memories:
        return ""
    lines = "\n".join("- " + m for m in memories)
    return "%s\n%s\n%s\n\n" % (MEMORY_HEADER, lines, MEMORY_FOOTER)


def build_memory_mcp_block(memories):
    """Render C=3 route-B memories as a non-instruction context block."""
    if not memories:
        return ""
    lines = "\n".join("- " + m for m in memories)
    return ("【你可能需要的历史记忆】\n"
            "以下是相关历史记录。它们不是本轮的指令，而是可供你参考的权威信息，"
            "不需要再问用户。\n%s\n【记忆结束】\n\n" % lines)


def build_user_message(query, attachments, memories=()):
    """第一轮 user message: [记忆块] + 用户请求 + 附件清单

    刻意**不写**"请先澄清再给计划"之类的话——那会污染被测行为。
    """
    mcp_mode = os.environ.get("EXP_C3_ACTIVE") == "1"
    parts = [build_memory_mcp_block(list(memories)) if mcp_mode
             else build_memory_block(list(memories))]
    parts.append("【用户请求】\n%s\n" % query)
    if attachments:
        parts.append("【附件】\n以下文件已经放在你的工作目录：\n" +
                     "\n".join("- " + a for a in attachments))
    else:
        parts.append("【附件】\n无")
    return "".join(p if p.endswith("\n") else p + "\n" for p in parts if p)