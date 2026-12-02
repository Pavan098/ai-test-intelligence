"""Intelligent test selection: run only the tests affected by a change.

How it decides, in order:
1. Global files (config, package.json, lockfile, global setup) -> run everything.
2. A changed spec file -> run that spec.
3. Import graph: a spec is affected if it imports the changed file directly
   or through other modules (e.g. spec -> BookingPage.ts -> factories.ts).
   Fixture-aware: every spec imports the shared fixtures file, so passing
   through it would select everything. Instead the tool works out which
   fixtures use the changed classes (e.g. LoginPage -> `loginPage`, `loggedIn`)
   and selects only the specs that destructure those fixtures.
4. Path rules from `.ait.json` for files the import graph can't see
   (e.g. the application source the tests drive through the browser).
5. Docs-only changes select nothing.
"""
from __future__ import annotations

import fnmatch
import json
import re
from collections import defaultdict
from pathlib import Path

IMPORT_RE = re.compile(r"""(?:import|export)\s[^'"]*?from\s+['"](\.[^'"]+)['"]|require\(\s*['"](\.[^'"]+)['"]\s*\)""")
SOURCE_EXT = (".ts", ".tsx", ".js", ".mjs", ".cjs")

DEFAULT_CONFIG = {
    "spec_glob": "tests/**/*.spec.ts",
    "run_all_on": ["playwright.config.ts", "package.json", "package-lock.json", "global-setup.ts", "tsconfig.json"],
    "ignore": ["*.md", "docs/**", ".github/**", "LICENSE"],
    "hubs": ["src/fixtures/index.ts"],
    "rules": {},
}


def load_config(root: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = root / ".ait.json"
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    return cfg


def _resolve(from_file: Path, spec: str, root: Path) -> str | None:
    base = (from_file.parent / spec).resolve()
    for candidate in [base, *[base.with_name(base.name + ext) for ext in SOURCE_EXT], *[base / f"index{ext}" for ext in SOURCE_EXT]]:
        if candidate.is_file():
            try:
                return candidate.relative_to(root.resolve()).as_posix()
            except ValueError:
                return None
    return None


def build_reverse_graph(root: Path) -> dict[str, set[str]]:
    """Map each file -> set of files that import it."""
    reverse: dict[str, set[str]] = defaultdict(set)
    for path in root.rglob("*"):
        if path.suffix not in SOURCE_EXT or "node_modules" in path.parts or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        for m in IMPORT_RE.finditer(path.read_text(encoding="utf-8", errors="ignore")):
            target = _resolve(path, m.group(1) or m.group(2), root)
            if target:
                reverse[target].add(rel)
    return reverse


EXPORT_RE = re.compile(
    r"export\s+(?:default\s+)?(?:abstract\s+)?(?:class|function|const|let|interface|type|enum)\s+(\w+)"
)
FIXTURE_DEF_RE = re.compile(r"^\s+(\w+):\s*async\s*\(\s*\{([^}]*)\}", re.MULTILINE)
DESTRUCTURE_RE = re.compile(r"async\s*\(\s*\{([^}]*)\}")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else ""


def _exports(path: Path) -> set[str]:
    return set(EXPORT_RE.findall(_read(path)))


def _names(destructured: str) -> set[str]:
    """`{ loggedIn: search, page }` -> {"loggedIn", "page"}"""
    return {part.split(":")[0].strip() for part in destructured.split(",") if part.strip()}


def _affected_fixtures(hub: Path, symbols: set[str], whole_file: bool = False) -> set[str] | None:
    """Fixtures in a `test.extend({...})` hub that use any changed symbol, directly or via other fixtures.
    Returns None when the hub has no parseable fixtures (caller then selects every importer)."""
    text = _read(hub)
    defs = list(FIXTURE_DEF_RE.finditer(text))
    if not defs:
        return None
    if whole_file:
        return {m.group(1) for m in defs}
    bodies = {m.group(1): text[m.end(): defs[i + 1].start() if i + 1 < len(defs) else len(text)] for i, m in enumerate(defs)}
    deps = {m.group(1): _names(m.group(2)) for m in defs}
    affected = {name for name, body in bodies.items() if any(re.search(rf"\b{re.escape(s)}\b", body) for s in symbols)}
    changed = True
    while changed:  # propagate: a fixture that depends on an affected fixture is affected
        new = {name for name, d in deps.items() if d & affected} - affected
        affected |= new
        changed = bool(new)
    return affected


def _fixtures_used(spec: Path) -> set[str]:
    used: set[str] = set()
    for m in DESTRUCTURE_RE.finditer(_read(spec)):
        used |= _names(m.group(1))
    return used


def _match(path: str, pattern: str) -> bool:
    return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path, pattern.replace("**/", ""))


def select_tests(root: str | Path, changed: list[str]) -> dict:
    root = Path(root)
    cfg = load_config(root)
    all_specs = sorted(p.relative_to(root).as_posix() for p in root.glob(cfg["spec_glob"]))
    reverse = build_reverse_graph(root)
    selected: set[str] = set()
    reasons: dict[str, str] = {}

    for change in (c.strip().lstrip("./") for c in changed if c.strip()):
        if any(_match(change, g) for g in cfg["run_all_on"]):
            return {"run_all": True, "reason": f"{change} affects every test", "tests": all_specs}
        if any(_match(change, g) for g in cfg["ignore"]):
            continue
        if change in all_specs:
            selected.add(change)
            reasons.setdefault(change, "spec changed")
            continue

        # Walk the import graph upwards from the changed file to every spec that depends on it.
        # Fixture "hub" files are not walked through blindly (every spec imports them);
        # they are resolved per fixture below.
        hubs = set(cfg["hubs"])
        queue, seen = [change], {change}
        symbols = _exports(root / change)
        hub_hits: set[str] = set()
        while queue:
            current = queue.pop()
            for importer in reverse.get(current, ()):
                if importer in seen:
                    continue
                seen.add(importer)
                if importer in all_specs:
                    selected.add(importer)
                    reasons.setdefault(importer, f"imports {change}")
                elif importer in hubs:
                    hub_hits.add(importer)
                else:
                    symbols |= _exports(root / importer)
                    queue.append(importer)

        for hub in hub_hits | ({change} & hubs):
            affected = _affected_fixtures(root / hub, symbols, whole_file=change == hub)
            for spec in sorted(s for s in reverse.get(hub, ()) if s in all_specs):
                used = _fixtures_used(root / spec)
                hit = sorted(used & affected) if affected is not None else ["(all)"]
                if hit:
                    selected.add(spec)
                    reasons.setdefault(spec, f"uses fixture {', '.join(hit)} ({change})")

        for pattern, targets in cfg["rules"].items():
            if _match(change, pattern):
                for spec in all_specs:
                    if any(_match(spec, t) for t in targets):
                        selected.add(spec)
                        reasons.setdefault(spec, f"rule {pattern} ({change})")

    tests = sorted(selected)
    return {
        "run_all": False,
        "tests": tests,
        "reasons": reasons,
        "saved": f"{len(all_specs) - len(tests)} of {len(all_specs)} spec files skipped",
    }
