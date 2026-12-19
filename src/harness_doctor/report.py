"""Aggregate findings across many traces into a report."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

from .rules import RULES, RULES_BY_CODE, Finding, run_rules
from .trace import Trace


@dataclass
class Report:
    n_traces: int
    n_tool_steps: int
    findings: list[Finding] = field(default_factory=list)
    resolved: dict[str, bool | None] = field(default_factory=dict)

    def by_rule(self) -> list[dict]:
        hits = defaultdict(set)
        wasted = Counter()
        count = Counter()
        for f in self.findings:
            hits[f.rule].add(f.trace_id)
            wasted[f.rule] += f.wasted_steps
            count[f.rule] += 1
        rows = []
        for r in RULES:
            if not count[r.code]:
                continue
            affected = hits[r.code]
            row = {"rule": r.code, "name": r.name, "findings": count[r.code],
                   "traces_affected": len(affected), "pct_traces": len(affected) / max(self.n_traces, 1),
                   "wasted_steps": wasted[r.code], "fix": r.fix}
            known = {k: v for k, v in self.resolved.items() if v is not None}
            with_r = [known[t] for t in affected if t in known]
            without = [v for t, v in known.items() if t not in affected]
            if with_r and without:
                row["resolve_rate_with"] = sum(with_r) / len(with_r)
                row["resolve_rate_without"] = sum(without) / len(without)
            rows.append(row)
        return sorted(rows, key=lambda r: (-r["wasted_steps"], -r["findings"]))

    @property
    def wasted_steps(self) -> int:
        return sum(f.wasted_steps for f in self.findings)

    def to_json(self) -> str:
        return json.dumps({"n_traces": self.n_traces, "n_tool_steps": self.n_tool_steps,
                           "wasted_steps": self.wasted_steps, "rules": self.by_rule(),
                           "findings": [asdict(f) for f in self.findings]}, indent=2)

    def to_markdown(self, examples: int = 2) -> str:
        pct = self.wasted_steps / max(self.n_tool_steps, 1)
        lines = ["# harness-doctor report", "",
                 f"**{self.n_traces} traces · {self.n_tool_steps:,} tool calls · ~{self.wasted_steps:,} wasted calls ({pct:.1%})**", ""]
        rows = self.by_rule()
        if not rows:
            return "\n".join(lines + ["No harness failure patterns found. 🎉"])
        has_rr = any("resolve_rate_with" in r for r in rows)
        head = "| Rule | Pattern | Findings | Traces hit | Wasted calls |" + (" Resolved (hit vs not) |" if has_rr else "")
        lines += [head, "|" + "---|" * (head.count("|") - 1)]
        for r in rows:
            line = f"| {r['rule']} | {r['name']} | {r['findings']} | {r['pct_traces']:.0%} | {r['wasted_steps']} |"
            if has_rr:
                line += (f" {r['resolve_rate_with']:.0%} vs {r['resolve_rate_without']:.0%} |" if "resolve_rate_with" in r else " – |")
            lines.append(line)
        lines += ["", "## What to change in the harness", ""]
        for r in rows:
            lines.append(f"### {r['rule']} {r['name']}")
            lines.append(f"**Fix:** {r['fix']}")
            for f in [f for f in self.findings if f.rule == r["rule"]][:examples]:
                lines.append(f"- `{f.trace_id}` step {f.step}: {f.message}")
            lines.append("")
        return "\n".join(lines)


def diagnose(traces: list[Trace], rules: list[str] | None = None) -> Report:
    selected = [RULES_BY_CODE[c] for c in rules] if rules else None
    rep = Report(n_traces=len(traces), n_tool_steps=sum(len(t.tool_steps) for t in traces))
    for t in traces:
        rep.findings += run_rules(t, selected)
        rep.resolved[t.id] = t.resolved
    return rep
