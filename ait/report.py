"""Parse a Playwright JSON report into flat, typed failure records."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


@dataclass
class Failure:
    title: str
    project: str
    file: str
    status: str  # "unexpected" (failed) or "flaky" (failed, then passed on retry)
    error: str
    snippet: str = ""
    line: int | None = None
    attempts: int = 1
    tags: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        prefix = f"[{self.project}] " if self.project else ""
        return f"{prefix}{self.file} › {self.title}"


def _walk(suite: dict, trail: list[str], out: list[Failure]) -> None:
    names = trail + [suite["title"]] if suite.get("title") and not suite.get("file") == suite.get("title") else trail
    for spec in suite.get("specs", []):
        for test in spec.get("tests", []):
            status = test.get("status")
            if status not in ("unexpected", "flaky"):
                continue
            results = test.get("results", [])
            failed = next((r for r in results if r.get("status") in ("failed", "timedOut")), results[0] if results else {})
            err = failed.get("error") or {}
            out.append(
                Failure(
                    title=" › ".join(names + [spec["title"]]),
                    project=test.get("projectName", ""),
                    file=spec.get("file", suite.get("file", "")),
                    status=status,
                    error=strip_ansi(err.get("message", "")).strip(),
                    snippet=strip_ansi(err.get("snippet", "")),
                    line=(err.get("location") or {}).get("line"),
                    attempts=len(results),
                    tags=spec.get("tags", []),
                )
            )
    for child in suite.get("suites", []):
        _walk(child, names, out)


def load_failures(report_path: str | Path) -> tuple[list[Failure], dict]:
    """Return (failures, stats) from a Playwright JSON report."""
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    failures: list[Failure] = []
    for suite in report.get("suites", []):
        _walk(suite, [], failures)
    return failures, report.get("stats", {})
