"""The scanner must give the right verdict and frameworks on every page of
the fixture site (see ``fixture_expectations.py``)."""

from __future__ import annotations

import pytest
from fixture_expectations import DETECTION_FIXTURES, TLS_FIXTURE, Expected

pytestmark = pytest.mark.browser


def _check(result, expected: Expected) -> None:
    assert result.rendering_type == expected.rendering_type, result.reasons
    assert sorted(result.frameworks) == sorted(expected.frameworks), result.reasons
    reasons = " | ".join(result.reasons)
    assert reasons, "every verdict needs at least one reason"
    if expected.reason:
        assert expected.reason in reasons or expected.reason in (result.error_message or "")
    if expected.final_path:
        assert result.final_url.rstrip("/").endswith(expected.final_path.rstrip("/"))
    if expected.error_category:
        assert result.error_category == expected.error_category
        assert result.status == "Failed"
    else:
        assert result.status == "Success"
        assert result.error_category is None
    if expected.http_status:
        assert result.http_status_code == expected.http_status


@pytest.mark.parametrize("expected", DETECTION_FIXTURES, ids=lambda e: e.id)
def test_fixture_verdict(scanner, site, expected):
    result = scanner.scan(site.url(expected.path))
    _check(result, expected)


def test_invalid_tls_certificate(make_scanner, tls_site):
    scanner = make_scanner()
    result = scanner.scan(tls_site.url(TLS_FIXTURE.path))
    _check(result, TLS_FIXTURE)


def test_invalid_tls_certificate_accepted_with_insecure(browser, tls_site):
    # `browser` is requested only so the test is skipped, like the others, when Chromium
    # cannot start; it needs its own browser because ignore_https_errors is per launch.
    from conftest import fast_config
    from csr_scanner import Scanner

    config = fast_config()
    config.browser.ignore_https_errors = True
    with Scanner(config) as insecure:
        result = insecure.scan(tls_site.url("/ssr/"))
    assert result.rendering_type == "Server-Side Rendered", result.reasons


def test_result_columns_are_filled(scanner, site):
    row = scanner.scan(site.url("/react/")).to_dict()
    assert row["frameworks"] == "React"
    assert row["raw_text_length"] == 0 or int(row["raw_text_length"]) < 50
    assert int(row["rendered_text_length"]) > 500
    assert float(row["raw_text_coverage"]) < 0.1
    assert row["timestamp"]
