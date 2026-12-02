from pathlib import Path

import pytest

from ait.selection import select_tests

REPO = Path(__file__).parent / "fixtures" / "sample_repo"
LOGIN, BOOKING, API = "tests/ui/login.spec.ts", "tests/ui/booking.spec.ts", "tests/api/bookings.api.spec.ts"


@pytest.mark.parametrize(
    "changed, expected",
    [
        # LoginPage -> fixtures loginPage + loggedIn (depends on loginPage) -> login & booking specs
        (["src/pages/LoginPage.ts"], [BOOKING, LOGIN]),
        # SearchPage is only used by the loggedIn fixture -> login spec is skipped
        (["src/pages/SearchPage.ts"], [BOOKING]),
        # transitive: BasePage <- LoginPage & SearchPage <- their fixtures
        (["src/pages/BasePage.ts"], [BOOKING, LOGIN]),
        # API client: imported directly by the API spec, and via the `api` fixture by booking
        (["src/api/BookingApiClient.ts"], [API, BOOKING]),
        # data factory: booking imports it directly; API client imports it -> API spec
        (["src/data/factories.ts"], [API, BOOKING]),
        # the fixtures file itself -> every spec that imports it
        (["src/fixtures/index.ts"], [BOOKING, LOGIN]),
        # a spec itself
        ([API], [API]),
        # path rule from .ait.json: front-end change -> UI tests only
        (["demo-app/public/app.js"], [BOOKING, LOGIN]),
        # docs only -> nothing
        (["README.md"], []),
    ],
)
def test_selects_affected_specs(changed, expected):
    result = select_tests(REPO, changed)
    assert result["run_all"] is False
    assert result["tests"] == expected


def test_global_config_change_runs_everything():
    result = select_tests(REPO, ["playwright.config.ts"])
    assert result["run_all"] is True
    assert len(result["tests"]) == 3


def test_reasons_explain_each_selection():
    result = select_tests(REPO, ["src/pages/LoginPage.ts"])
    assert result["reasons"][LOGIN] == "uses fixture loginPage (src/pages/LoginPage.ts)"
    assert result["reasons"][BOOKING] == "uses fixture loggedIn (src/pages/LoginPage.ts)"
    assert result["saved"] == "1 of 3 spec files skipped"


def test_hub_without_parseable_fixtures_falls_back_to_all_importers(tmp_path):
    (tmp_path / "src/fixtures").mkdir(parents=True)
    (tmp_path / "src/pages").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/pages/P.ts").write_text("export class P {}")
    (tmp_path / "src/fixtures/index.ts").write_text("import { P } from '../pages/P';\nexport const test = makeTest(P);")
    (tmp_path / "tests/a.spec.ts").write_text("import { test } from '../src/fixtures';")
    assert select_tests(tmp_path, ["src/pages/P.ts"])["tests"] == ["tests/a.spec.ts"]


def test_leading_dot_slash_is_ignored():
    assert select_tests(REPO, ["./" + API])["tests"] == [API]
