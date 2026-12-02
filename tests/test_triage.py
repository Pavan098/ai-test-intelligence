from pathlib import Path

import pytest

from ait.report import Failure, load_failures, strip_ansi
from ait.triage import classify, classify_rules, signature, to_markdown, triage

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def mixed():
    failures, stats = load_failures(FIXTURES / "mixed-results.json")
    return {f.title.split(" › ")[-1]: f for f in failures}, stats


class FakeLLM:
    def __init__(self, reply: str):
        self.reply, self.calls = reply, 0

    def complete(self, system: str, prompt: str) -> str:
        self.calls += 1
        return self.reply


# ---------- report parsing ----------

def test_report_parses_failed_and_flaky_but_not_passed(mixed):
    by_title, stats = mixed
    assert len(by_title) == 7
    assert "happy path" not in by_title
    assert stats["unexpected"] == 6 and stats["flaky"] == 1


def test_ansi_colour_codes_are_removed(mixed):
    by_title, _ = mixed
    assert "\x1b[" not in by_title["total shows price for two seats"].error
    assert strip_ansi("\x1b[31mred\x1b[39m") == "red"


def test_describe_block_is_part_of_title(mixed):
    by_title, _ = mixed
    assert by_title["gateway is reachable"].title == "Payments API › gateway is reachable"


# ---------- rule-based classification (real Playwright errors) ----------

@pytest.mark.parametrize(
    "title, expected",
    [
        ("total shows price for two seats", "PRODUCT_BUG"),   # wrong value rendered
        ("refund returns 200", "PRODUCT_BUG"),                # 5xx from the app
        ("pay button opens payment", "TEST_ISSUE"),           # strict mode violation
        ("promo banner is visible", "TEST_ISSUE"),            # locator never resolved
        ("helper builds receipt", "TEST_ISSUE"),              # TypeError in test code
        ("gateway is reachable", "ENVIRONMENT"),              # ECONNREFUSED
        ("seat map loads", "FLAKY"),                          # passed on retry
    ],
)
def test_rules_classify_real_failures(mixed, title, expected):
    by_title, _ = mixed
    assert classify_rules(by_title[title]).category == expected


def test_real_framework_assertion_failure_is_product_bug():
    failures, _ = load_failures(FIXTURES / "assertion-failure-results.json")
    assert len(failures) == 1
    assert failures[0].project == "chromium"
    assert classify_rules(failures[0]).category == "PRODUCT_BUG"


def test_unmatched_error_is_unknown():
    f = Failure(title="t", project="p", file="f", status="unexpected", error="something odd")
    assert classify_rules(f).category == "UNKNOWN"


# ---------- LLM layer ----------

def test_llm_verdict_overrides_rules(mixed):
    by_title, _ = mixed
    llm = FakeLLM('Sure! ```json\n{"category": "TEST_ISSUE", "confidence": "high", '
                  '"reason": "Expected value is stale test data.", "suggested_action": "Update fixture."}\n```')
    v = classify(by_title["total shows price for two seats"], llm)
    assert (v.category, v.source, v.confidence) == ("TEST_ISSUE", "llm", "high")


@pytest.mark.parametrize("reply", ["not json at all", '{"category": "MAYBE_BUG"}', ""])
def test_bad_llm_output_falls_back_to_rules(mixed, reply):
    by_title, _ = mixed
    v = classify(by_title["gateway is reachable"], FakeLLM(reply))
    assert (v.category, v.source) == ("ENVIRONMENT", "rules")


def test_llm_errors_fall_back_to_rules(mixed):
    class Boom:
        def complete(self, system, prompt):
            raise TimeoutError("api down")

    by_title, _ = mixed
    assert classify(by_title["refund returns 200"], Boom()).source == "rules"


def test_flaky_is_not_sent_to_llm(mixed):
    by_title, _ = mixed
    llm = FakeLLM('{"category": "PRODUCT_BUG"}')
    assert classify(by_title["seat map loads"], llm).category == "FLAKY"
    assert llm.calls == 0


# ---------- grouping & output ----------

def test_same_root_cause_gets_same_signature():
    a = Failure("a", "chromium", "f", "unexpected", "Error: Timed out 5000ms waiting for 'BK1A2B3C'")
    b = Failure("b", "firefox", "f", "unexpected", "Error: Timed out 3000ms waiting for 'BK9Z8Y7X'")
    assert signature(a) == signature(b)


def test_markdown_summary(mixed):
    by_title, stats = mixed
    md = to_markdown(triage(list(by_title.values())), stats)
    assert "| 🐞 PRODUCT_BUG | 2 |" in md
    assert "| 🧪 TEST_ISSUE | 3 |" in md
    assert "8 executed" in md


def test_markdown_when_everything_passes():
    assert "No failures" in to_markdown([], {})
