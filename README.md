<div align="center">

# 🩺 harness-doctor

### Find the harness bugs hiding in your agent traces

Your agent isn't always the problem. Often it's the **tools you gave it**:<br/>
edits that answer a bare `"success"`, logs cut off right before the error, tool errors that don't say what was wrong.

[![tests](https://github.com/yadavithirwani/harness-doctor/actions/workflows/tests.yml/badge.svg)](https://github.com/yadavithirwani/harness-doctor/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.10+-3776AB?logo=python&logoColor=white)
![deps](https://img.shields.io/badge/dependencies-zero-brightgreen)
![agents](https://img.shields.io/badge/for-coding_agents_%7C_tool_agents-8A2BE2)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

---

## Why

Hugging Face recently read **150,000+ coding-agent trajectories** from their harness leaderboard and found the same failures again and again: edits answered with a bare "success" so the model re-reads the file, long output cut off so the actual error is lost, timeouts that kill servers the agent started, and tool errors that don't name the expected argument. Fixing just those moved one harness from tied 5th to tied 1st.

Those are **harness** bugs, not model bugs, and they're cheap to fix once you can see them. `harness-doctor` reads your own traces and points at them, with the fix for each.

## Install & run

```bash
pip install git+https://github.com/yadavithirwani/harness-doctor.git
harness-doctor runs/*.jsonl                  # markdown report
harness-doctor runs/*.jsonl --format json    # for dashboards
harness-doctor runs/*.jsonl --fail-over 0.15 # CI: fail if >15% of tool calls are wasted
```

Zero dependencies. Works on any harness: native JSONL, or OpenAI-style `messages` with `tool_calls`.

## The rules

| Code | Pattern | What it looks like in a trace | Fix in the harness |
|---|---|---|---|
| **HD001** | bare-ack | `edit_file → "success"`, then `read_file` on the same file | return a diff / edited lines |
| **HD002** | truncated-output | output cut off, agent re-runs with `\| tail` | truncate the middle, keep the tail, say how to get the rest |
| **HD003** | vague-tool-error | `"Error: bad request"` → retry → retry | name the bad argument and what was expected |
| **HD004** | timeout-killed-server | `npm run dev` times out → `connection refused` | run servers in the background with a log handle |
| **HD005** | repeat-loop | same call, same args, same result, 3+ times | detect repeats and tell the model |
| **HD006** | redundant-read | same file read twice with no edit between | keep contents in context / return a version hash |
| **HD007** | huge-output | one result with 8k+ tokens | page or summarize big outputs |
| **HD008** | unverified-finish | "All tests pass!" but the last `pytest` failed, or never ran | check tests before accepting "done" |

`harness-doctor --list-rules` prints them.

## Demo: same agent, two harnesses

`python examples/make_synthetic_traces.py` simulates 150 bug-fix tasks on a **naive** harness and a **fixed** one, then diagnoses both:

| | naive harness | fixed harness |
|---|---|---|
| tool calls | 1,236 | 802 |
| wasted calls | **~661 (54%)** | **0** |
| tasks resolved | 52% | 69% |
| top finding | HD001 bare-ack in 87% of runs | HD008 false "done" in 15% of runs |

<details>
<summary>Sample report (naive harness)</summary>

```
150 traces · 1,236 tool calls · ~661 wasted calls (53.5%)

| Rule  | Pattern               | Findings | Traces hit | Wasted calls | Resolved (hit vs not) |
| HD001 | bare-ack              | 247      | 87%        | 247          | 52% vs 50%            |
| HD003 | vague-tool-error      | 128      | 43%        | 192          | 55% vs 50%            |
| HD002 | truncated-output      | 150      | 100%       | 150          | –                     |
| HD004 | timeout-killed-server | 36       | 24%        | 72           | 44% vs 54%            |
| HD008 | unverified-finish     | 27       | 18%        | 0            | 0% vs 63%             |

### HD004 timeout-killed-server
Fix: Run long-lived processes in the background (with a handle to read logs and stop them) ...
- naive-000 step 10: the harness timeout killed a server the agent started (`npm run dev`);
  1 later call(s) got 'connection refused'
```
</details>

> The demo data is synthetic, so treat the numbers as an illustration of the method. The point is the workflow: **diagnose → fix the tool → re-run → compare**.

## Trace format

```json
{"id": "run-17", "task": "fix test_parser", "resolved": true, "steps": [
  {"type": "tool", "tool": "edit_file", "args": {"path": "parser.py"}, "result": "success"},
  {"type": "tool", "tool": "bash", "args": {"command": "pytest -q"}, "result": "3 passed"},
  {"type": "assistant", "text": "Fixed."}
]}
```

Or pass `{"messages": [...]}` in OpenAI chat format and it is converted for you (`from_openai_messages`). If `resolved` is present, the report shows the resolve rate with vs without each pattern, so you can see which ones actually hurt.

## Python API

```python
from harness_doctor import load_traces, diagnose

report = diagnose(load_traces(["runs/today.jsonl"]))
report.by_rule()        # list of dicts: findings, % traces hit, wasted calls, fix
print(report.to_markdown())
```

Add your own rule: write `def my_rule(trace) -> list[Finding]` and append a `Rule(...)` to `harness_doctor.RULES`.

## Roadmap

- [ ] Adapters for LangSmith, Logfire / OpenTelemetry GenAI spans, Pydantic AI and LangGraph message histories
- [ ] Token-level waste estimates (not just call counts)
- [ ] An HTML report with per-trace timelines

Related: [eval-atlas](https://github.com/yadavithirwani/eval-atlas) (how to evaluate agents beyond "is the answer right?") · [agentic-ai-handbook](https://github.com/yadavithirwani/agentic-ai-handbook)

---
<sub>MIT · built by <a href="https://github.com/yadavithirwani">Yadavi Thirwani</a></sub>
