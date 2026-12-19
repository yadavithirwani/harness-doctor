"""A small, harness-agnostic trace format plus loaders.

A trace is one agent run on one task. Each step is either a tool call (with its
result) or an assistant / user message. Every harness logs differently, so
adapters convert their logs into this shape and the rules only see this.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class Step:
    i: int
    type: str                      # "tool" | "assistant" | "user"
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    result: str = ""
    error: bool = False
    text: str = ""                 # assistant / user text
    duration_s: float | None = None

    @property
    def path(self) -> str | None:
        for k in ("path", "file_path", "file", "filename", "target_file"):
            v = self.args.get(k)
            if isinstance(v, str):
                return v
        return None

    @property
    def command(self) -> str:
        for k in ("command", "cmd", "script"):
            v = self.args.get(k)
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                return " ".join(map(str, v))
        return ""


@dataclass
class Trace:
    id: str
    steps: list[Step]
    task: str = ""
    resolved: bool | None = None
    harness: str = ""
    model: str = ""

    @property
    def tool_steps(self) -> list[Step]:
        return [s for s in self.steps if s.type == "tool"]


def _step(i: int, d: dict[str, Any]) -> Step:
    args = d.get("args") or d.get("arguments") or d.get("input") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {"raw": args}
    return Step(
        i=i,
        type=d.get("type", "tool" if d.get("tool") else "assistant"),
        tool=d.get("tool") or d.get("tool_name") or d.get("name"),
        args=args,
        result=str(d.get("result", d.get("output", "")) or ""),
        error=bool(d.get("error") or d.get("is_error")),
        text=d.get("text") or d.get("content") or "",
        duration_s=d.get("duration_s"),
    )


def trace_from_dict(d: dict[str, Any]) -> Trace:
    """Native format: {"id", "task", "resolved", "steps": [{type, tool, args, result, error, text}]}.
    Also accepts {"messages": [...]} in OpenAI chat format."""
    if "messages" in d and "steps" not in d:
        t = from_openai_messages(d["messages"], id=str(d.get("id", "trace")))
        t.task, t.resolved = d.get("task", ""), d.get("resolved")
        return t
    return Trace(
        id=str(d.get("id", "trace")),
        task=d.get("task", ""),
        resolved=d.get("resolved"),
        harness=d.get("harness", ""),
        model=d.get("model", ""),
        steps=[_step(i, s) for i, s in enumerate(d.get("steps", []))],
    )


def from_openai_messages(messages: list[dict[str, Any]], id: str = "trace") -> Trace:
    """Convert OpenAI-style chat messages (assistant tool_calls + tool results) into a Trace."""
    pending: dict[str, Step] = {}
    steps: list[Step] = []
    for m in messages:
        role = m.get("role")
        if role == "assistant":
            if m.get("content"):
                steps.append(Step(i=len(steps), type="assistant", text=str(m["content"])))
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                s = _step(len(steps), {"type": "tool", "tool": fn.get("name"), "args": fn.get("arguments", {})})
                steps.append(s)
                pending[tc.get("id", str(s.i))] = s
        elif role == "tool":
            s = pending.pop(m.get("tool_call_id", ""), None)
            if s is not None:
                s.result = str(m.get("content", ""))
                s.error = bool(m.get("is_error"))
        elif role == "user" and steps:
            steps.append(Step(i=len(steps), type="user", text=str(m.get("content", ""))))
    return Trace(id=id, steps=steps)


def load_traces(paths: Iterable[str | Path]) -> list[Trace]:
    """Load .json (one trace or a list) and .jsonl (one trace per line) files."""
    out: list[Trace] = []
    for p in map(Path, paths):
        text = p.read_text()
        if p.suffix == ".jsonl":
            out += [trace_from_dict(json.loads(line)) for line in text.splitlines() if line.strip()]
        else:
            data = json.loads(text)
            out += [trace_from_dict(d) for d in (data if isinstance(data, list) else [data])]
    return out
