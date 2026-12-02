"""Command-line entry point: `ait triage | select | generate`."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import generate as gen
from .llm import get_llm
from .report import load_failures
from .selection import select_tests
from .triage import to_markdown, triage


def cmd_triage(args: argparse.Namespace) -> int:
    failures, stats = load_failures(args.report)
    llm = None if args.no_llm else get_llm()
    results = triage(failures, llm)
    md = to_markdown(results, stats)
    print(md)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2), encoding="utf-8")
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md + "\n")
    if not llm and not args.no_llm:
        print("\n_(No LLM configured: rule-based verdicts only. See README to enable.)_", file=sys.stderr)
    return 0


def _git_changed(root: Path, base: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"], cwd=root, capture_output=True, text=True, check=True
    )
    return out.stdout.splitlines()


def cmd_select(args: argparse.Namespace) -> int:
    root = Path(args.root)
    changed = args.changed or _git_changed(root, args.base)
    result = select_tests(root, changed)
    if args.format == "args":
        # Space-separated spec list for `npx playwright test $(ait select ...)`.
        # run_all lists every spec; empty output means nothing was affected (caller decides, e.g. smoke).
        print(" ".join(result["tests"]))
    else:
        print(json.dumps(result, indent=2))
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    llm = get_llm()
    if llm is None:
        print("generate needs an LLM. Set AIT_PROVIDER and the matching API key (see README).", file=sys.stderr)
        return 2
    out = gen.generate(Path(args.story), Path(args.framework), llm, Path(args.out))
    print(f"Draft written to {out}. Review it before moving it into tests/.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ait", description="AI-assisted test intelligence for Playwright suites")
    sub = p.add_subparsers(dest="command", required=True)

    t = sub.add_parser("triage", help="classify failures in a Playwright JSON report")
    t.add_argument("report", help="path to Playwright results.json")
    t.add_argument("--json", help="also write verdicts to this JSON file")
    t.add_argument("--no-llm", action="store_true", help="rules only, even if an LLM is configured")
    t.set_defaults(func=cmd_triage)

    s = sub.add_parser("select", help="pick the tests affected by changed files")
    s.add_argument("--root", default=".", help="root of the Playwright project")
    s.add_argument("--changed", nargs="*", help="changed files (default: git diff against --base)")
    s.add_argument("--base", default="origin/main", help="git base ref when --changed is not given")
    s.add_argument("--format", choices=["json", "args"], default="json")
    s.set_defaults(func=cmd_select)

    g = sub.add_parser("generate", help="draft a Playwright test from a user story")
    g.add_argument("story", help="markdown file with the user story and acceptance criteria")
    g.add_argument("--framework", default=".", help="root of the Playwright project (for page-object context)")
    g.add_argument("--out", default="generated", help="output folder for drafts")
    g.set_defaults(func=cmd_generate)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
