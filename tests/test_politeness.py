"""Honest user agent, robots.txt and per-host delay."""

from __future__ import annotations

import threading
import time

import pytest

from csr_scanner import __version__
from csr_scanner.politeness import (
    REPOSITORY_URL,
    HostThrottle,
    RobotsCache,
    RobotsRules,
    build_user_agent,
    origin_of,
    robots_url_for,
)

TOKEN = "CSR-Scanner"


def test_user_agent_names_tool_and_repository():
    ua = build_user_agent("Mozilla/5.0 HeadlessChrome/150.0.0.0 Safari/537.36")
    assert ua.startswith("Mozilla/5.0 HeadlessChrome/150.0.0.0")
    assert f"CSR-Scanner/{__version__}" in ua
    assert REPOSITORY_URL in ua
    assert "CSR-Scanner" in build_user_agent()


def test_origin_and_robots_url():
    assert origin_of("HTTPS://Example.com/a?b") == "https://example.com:443"
    assert origin_of("http://example.com:8080/") == "http://example.com:8080"
    assert robots_url_for("https://example.com/a/b?c=d") == "https://example.com/robots.txt"


class TestRobotsRules:
    def rules(self, text):
        return RobotsRules.parse(text)

    def test_no_rules_allow_everything(self):
        assert self.rules("").can_fetch(TOKEN, "/anything")

    def test_disallow_prefix(self):
        r = self.rules("User-agent: *\nDisallow: /private/")
        assert not r.can_fetch(TOKEN, "/private/page")
        assert r.can_fetch(TOKEN, "/public/")

    def test_empty_disallow_allows_all(self):
        assert self.rules("User-agent: *\nDisallow:").can_fetch(TOKEN, "/x")

    def test_named_group_beats_wildcard(self):
        text = "User-agent: *\nDisallow: /\n\nUser-agent: csr-scanner\nDisallow: /secret"
        r = self.rules(text)
        assert r.can_fetch(TOKEN, "/open")
        assert not r.can_fetch(TOKEN, "/secret/x")
        assert not r.can_fetch("OtherBot", "/open")

    def test_longest_match_wins_and_allow_wins_ties(self):
        r = self.rules("User-agent: *\nDisallow: /a/\nAllow: /a/b/\nDisallow: /t\nAllow: /t")
        assert not r.can_fetch(TOKEN, "/a/x")
        assert r.can_fetch(TOKEN, "/a/b/c")
        assert r.can_fetch(TOKEN, "/t")

    def test_wildcards_and_end_anchor(self):
        r = self.rules("User-agent: *\nDisallow: /*.pdf$\nDisallow: /tmp*/x")
        assert not r.can_fetch(TOKEN, "/doc/file.pdf")
        assert r.can_fetch(TOKEN, "/doc/file.pdf?x=1")
        assert not r.can_fetch(TOKEN, "/tmp123/x")

    def test_robots_txt_itself_is_always_allowed(self):
        assert self.rules("User-agent: *\nDisallow: /").can_fetch(TOKEN, "/robots.txt")

    def test_consecutive_user_agent_lines_share_rules(self):
        r = self.rules("User-agent: a\nUser-agent: csr-scanner\nDisallow: /x")
        assert not r.can_fetch(TOKEN, "/x")

    def test_comments_and_case(self):
        r = self.rules("USER-AGENT: *  # everyone\nDISALLOW: /x # no")
        assert not r.can_fetch(TOKEN, "/x")

    def test_crawl_delay(self):
        r = self.rules("User-agent: *\nCrawl-delay: 4")
        assert r.crawl_delay(TOKEN) == 4.0


