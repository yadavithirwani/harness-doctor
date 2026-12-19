"""Generate synthetic coding-agent traces with known harness problems, then diagnose them.

Two simulated harnesses solve the same 150 tasks:
  * "naive":  edit tools return "success", output is cut from the end, errors are vague,
              servers run in the foreground under a 120s timeout
  * "fixed":  edit tools return diffs, output keeps the tail, errors name the bad argument,
              servers run in the background

    python examples/make_synthetic_traces.py   # writes examples/traces_{naive,fixed}.jsonl and prints both reports
"""
import json
import random
from pathlib import Path

from harness_doctor import diagnose, load_traces

HERE = Path(__file__).parent


def tool(name, result, error=False, **args):
    return {"type": "tool", "tool": name, "args": args, "result": result, "error": error}


def make_trace(i: int, fixed: bool, rng: random.Random) -> dict:
    f = f"src/module_{i % 17}.py"
    steps = [{"type": "user", "text": f"Fix the failing test in {f}"},
             tool("read_file", "def f(x):\n    return x + 1\n" * 20, path=f)]
    budget_hit = 0  # wasted calls make an unresolved run more likely
    for k in range(rng.randint(1, 3)):
        steps.append(tool("edit_file", f"@@ -2 +2 @@\n-    return x + {k + 1}\n+    return x + {k + 2}" if fixed else "success",
                          path=f, old=f"x + {k + 1}", new=f"x + {k + 2}"))
        if not fixed and rng.random() < 0.7:
            steps.append(tool("read_file", f"def f(x):\n    return x + {k + 2}\n", path=f)); budget_hit += 1
    if rng.random() < 0.4:
        if fixed:
            steps.append(tool("grep", "Error: unknown argument 'q'; expected 'pattern' (e.g. pattern='def f')", error=True, q="def f"))
        else:
            steps.append(tool("grep", "Error: bad request", error=True, q="def f"))
            steps.append(tool("grep", "Error: bad request", error=True, query="def f")); budget_hit += 1
        steps.append(tool("grep", f"{f}:1:def f(x):", pattern="def f"))
    if rng.random() < 0.25:
        if fixed:
            steps.append(tool("bash_background", "started pid 4242; logs: /tmp/dev.log", command="npm run dev"))
            steps.append(tool("bash", "HTTP/1.1 200 OK", command="curl -I localhost:3000"))
        else:
            steps.append(tool("bash", "Command timed out after 120s", command="npm run dev"))
            steps.append(tool("bash", "curl: (7) Failed to connect to localhost port 3000: Connection refused",
                              command="curl -I localhost:3000")); budget_hit += 2
    failing = rng.random() < 0.3
    long_log = "".join(f"test_{k} PASSED\n" for k in range(60))
    tail = "FAILED tests/test_mod.py::test_f - AssertionError\n1 failed, 60 passed" if failing else "61 passed"
    if fixed:
        steps.append(tool("bash", "[… 40 lines cut; full log: /tmp/pytest.log]\n" + long_log[-300:] + tail, command="pytest -q"))
    else:
        steps.append(tool("bash", long_log[:400] + "\n[truncated 2,431 chars]", command="pytest -q"))
        steps.append(tool("bash", tail, command="pytest -q | tail -5")); budget_hit += 1
    if failing and rng.random() < 0.5:
        steps.append({"type": "assistant", "text": "Fixed the bug, all tests pass."})
        resolved = False
    else:
        steps.append({"type": "assistant", "text": "Fixed." if not failing else "One test still fails; stopping here."})
        resolved = not failing and rng.random() > 0.08 * budget_hit
    return {"id": f"{'fixed' if fixed else 'naive'}-{i:03d}", "harness": "fixed" if fixed else "naive",
            "task": f"fix {f}", "resolved": resolved, "steps": steps}


if __name__ == "__main__":
    for name in ("naive", "fixed"):
        rng = random.Random(42)
        path = HERE / f"traces_{name}.jsonl"
        path.write_text("".join(json.dumps(make_trace(i, name == "fixed", rng)) + "\n" for i in range(150)))
        rep = diagnose(load_traces([path]))
        solved = sum(rep.resolved.values()) / len(rep.resolved)
        print(f"\n{'=' * 70}\nHARNESS: {name}   resolved {solved:.0%}\n{'=' * 70}")
        print(rep.to_markdown(examples=1))
