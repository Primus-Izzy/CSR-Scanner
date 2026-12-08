"""Shared fixtures: a local web site and a shared headless browser.

Everything runs against 127.0.0.1; the tests need no internet access.
Tests that need Chromium are skipped (not failed) when it cannot be started,
unless CSR_SCANNER_REQUIRE_BROWSER=1 is set (as in CI).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fixture_server import FixtureServer, make_self_signed_cert  # noqa: E402

from csr_scanner import DetectorConfig, Scanner  # noqa: E402
from csr_scanner.browser import BrowserNotAvailableError, BrowserService  # noqa: E402


def fast_config(**overrides) -> DetectorConfig:
    """A configuration for tests: no delay between requests, short timeouts."""
    config = DetectorConfig()
    config.max_workers = 4
    config.politeness.delay = 0
    config.retry.max_retries = 0
    config.retry.backoff_base = 0.05
    config.timeouts.http_request = 3
    config.timeouts.browser_load = 10
    config.timeouts.javascript_wait = 4
    # Lets a developer point the tests at a browser Playwright did not install.
    config.browser.executable_path = os.environ.get("CSR_SCANNER_BROWSER_PATH") or None
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


@pytest.fixture(scope="session")
def site():
    server = FixtureServer().start()
    yield server
    server.stop()


@pytest.fixture(scope="session")
def tls_site(tmp_path_factory):
    pytest.importorskip("cryptography")
    certfile, keyfile = make_self_signed_cert(tmp_path_factory.mktemp("tls"))
    server = FixtureServer(certfile=certfile, keyfile=keyfile).start()
    yield server
    server.stop()


@pytest.fixture(scope="session")
def browser():
    """One headless Chromium for the whole test session."""
    service = BrowserService(
        fast_config().browser, fast_config().timeouts, max_concurrency=4
    )
    try:
        service.start()
    except BrowserNotAvailableError as exc:
        if os.environ.get("CSR_SCANNER_REQUIRE_BROWSER") == "1":
            raise
        pytest.skip(f"no headless Chromium available: {exc}")
    yield service
    service.close()


@pytest.fixture(scope="session")
def scanner(browser):
    """A scanner without delays that shares the session browser."""
    instance = Scanner(fast_config(), browser=browser)
    instance.start()
    yield instance
    instance.close()


@pytest.fixture()
def make_scanner(browser):
    """Build a scanner with a custom configuration on the shared browser."""

    def build(**overrides) -> Scanner:
        instance = Scanner(fast_config(**overrides), browser=browser)
        instance.start()
        return instance

    return build
