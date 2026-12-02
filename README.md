# ai-test-intelligence

[![CI](https://github.com/Pavan098/ai-test-intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/Pavan098/ai-test-intelligence/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

## What this repo does

A command-line tool, written in Python, that sits next to a Playwright test suite and answers three questions a QA team asks every day:

1. **"The pipeline is red. Is it a real bug?"** → `ait triage` reads the Playwright report and sorts every failure into *product bug*, *test issue*, *environment* or *flaky*, with a reason and a next step. Ten failures from one outage are grouped as one root cause.
2. **"Do we need to run the full regression for this small PR?"** → `ait select` reads the changed files and the code's import graph, then lists only the tests that can be affected. Every pick comes with a reason.
3. **"Can we get a first draft of tests from this user story?"** → `ait generate` asks an LLM to write a spec using the framework's existing page objects and fixtures, then saves it as a **draft for a human to review**.

The AI is optional. Without an API key, triage and selection run on deterministic rules, so CI never breaks because a key is missing or an LLM is down.

### Where it's used

It runs in the CI pipeline of [PlaywrightAutomation / skybook-ts-framework](https://github.com/Pavan098/PlaywrightAutomation/tree/main/skybook-ts-framework):

```
Pull request ──► ait select ──► run only impacted tests ──► fast feedback
Main branch  ──► full sharded run ──► quality gate ──fail──► ait triage ──► summary in the job page
```

## Details

AI-assisted tooling that makes a Playwright suite faster to run and cheaper to maintain:

| Command | Problem it solves | How |
|---|---|---|
| `ait triage` | Someone has to read every red CI run and decide whether it's a real bug, a broken test, the environment, or flakiness | Rules plus an optional LLM classify every failure, explain why, suggest a next step, and group failures that share a root cause |
| `ait select` | Every PR runs the full regression, even for a one-line change | Fixture-aware import-graph analysis picks only the specs affected by the changed files |
| `ait generate` | Writing tests from acceptance criteria is slow and repetitive | An LLM drafts a spec using the framework's **real page objects and fixtures**, saved as a DRAFT for human review |

It's built for my [PlaywrightAutomation](https://github.com/Pavan098/PlaywrightAutomation/tree/main/skybook-ts-framework) framework and works with any Playwright project. It uses **only the Python standard library** and is **safe without an API key**: every feature that can fall back to deterministic rules does, so CI never breaks because an LLM is unavailable.

## 1. Failure triage

```bash
ait triage reports/results.json            # Markdown summary, also written to the GitHub job summary
ait triage reports/results.json --json triage.json
```

Example output from [a real Playwright report](tests/fixtures/mixed-results.json) (rules only, no LLM):

| Category | Count |
|---|---|
| 🐞 PRODUCT_BUG | 2 |
| 🧪 TEST_ISSUE | 3 |
| 🌐 ENVIRONMENT | 1 |
| 🎲 FLAKY | 1 |

| Test | Verdict | Why |
|---|---|---|
| Checkout › total shows price for two seats | 🐞 PRODUCT_BUG | Element was found but had the wrong value |
| Checkout › pay button opens payment | 🧪 TEST_ISSUE | Strict-mode violation: the locator matches 2 elements |
| Checkout › promo banner is visible | 🧪 TEST_ISSUE | Element never found; locator probably out of date |
| Checkout › seat map loads | 🎲 FLAKY | Failed, then passed on retry |
| Payments API › gateway is reachable | 🌐 ENVIRONMENT | `ECONNREFUSED`, not an assertion |
| Payments API › refund returns 200 | 🐞 PRODUCT_BUG | App returned a 5xx |

**Design decisions**
- **Rules first, LLM second.** Rules are free, instant and explainable. The LLM only reviews what the rules guessed and can override it with a reason.
- **LLM output is never trusted blindly.** Replies are parsed and checked against the allowed categories. Bad JSON, an unknown category, a timeout or an API error all fall back to the rule verdict (see the unit tests).
- **Flaky is a fact, not an opinion.** "Failed, then passed on retry" comes from the report, so it's never sent to the LLM.
- **Grouping by root cause.** Error messages are normalised (numbers and IDs stripped), so 10 failures caused by one outage show up as one group.

## 2. Intelligent test selection

```bash
ait select --root ../PlaywrightAutomation/skybook-ts-framework --changed src/pages/BookingPage.ts
```
```json
{
  "tests": ["tests/a11y/accessibility.spec.ts", "tests/ui/booking-e2e.spec.ts"],
  "reasons": {
    "tests/a11y/accessibility.spec.ts": "uses fixture bookingPage (src/pages/BookingPage.ts)",
    "tests/ui/booking-e2e.spec.ts": "uses fixture bookingPage (src/pages/BookingPage.ts)"
  },
  "saved": "4 of 6 spec files skipped"
}
```

How it decides:
1. **Global files** (`playwright.config.ts`, `package.json`, lockfile, global setup): run everything.
2. **Import graph**: builds a reverse dependency graph of every `.ts`/`.js` file and walks upwards from the changed file.
3. **Fixture-aware**: every spec imports the shared fixtures file, so a plain import graph would select everything. Instead it parses `test.extend({...})`, finds which fixtures use the changed classes (following fixture-to-fixture dependencies such as `loggedIn` → `loginPage`), and selects only the specs that destructure those fixtures.
4. **Path rules** in `.ait.json` for code the tests reach through the browser instead of imports:
   ```json
   { "rules": { "demo-app/public/**": ["tests/ui/**", "tests/a11y/**"] } }
   ```
5. **Docs-only changes** select nothing.

Results on the real framework:

| Changed file | Specs run | Skipped |
|---|---|---|
| `src/pages/BookingPage.ts` | 2 | 4 of 6 |
| `src/api/BookingApiClient.ts` | 3 | 3 of 6 |
| `src/pages/LoginPage.ts` | 4 | 2 of 6 |
| `README.md` | 0 | 6 of 6 |

Use it in CI with `npx playwright test $(ait select --format args --base origin/main)`.

## 3. Test generation from user stories

```bash
export AIT_PROVIDER=anthropic ANTHROPIC_API_KEY=...
ait generate examples/cancel-booking.md --framework ../PlaywrightAutomation/skybook-ts-framework
# -> generated/cancel-booking.spec.ts   (DRAFT, for review)
```

The prompt includes the framework's fixtures, page objects, API client and data factories, and tells the model to use only those, so it doesn't invent selectors. Where a page-object method is missing, the draft gets a `TODO` and `test.fixme` instead. Drafts are never committed or run automatically: **a human reviews every test.**

## Enabling the LLM (optional)

| Provider | Environment variables |
|---|---|
| Anthropic | `AIT_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`, optional `AIT_MODEL` |
| OpenAI / Azure / Ollama | `AIT_PROVIDER=openai`, `OPENAI_API_KEY`, optional `AIT_MODEL`, `OPENAI_BASE_URL` |

In GitHub Actions, store the key as a repository secret. Never commit it.

## Getting started

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -v
ait triage tests/fixtures/mixed-results.json --no-llm
```

## Testing

There are 38 unit tests. The triage fixtures are **real Playwright JSON reports**, produced by running deliberately failing tests (strict-mode violation, `ECONNREFUSED`, `TypeError`, retry-then-pass, and so on), not hand-written JSON. The LLM layer is tested with fake clients for good replies, malformed replies, invalid categories and API errors.

```
ait/
├── report.py      Playwright JSON → Failure records (ANSI stripped)
├── triage.py      rules + LLM review + root-cause grouping + Markdown
├── selection.py   fixture-aware import-graph test selection
├── generate.py    user story → draft spec using real page objects
├── llm.py         dependency-free Anthropic / OpenAI-compatible client
└── cli.py         `ait triage | select | generate`
```

---
Author: **Pavan Motwani**, Senior QA Automation Engineer
