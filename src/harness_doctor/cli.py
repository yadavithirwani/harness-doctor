"""Command line: harness-doctor traces/*.jsonl [--format md|json] [--rules HD001,HD003]"""
from __future__ import annotations

import argparse
import sys

from .report import diagnose
from .rules import RULES
from .trace import load_traces


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="harness-doctor", description="Find harness failure patterns in agent traces.")
    p.add_argument("paths", nargs="*", help=".json or .jsonl trace files")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--rules", help="comma-separated rule codes to run (default: all)")
    p.add_argument("--list-rules", action="store_true")
    p.add_argument("--fail-over", type=float, default=None,
                   help="exit 1 if wasted calls exceed this fraction of tool calls (for CI)")
    a = p.parse_args(argv)
    if a.list_rules:
        for r in RULES:
            print(f"{r.code}  {r.name:<22} {r.fix}")
        return 0
    if not a.paths:
        p.error("give at least one trace file")
    rep = diagnose(load_traces(a.paths), a.rules.split(",") if a.rules else None)
    print(rep.to_markdown() if a.format == "md" else rep.to_json())
    if a.fail_over is not None and rep.wasted_steps / max(rep.n_tool_steps, 1) > a.fail_over:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
