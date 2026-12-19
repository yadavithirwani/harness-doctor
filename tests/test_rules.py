import json

from harness_doctor import diagnose, from_openai_messages, run_rules, trace_from_dict
from harness_doctor.cli import main


def T(*steps, resolved=None, id="t"):
    return trace_from_dict({"id": id, "resolved": resolved, "steps": list(steps)})


def tool(name, result="", error=False, **args):
    return {"type": "tool", "tool": name, "args": args, "result": result, "error": error}


def say(text):
    return {"type": "assistant", "text": text}


def codes(trace):
    return [f.rule for f in run_rules(trace)]


def test_bare_ack_then_reread():
    t = T(tool("edit_file", "success", path="a.py"), tool("read_file", "x = 1", path="a.py"))
    assert "HD001" in codes(t)
    # an edit that returns a diff is fine
    t2 = T(tool("edit_file", "@@ -1 +1 @@\n-x=0\n+x=1", path="a.py"), tool("read_file", "x = 1", path="a.py"))
    assert "HD001" not in codes(t2)


def test_truncated_output_rerun():
    t = T(tool("bash", "line\n" * 5 + "[truncated 400 lines]", command="pytest -q"),
          tool("bash", "E AssertionError", command="pytest -q | tail -50"))
    f = [f for f in run_rules(t) if f.rule == "HD002"][0]
    assert f.wasted_steps == 1


def test_vague_error_vs_helpful_error():
    vague = T(tool("search", "Error: invalid input", error=True, q="x"), tool("search", "ok", query="x"))
    assert "HD003" in codes(vague)
    helpful = T(tool("search", "Error: unknown argument 'q'; expected 'query'", error=True, q="x"),
                tool("search", "ok", query="x"))
    assert "HD003" not in codes(helpful)


def test_timeout_kills_server():
    t = T(tool("bash", "Command timed out after 120s", command="npm run dev"),
          tool("bash", "curl: (7) Failed to connect: Connection refused", command="curl localhost:3000"))
    f = [f for f in run_rules(t) if f.rule == "HD004"][0]
    assert f.severity == "error" and f.wasted_steps == 2


def test_repeat_loop():
    t = T(*[tool("bash", "same", command="ls")] * 4)
    f = [f for f in run_rules(t) if f.rule == "HD005"][0]
    assert f.wasted_steps == 3


def test_redundant_read_not_after_edit():
    t = T(tool("read_file", "x", path="a.py"), tool("read_file", "x", path="a.py"))
    assert "HD006" in codes(t)
    t2 = T(tool("read_file", "x", path="a.py"), tool("write_file", "wrote 3 lines", path="a.py"),
           tool("read_file", "y", path="a.py"))
    assert "HD006" not in codes(t2)


def test_huge_output():
    assert "HD007" in codes(T(tool("bash", "x" * 40_000, command="cat big.log")))


def test_unverified_finish():
    failed = T(tool("edit_file", "@@ diff", path="a.py"), tool("bash", "1 failed, 3 passed", command="pytest"),
               say("Fixed! All tests pass."))
    assert [f.severity for f in run_rules(failed) if f.rule == "HD008"] == ["error"]
    no_tests = T(tool("edit_file", "@@ diff", path="a.py"), say("Done, the bug is fixed."))
    assert [f.severity for f in run_rules(no_tests) if f.rule == "HD008"] == ["warn"]
    good = T(tool("edit_file", "@@ diff", path="a.py"), tool("bash", "4 passed", command="pytest"), say("Fixed."))
    assert "HD008" not in codes(good)


def test_openai_adapter():
    msgs = [
        {"role": "user", "content": "fix it"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "function": {"name": "edit_file", "arguments": json.dumps({"path": "a.py"})}}]},
        {"role": "tool", "tool_call_id": "1", "content": "ok"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "2", "function": {"name": "read_file", "arguments": json.dumps({"path": "a.py"})}}]},
        {"role": "tool", "tool_call_id": "2", "content": "x = 1"},
    ]
    t = from_openai_messages(msgs)
    assert [s.tool for s in t.tool_steps] == ["edit_file", "read_file"]
    assert "HD001" in codes(t)


def test_report_and_cli(tmp_path):
    bad = {"id": "bad", "resolved": False, "steps": [tool("edit_file", "ok", path="a.py"), tool("read_file", "x", path="a.py")]}
    good = {"id": "good", "resolved": True, "steps": [tool("read_file", "x", path="a.py")]}
    rep = diagnose([trace_from_dict(bad), trace_from_dict(good)])
    row = rep.by_rule()[0]
    assert row["rule"] == "HD001" and row["resolve_rate_with"] == 0 and row["resolve_rate_without"] == 1
    assert "HD001" in rep.to_markdown()
    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps(bad) + "\n" + json.dumps(good) + "\n")
    assert main([str(p), "--format", "json"]) == 0
    assert main([str(p), "--fail-over", "0.1"]) == 1