class TestRobotsCache:
    def cache(self, status, text="", **kwargs):
        calls = []

        def fetch(url):
            calls.append(url)
            return status, text

        return RobotsCache(fetch, **kwargs), calls

    def test_fetched_once_per_origin(self):
        cache, calls = self.cache(200, "User-agent: *\nDisallow: /no")
        assert cache.check("http://a.test/ok").allowed
        assert not cache.check("http://a.test/no/page").allowed
        assert cache.check("http://b.test/no").allowed is False or True  # other origin: fetched again
        assert calls.count("http://a.test/robots.txt") == 1
        assert "http://b.test/robots.txt" in calls

    def test_404_means_no_restrictions(self):
        cache, _ = self.cache(404)
        assert cache.check("http://a.test/anything").allowed

    def test_5xx_means_disallowed(self):
        cache, _ = self.cache(503)
        decision = cache.check("http://a.test/")
        assert not decision.allowed
        assert "503" in decision.detail

    def test_crawl_delay_is_capped(self):
        cache, _ = self.cache(200, "User-agent: *\nCrawl-delay: 500", max_crawl_delay=7)
        assert cache.check("http://a.test/").crawl_delay == 7

    def test_concurrent_checks_fetch_once(self):
        calls = []

        def slow_fetch(url):
            calls.append(url)
            time.sleep(0.2)
            return 200, "User-agent: *\nDisallow: /x"

        cache = RobotsCache(slow_fetch)
        threads = [threading.Thread(target=cache.check, args=("http://a.test/y",)) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert len(calls) == 1


class TestHostThrottle:
    def test_spaces_requests_to_the_same_host(self):
        now = [0.0]
        slept = []

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds

        throttle = HostThrottle(2.0, clock=lambda: now[0], sleep=sleep)
        assert throttle.wait("a.test") == 0
        assert throttle.wait("a.test") == pytest.approx(2.0)
        assert throttle.wait("a.test") == pytest.approx(2.0)
        assert slept == [pytest.approx(2.0), pytest.approx(2.0)]

    def test_different_hosts_do_not_wait_for_each_other(self):
        throttle = HostThrottle(5.0, clock=lambda: 100.0, sleep=lambda s: None)
        assert throttle.wait("a.test") == 0
        assert throttle.wait("b.test") == 0

    def test_zero_delay_never_waits(self):
        throttle = HostThrottle(0)
        start = time.monotonic()
        for _ in range(100):
            throttle.wait("a.test")
        assert time.monotonic() - start < 0.5

    def test_host_delay_only_grows(self):
        throttle = HostThrottle(1.0)
        throttle.set_host_delay("a.test", 0.1)
        assert throttle.delay_for("a.test") == 1.0
        throttle.set_host_delay("a.test", 3.0)
        assert throttle.delay_for("a.test") == 3.0

    def test_threads_get_distinct_slots(self):
        throttle = HostThrottle(0.1)
        times = []
        lock = threading.Lock()

        def go():
            throttle.wait("a.test")
            with lock:
                times.append(time.monotonic())

        threads = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        times.sort()
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert min(gaps) >= 0.07


# -- against the fixture site ----------------------------------------------------


@pytest.mark.browser
class TestScannerPoliteness:
    def test_requests_carry_the_honest_user_agent(self, scanner, site):
        site.requests.clear()
        scanner.scan(site.url("/ssr/"))
        agents = {r["user_agent"] for r in site.requests if r["path"] in ("/ssr/", "/robots.txt")}
        assert agents, "the fixture server saw no requests"
        for agent in agents:
            assert f"CSR-Scanner/{__version__}" in agent
            assert REPOSITORY_URL in agent
        # The browser's request for the page identifies the tool too, and the
        # default headless browser name is not hidden.
        assert any("HeadlessChrome" in a for a in agents)

    def test_robots_disallowed_page_is_not_fetched(self, make_scanner, site):
        scanner = make_scanner()
        site.requests.clear()
        result = scanner.scan(site.url("/private/page.html"))
        assert result.status == "Skipped"
        assert result.error_category == "RobotsDisallowed"
        assert result.rendering_type == "Not Accessible"
        assert not site.hits("/private/page.html"), "page must not be requested"
        assert site.hits("/robots.txt")

    def test_ignore_robots_fetches_the_page(self, make_scanner, site):
        scanner = make_scanner()
        scanner.config.politeness.respect_robots = False
        scanner.robots = None
        result = scanner.scan(site.url("/private/page.html"))
        assert result.status == "Success"

    def test_http_redirect_into_disallowed_path_is_blocked(self, scanner, site):
        site.requests.clear()
        result = scanner.scan(site.url("/redirect-private"))
        assert result.error_category == "RobotsDisallowed"
        assert not site.hits("/private/page.html")

    def test_delay_between_requests_to_one_host(self, make_scanner, site):
        scanner = make_scanner()
        scanner.throttle = HostThrottle(0.6)
        site.requests.clear()
        scanner.scan(site.url("/ssr/"))
        scanner.scan(site.url("/ssr-utf8/"))
        times = sorted(r["time"] for r in site.requests if r["path"] in ("/ssr/", "/ssr-utf8/", "/robots.txt"))
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert gaps and min(gaps) >= 0.5, gaps

    def test_robots_5xx_blocks_the_site(self, make_scanner, site):
        scanner = make_scanner()
        site.robots_txt, site.robots_status = "", 503
        try:
            result = scanner.scan(site.url("/ssr/"))
        finally:
            site.robots_txt, site.robots_status = None, 200
        assert result.error_category == "RobotsDisallowed"
        assert "503" in result.error_message

    def test_crawl_delay_from_robots_txt_is_applied(self, make_scanner, site):
        scanner = make_scanner()
        site.robots_txt, site.robots_status = "User-agent: *\nCrawl-delay: 2\n", 200
        try:
            scanner.scan(site.url("/ssr/"))
        finally:
            site.robots_txt = None
        assert scanner.throttle.delay_for("127.0.0.1") == 2.0
