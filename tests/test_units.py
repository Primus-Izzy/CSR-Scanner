"""Unit tests that need neither a browser nor a server."""

from __future__ import annotations

import socket
import ssl
from collections import Counter

import pytest
import requests

from csr_scanner import frameworks as fw
from csr_scanner.browser import RenderedPage
from csr_scanner.detection import analyze, tokenize, visible_text, word_overlap
from csr_scanner.errors import (
    ScanError,
    categorize_error,
    describe_error,
    is_retryable,
)
from csr_scanner.fetch import decode_html, parse_retry_after
from csr_scanner.models import (
    OUTPUT_COLUMNS,
    ErrorCategory,
    ProcessingResult,
    ProcessingStats,
    RenderingType,
    RetryConfig,
)
from csr_scanner.retry import RetryManager
from csr_scanner.scanner import normalize_url
from bs4 import BeautifulSoup


# -- detection on synthetic input ---------------------------------------------------

PARAGRAPH = " ".join(f"word{i}" for i in range(60))


def rendered(html, text=None, **kwargs):
    if text is None:
        text = visible_text(BeautifulSoup(html, "html.parser").body)
    return RenderedPage(url="http://x/", document_url="http://x/", status_code=200, html=html, text=text, **kwargs)


def test_identical_html_is_ssr():
    html = f"<html><body><h1>Title</h1><p>{PARAGRAPH}</p></body></html>"
    result = analyze(html, rendered(html))
    assert result.rendering_type == RenderingType.SERVER_SIDE_RENDERED
    assert result.raw_text_coverage == 1.0


def test_empty_root_filled_by_script_is_csr():
    raw = '<html><body><div id="root"></div><script src="/app.js"></script></body></html>'
    after = f'<html><body><div id="root"><h1>T</h1><p>{PARAGRAPH}</p></div></body></html>'
    result = analyze(raw, rendered(after))
    assert result.rendering_type == RenderingType.CLIENT_SIDE_RENDERED
    assert any("#root has no content" in r for r in result.reasons)


def test_half_rendered_page_is_hybrid():
    server = " ".join(f"server{i}" for i in range(60))
    client = " ".join(f"client{i}" for i in range(40))
    raw = f"<html><body><p>{server}</p><div id='x'></div></body></html>"
    after = f"<html><body><p>{server}</p><div id='x'>{client}</div></body></html>"
    result = analyze(raw, rendered(after))
    assert result.rendering_type == RenderingType.HYBRID
    assert any("partially client-rendered" in r for r in result.reasons)


def test_hidden_and_noscript_text_is_not_visible():
    soup = BeautifulSoup(
        "<body><p>shown</p><p hidden>hidden</p><p style='display:none'>gone</p>"
        "<noscript>enable javascript</noscript><script>var a='code'</script></body>",
        "html.parser",
    )
    assert visible_text(soup.body) == "shown"


def test_tokenizer_counts_cjk_characters_and_lowercases():
    assert tokenize("Hello WORLD") == ["hello", "world"]
    assert len(tokenize("こんにちは世界")) == 7


def test_word_overlap_handles_joined_inline_elements():
    raw = ["blog", "about", "contact", "hello"]
    assert word_overlap(raw, Counter(["blogabout", "contact", "hello"])) == 3
    assert word_overlap(raw, Counter(["unknown"])) == 0


def test_page_that_only_mentions_frameworks_is_not_flagged():
    html = "<html><body><p>We compare React, Vue, Angular, Next.js and Nuxt in this long article.</p></body></html>"
    assert fw.static_signatures(BeautifulSoup(html, "html.parser")) == {}


def test_static_framework_signatures():
    html = (
        '<html><body><div id="__next"></div><script id="__NEXT_DATA__" type="application/json">{}</script>'
        '<app-root ng-version="17.0.0"></app-root><script src="/js/jquery-3.7.1.min.js"></script></body></html>'
    )
    found = fw.static_signatures(BeautifulSoup(html, "html.parser"))
    assert {"Next.js", "Angular", "jQuery"} <= set(found)
    merged = fw.combine(found)
    assert "React" in merged  # implied by Next.js
    assert fw.ordered(merged)[0] == "Next.js"


# -- fetch helpers --------------------------------------------------------------------


def test_decode_html_uses_header_meta_and_utf8():
    text = "café – naïve"
    assert decode_html(text.encode("utf-8")) == text
    assert decode_html(text.encode("cp1252"), "text/html; charset=windows-1252") == text
    meta = b'<html><head><meta charset="iso-8859-1"></head><body>caf\xe9</body></html>'
    assert "café" in decode_html(meta)
    assert decode_html(b"\xef\xbb\xbfabc") == "abc"


def test_parse_retry_after():
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after("garbage") is None
    assert parse_retry_after(None) is None


# -- URL normalisation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("example.com", "http://example.com"),
        ("  https://example.com/a?b=1 ", "https://example.com/a?b=1"),
        ("//example.com/x", "http://example.com/x"),
    ],
)
def test_normalize_url_accepts(value, expected):
    assert normalize_url(value) == (expected, None)


@pytest.mark.parametrize("value", ["", None, "nan", "ftp://example.com", "http://", "a b.com", "http://x:99999999"])
def test_normalize_url_rejects(value):
    url, problem = normalize_url(value)
    assert url is None and problem


