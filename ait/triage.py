"""Classify test failures as product bug, test issue, environment problem or flaky.

Two layers:
1. Deterministic rules: fast, free, explainable, always on.
2. Optional LLM review: reads the error and code snippet, can override the
   rule-based guess, and explains *why* in plain English with a suggested next step.
   Its output is validated; anything malformed falls back to the rule result.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass

from .llm import LLM, extract_json
from .report import Failure

CATEGORIES = ("PRODUCT_BUG", "TEST_ISSUE", "ENVIRONMENT", "FLAKY", "UNKNOWN")


@dataclass
class Verdict:
    category: str
    confidence: str  # high | medium | low
    reason: str
    suggested_action: str
    source: str = "rules"  # rules | llm


ENV_PATTERNS = [
    r"ECONNREFUSED", r"ECONNRESET", r"ENOTFOUND", r"ETIMEDOUT", r"net::ERR_",
    r"Received:\s*(502|503|504)\b", r"Executable doesn't exist", r"browserType\.launch",
    r"Environment not ready", r"socket hang up",
]
TEST_CODE_PATTERNS = [
    r"strict mode violation", r"TypeError", r"ReferenceError", r"SyntaxError",
    r"is not a function", r"Cannot read propert", r"Test timeout of \d+ms exceeded",
]


def classify_rules(f: Failure) -> Verdict:
    err = f.error
    if f.status == "flaky":
        return Verdict("FLAKY", "high", f"Failed, then passed on retry ({f.attempts} attempts).",
                       "Quarantine or fix the wait/synchronisation; check for shared test data.")
    if any(re.search(p, err) for p in ENV_PATTERNS):
        return Verdict("ENVIRONMENT", "high", "Network, gateway or browser-launch error, not an assertion.",
                       "Check the environment/service health and re-run; don't raise a product bug yet.")
    if re.search(r"Received:\s*5\d\d\b", err):
        return Verdict("PRODUCT_BUG", "high", "The application returned a 5xx server error.",
                       "Raise a defect with the request/response from the trace.")
    if any(re.search(p, err) for p in TEST_CODE_PATTERNS):
        return Verdict("TEST_ISSUE", "medium", "Error points at the test code or locator, not the app's behaviour.",
                       "Fix the locator/test code; run the test locally with --debug.")
    if "waiting for" in err and "resolved to" not in err:
        return Verdict("TEST_ISSUE", "medium", "The element was never found; the locator is probably out of date.",
                       "Check whether the UI changed; update the page object locator.")
    if "Expected" in err and "Received" in err:
        return Verdict("PRODUCT_BUG", "medium", "Element/response was found but had the wrong value.",
                       "Compare expected vs received; confirm against the requirement, then raise a defect.")
    return Verdict("UNKNOWN", "low", "No rule matched.", "Investigate the trace manually.")


SYSTEM_PROMPT = (
    "You are a senior QA engineer triaging automated test failures. "
    "Classify each failure as exactly one of: PRODUCT_BUG, TEST_ISSUE, ENVIRONMENT, FLAKY, UNKNOWN. "
    "Be conservative: only say PRODUCT_BUG when the evidence shows the application behaved wrongly. "
    'Reply with JSON only: {"category": "...", "confidence": "high|medium|low", '
    '"reason": "<one sentence>", "suggested_action": "<one sentence>"}'
)


def build_prompt(f: Failure, rule: Verdict) -> str:
    return (
        f"Test: {f.id}\nStatus: {f.status} after {f.attempts} attempt(s)\n"
        f"Rule-based guess: {rule.category} ({rule.reason})\n\n"
        f"Error:\n{f.error[:2500]}\n\nCode snippet:\n{f.snippet[:1200]}"
    )


def classify(f: Failure, llm: LLM | None = None) -> Verdict:
    rule = classify_rules(f)
    if llm is None or rule.category == "FLAKY":  # flaky is a fact from retries, no LLM needed
        return rule
    try:
        data = extract_json(llm.complete(SYSTEM_PROMPT, build_prompt(f, rule)))
        if data.get("category") not in CATEGORIES:
            raise ValueError(f"invalid category {data.get('category')!r}")
        return Verdict(
            category=data["category"],
            confidence=data.get("confidence", "medium"),
            reason=str(data.get("reason", ""))[:300],
            suggested_action=str(data.get("suggested_action", ""))[:300],
            source="llm",
        )
    except Exception:  # noqa: BLE001 - any LLM/network/parse problem -> keep the rule verdict
        return rule


def signature(f: Failure) -> str:
    """Normalise an error so failures with the same root cause group together."""
    first = next((line for line in f.error.splitlines() if line.strip()), "")
    first = re.sub(r"\d+", "N", first)
    first = re.sub(r"[\"'][^\"']*[\"']", "'…'", first)
    return first[:160]


def triage(failures: list[Failure], llm: LLM | None = None) -> list[dict]:
    return [{"test": f.id, "error_signature": signature(f), **asdict(classify(f, llm))} for f in failures]


ICONS = {"PRODUCT_BUG": "🐞", "TEST_ISSUE": "🧪", "ENVIRONMENT": "🌐", "FLAKY": "🎲", "UNKNOWN": "❓"}


def to_markdown(results: list[dict], stats: dict) -> str:
    if not results:
        return "## 🤖 AI failure triage\n\n✅ No failures to triage."
    counts: dict[str, int] = defaultdict(int)
    groups: dict[str, list[str]] = defaultdict(list)
    for r in results:
        counts[r["category"]] += 1
        groups[r["error_signature"]].append(r["test"])

    lines = [
        "## 🤖 AI failure triage",
        "",
        f"{len(results)} failing/flaky test(s) out of "
        f"{stats.get('expected', 0) + stats.get('unexpected', 0) + stats.get('flaky', 0)} executed.",
        "",
        "| Category | Count |",
        "|---|---|",
        *[f"| {ICONS[c]} {c} | {counts[c]} |" for c in CATEGORIES if counts[c]],
        "",
        "| Test | Verdict | Why | Next step |",
        "|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['test']} | {ICONS[r['category']]} {r['category']} ({r['confidence']}, {r['source']}) "
            f"| {r['reason']} | {r['suggested_action']} |"
        )
    shared = {sig: tests for sig, tests in groups.items() if len(tests) > 1}
    if shared:
        lines += ["", "### Likely shared root causes"]
        for sig, tests in shared.items():
            lines.append(f"- **{len(tests)} tests**: `{sig}`")
    return "\n".join(lines)
