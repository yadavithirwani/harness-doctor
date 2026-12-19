"""Rules that spot harness failure patterns in agent traces.

Each rule looks at one trace and returns Findings. A finding says where the
pattern happened, how many steps it probably wasted, and what to change in the
harness (not the model) to stop it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from .trace import Step, Trace

READ_TOOLS = re.compile(r"read|view|cat|open|get_file", re.I)
WRITE_TOOLS = re.compile(r"write|edit|replace|patch|create|apply|insert", re.I)
SHELL_TOOLS = re.compile(r"bash|shell|terminal|run|exec|command", re.I)
BARE_ACKS = {"ok", "ok.", "success", "success.", "done", "done.", "true", "file written", "edited",
             "applied", "updated", "saved", "{}", "null", "none", ""}
TRUNC_MARKERS = re.compile(r"\[truncated|output truncated|\(truncated\)|<truncated|\.\.\. \d+ (more )?(lines|chars)|… \d+ lines", re.I)
TIMEOUT = re.compile(r"timed out|timeout|TimeoutExpired|killed after|exceeded .*seconds", re.I)
SERVER_CMD = re.compile(r"uvicorn|gunicorn|flask run|manage\.py runserver|npm (run )?(dev|start)|yarn (dev|start)|"
                        r"pnpm (dev|start)|next dev|vite\b|http\.server|docker compose up|rails s|streamlit run|jupyter", re.I)
CONN_REFUSED = re.compile(r"connection refused|ECONNREFUSED|failed to connect|couldn't connect", re.I)
TEST_CMD = re.compile(r"pytest|npm (run )?test|yarn test|go test|cargo test|mvn test|jest|vitest|unittest|tox", re.I)
TEST_FAIL = re.compile(r"\bFAILED\b|\b\d+ failed\b|\bERROR\b|AssertionError|Traceback|exit code [1-9]|failures?=\d*[1-9]", re.I)
DONE_CLAIM = re.compile(r"all tests pass|tests (now )?pass|fixed|resolved|completed? the task|implemented|done\b", re.I)
HELPFUL_ERR = re.compile(r"expected|must be|required|missing|valid (values|options)|did you mean|usage:|one of", re.I)


@dataclass
class Finding:
    rule: str
    trace_id: str
    step: int
    message: str
    wasted_steps: int = 0
    severity: str = "warn"          # info | warn | error


@dataclass
class Rule:
    code: str
    name: str
    fix: str
    check: Callable[[Trace], list[Finding]]


def _is_read(s: Step) -> bool:
    return s.type == "tool" and bool(READ_TOOLS.search(s.tool or "")) and not WRITE_TOOLS.search(s.tool or "") \
        or (s.type == "tool" and SHELL_TOOLS.search(s.tool or "") is not None and re.match(r"\s*(cat|head|tail|less|sed -n)\b", s.command) is not None)


def _is_write(s: Step) -> bool:
    return s.type == "tool" and bool(WRITE_TOOLS.search(s.tool or ""))


def _touches(s: Step, path: str) -> bool:
    return s.path == path or (bool(path) and path in s.command)


def bare_ack(t: Trace) -> list[Finding]:
    out = []
    tools = t.tool_steps
    for k, s in enumerate(tools):
        if _is_write(s) and s.result.strip().lower() in BARE_ACKS and s.path:
            reread = next((n for n in tools[k + 1:k + 4] if _is_read(n) and _touches(n, s.path)), None)
            if reread:
                out.append(Finding("HD001", t.id, s.i, f"`{s.tool}` on {s.path} returned {s.result.strip() or 'nothing'!r}; "
                                   f"the agent re-read the file at step {reread.i} to see what changed", 1))
    return out


def truncated_output(t: Trace) -> list[Finding]:
    out = []
    tools = t.tool_steps
    for k, s in enumerate(tools):
        if TRUNC_MARKERS.search(s.result):
            points_to_full = re.search(r"full (log|output)|see [\w/.]+|saved to|use offset", s.result, re.I)
            nxt = tools[k + 1] if k + 1 < len(tools) else None
            rerun = nxt is not None and nxt.tool == s.tool and (
                nxt.command and s.command and (nxt.command.split()[:2] == s.command.split()[:2]
                                               or re.search(r"\|\s*(tail|grep|head)", nxt.command)))
            if points_to_full and not rerun:
                continue
            out.append(Finding("HD002", t.id, s.i, "tool output was cut off" +
                               (f"; the agent re-ran it at step {nxt.i} to find what was lost" if rerun else ""),
                               1 if rerun else 0, "warn" if rerun else "info"))
    return out


def vague_tool_error(t: Trace) -> list[Finding]:
    out = []
    tools = t.tool_steps
    for k, s in enumerate(tools):
        if not s.error:
            continue
        names_arg = any(re.search(rf"\b{re.escape(a)}\b", s.result) for a in s.args)
        if names_arg or HELPFUL_ERR.search(s.result):
            continue
        retries = 0
        for n in tools[k + 1:k + 5]:
            if n.tool != s.tool:
                break
            retries += 1
            if not n.error:
                break
        if retries:
            out.append(Finding("HD003", t.id, s.i, f"`{s.tool}` failed with {s.result.strip()[:60]!r}, which doesn't say "
                               f"which argument was wrong; {retries} retr{'y' if retries == 1 else 'ies'} followed", retries))
    return out


def timeout_killed_server(t: Trace) -> list[Finding]:
    out = []
    tools = t.tool_steps
    for k, s in enumerate(tools):
        if SERVER_CMD.search(s.command) and TIMEOUT.search(s.result):
            later = [n for n in tools[k + 1:] if CONN_REFUSED.search(n.result)]
            out.append(Finding("HD004", t.id, s.i, f"the harness timeout killed a server the agent started (`{s.command[:50]}`)" +
                               (f"; {len(later)} later call(s) got 'connection refused'" if later else ""),
                               1 + len(later), "error" if later else "warn"))
    return out


def repeat_loop(t: Trace, min_repeats: int = 3) -> list[Finding]:
    """Identical call + identical result, with no write in between: the agent learned nothing new."""
    out = []
    runs: dict[tuple, list[int]] = {}
    for s in t.tool_steps:
        if _is_write(s) and not s.result.strip().lower() in BARE_ACKS:
            # a successful change resets read-type loops (the world changed)
            runs = {k: v for k, v in runs.items() if k[0] == s.tool}
        key = (s.tool, repr(sorted(s.args.items())), s.result)
        runs.setdefault(key, []).append(s.i)
        if len(runs[key]) == min_repeats:
            out.append(Finding("HD005", t.id, runs[key][0], f"`{s.tool}` was called {min_repeats}+ times with identical "
                               "arguments and got the identical result", 0))
    for f in out:  # finalise counts
        key = next(k for k, v in runs.items() if v and v[0] == f.step)
        f.wasted_steps = len(runs[key]) - 1
        f.severity = "error" if len(runs[key]) >= 5 else "warn"
        f.message = f.message.replace(f"{min_repeats}+ times", f"{len(runs[key])} times")
    return out


def redundant_read(t: Trace) -> list[Finding]:
    out = []
    last_read: dict[str, int] = {}
    ack_rereads = {f.step for f in bare_ack(t)}
    tools = t.tool_steps
    prev = None
    for s in tools:
        if _is_write(s) and s.path:
            last_read.pop(s.path, None)
        elif _is_read(s) and s.path:
            after_ack = prev is not None and prev.i in ack_rereads
            if s.path in last_read and not after_ack:
                out.append(Finding("HD006", t.id, s.i, f"{s.path} was read again (first at step {last_read[s.path]}) "
                                   "with no edit in between", 1, "info"))
            last_read.setdefault(s.path, s.i)
        prev = s
    return out


def huge_output(t: Trace, max_tokens: int = 8000) -> list[Finding]:
    return [Finding("HD007", t.id, s.i, f"`{s.tool}` returned ~{len(s.result) // 4:,} tokens in one result", 0, "info")
            for s in t.tool_steps if len(s.result) // 4 > max_tokens]


def unverified_finish(t: Trace) -> list[Finding]:
    final = next((s for s in reversed(t.steps) if s.type == "assistant" and s.text), None)
    if not final or not DONE_CLAIM.search(final.text):
        return []
    tests = [s for s in t.tool_steps if TEST_CMD.search(s.command)]
    edits = [s for s in t.tool_steps if _is_write(s)]
    if tests and TEST_FAIL.search(tests[-1].result):
        return [Finding("HD008", t.id, final.i, f"the agent claimed success, but the last test run (step {tests[-1].i}) failed", 0, "error")]
    if edits and (not tests or tests[-1].i < edits[-1].i):
        return [Finding("HD008", t.id, final.i, "the agent claimed success without running tests after its last edit", 0, "warn")]
    return []


RULES: list[Rule] = [
    Rule("HD001", "bare-ack", "Return a diff or the edited lines (with line numbers) from edit/write tools, not just 'success'.", bare_ack),
    Rule("HD002", "truncated-output", "Truncate from the middle and keep the tail (errors live at the end); say how many lines were cut and how to see them.", truncated_output),
    Rule("HD003", "vague-tool-error", "Validate arguments before running; name the bad argument, what was expected, and a valid example.", vague_tool_error),
    Rule("HD004", "timeout-killed-server", "Run long-lived processes in the background (with a handle to read logs and stop them); don't apply the foreground timeout to them.", timeout_killed_server),
    Rule("HD005", "repeat-loop", "Detect identical repeated calls in the harness and tell the model ('you already ran this; result unchanged').", repeat_loop),
    Rule("HD006", "redundant-read", "Keep file contents in context or return a file version/hash so the model knows nothing changed.", redundant_read),
    Rule("HD007", "huge-output", "Page or summarize large outputs; return counts plus the first/last lines and a way to fetch more.", huge_output),
    Rule("HD008", "unverified-finish", "Make the stop condition check tests (or ask the model to run them) before accepting 'done'.", unverified_finish),
]
RULES_BY_CODE = {r.code: r for r in RULES}


def run_rules(trace: Trace, rules: list[Rule] | None = None) -> list[Finding]:
    return [f for r in (rules or RULES) for f in r.check(trace)]