# -- errors and retry -------------------------------------------------------------------------


def test_error_categories():
    assert categorize_error(ScanError(ErrorCategory.HTTP_ERROR, "x")) == ErrorCategory.HTTP_ERROR
    assert categorize_error(requests.exceptions.ConnectTimeout()) == ErrorCategory.TIMEOUT_ERROR
    assert categorize_error(requests.exceptions.SSLError("bad")) == ErrorCategory.SSL_ERROR
    assert categorize_error(requests.exceptions.ConnectionError("refused")) == ErrorCategory.NETWORK_ERROR
    assert categorize_error(socket.gaierror(-2, "Name or service not known")) == ErrorCategory.DNS_ERROR
    assert categorize_error(ssl.SSLError("x")) == ErrorCategory.SSL_ERROR
    assert categorize_error(RuntimeError("?")) == ErrorCategory.UNKNOWN_ERROR


def test_dns_failure_inside_requests_exception():
    from urllib3.exceptions import MaxRetryError, NameResolutionError

    inner = NameResolutionError("nope.invalid", None, socket.gaierror(-2, "Name or service not known"))
    error = requests.exceptions.ConnectionError(MaxRetryError(None, "/", inner))
    assert categorize_error(error) == ErrorCategory.DNS_ERROR


def test_retryable_decisions():
    assert is_retryable(ErrorCategory.TIMEOUT_ERROR)
    assert is_retryable(ErrorCategory.HTTP_ERROR, 503)
    assert is_retryable(ErrorCategory.HTTP_ERROR, 429)
    assert not is_retryable(ErrorCategory.HTTP_ERROR, 404)
    assert not is_retryable(ErrorCategory.SSL_ERROR)
    assert not is_retryable(ErrorCategory.DNS_ERROR)
    assert not is_retryable(ErrorCategory.ROBOTS_DISALLOWED)


class TestRetryManager:
    def manager(self, retries=2):
        sleeps = []
        return RetryManager(RetryConfig(max_retries=retries, backoff_base=1.0), sleep=sleeps.append), sleeps

    def test_succeeds_after_transient_errors(self):
        manager, sleeps = self.manager()
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise ScanError(ErrorCategory.HTTP_ERROR, "busy", http_status=503)
            return "ok"

        assert manager.execute(flaky) == ("ok", 2)
        assert sleeps == [1.0, 2.0]

    def test_gives_up_after_max_retries_and_reports_count(self):
        manager, _ = self.manager(retries=1)
        calls = []

        def broken():
            calls.append(1)
            raise ScanError(ErrorCategory.TIMEOUT_ERROR, "slow")

        with pytest.raises(ScanError) as info:
            manager.execute(broken)
        assert len(calls) == 2 and info.value.retry_count == 1

    def test_permanent_errors_are_not_retried(self):
        manager, sleeps = self.manager()
        calls = []

        def gone():
            calls.append(1)
            raise ScanError(ErrorCategory.HTTP_ERROR, "gone", http_status=404)

        with pytest.raises(ScanError):
            manager.execute(gone)
        assert len(calls) == 1 and not sleeps

    def test_retry_after_header_is_respected(self):
        manager, sleeps = self.manager()
        calls = []

        def throttled():
            calls.append(1)
            if len(calls) == 1:
                raise ScanError(ErrorCategory.HTTP_ERROR, "slow down", http_status=429, retry_after=7)
            return "ok"

        manager.execute(throttled)
        assert sleeps == [7.0]


# -- models --------------------------------------------------------------------------------------


def test_result_round_trips_through_csv_row():
    result = ProcessingResult(
        url="http://a.test", final_url="http://a.test/x", rendering_type="Hybrid", status="Success",
        processing_time_sec=1.2345, timestamp="2026-01-01T00:00:00+00:00", frameworks=["Next.js", "React"],
        retry_count=1, http_status_code=200, reasons=["one", "two\nlines"],
        raw_text_length=10, rendered_text_length=12, raw_text_coverage=0.83,
    )
    row = result.to_dict()
    assert list(row) == OUTPUT_COLUMNS
    assert "\n" not in row["reasons"]
    again = ProcessingResult.from_dict(row)
    assert again.frameworks == ["Next.js", "React"] and again.http_status_code == 200
    assert again.raw_text_coverage == pytest.approx(0.83)


def test_stats_count_each_outcome():
    stats = ProcessingStats()
    for kind, status, error, frameworks in [
        ("Server-Side Rendered", "Success", None, []),
        ("Client-Side Rendered", "Success", None, ["React"]),
        ("Not Accessible", "Failed", "HTTPError", []),
        ("Not Accessible", "Skipped", "RobotsDisallowed", []),
    ]:
        stats.add_result(ProcessingResult("u", "u", kind, status, 1.0, "t", frameworks, error_category=error))
    assert (stats.ssr_count, stats.csr_count, stats.not_accessible_count) == (1, 1, 2)
    assert (stats.successful_urls, stats.failed_urls, stats.skipped_urls) == (2, 1, 1)
    assert stats.error_breakdown == {"HTTPError": 1, "RobotsDisallowed": 1}
    assert stats.framework_counts == {"React": 1}
    assert stats.get_success_rate() == 50.0
