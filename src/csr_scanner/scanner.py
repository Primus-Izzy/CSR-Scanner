"""Scan one URL: fetch the server HTML, render the page, compare the two."""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from typing import Optional, Tuple
from urllib.parse import urldefrag, urlsplit

from .browser import BrowserNotAvailableError, BrowserService, RenderedPage
from .detection import Analysis, analyze
from .errors import RobotsDisallowedError, ScanError, categorize_error, describe_error
from .fetch import Fetcher, RawPage
from .models import (
    DetectorConfig,
    ErrorCategory,
    ProcessingResult,
    ProcessingStatus,
    RenderingType,
)
from .politeness import MAX_ROBOTS_BYTES, HostThrottle, RobotsCache, host_of
from .retry import RetryManager

logger = logging.getLogger(__name__)

_META_REFRESH = re.compile(r"<meta[^>]+http-equiv\s*=\s*[\"']?refresh", re.IGNORECASE)


def normalize_url(value: object) -> Tuple[Optional[str], Optional[str]]:
    """Return ``(url, None)`` or ``(None, reason)`` for an input value.

    Values without a scheme get ``http://`` (the server's redirects then
    decide on HTTPS). Only http and https URLs are accepted.
    """
    text = "" if value is None else str(value).strip()
    if not text or text.lower() in ("nan", "none", "null"):
        return None, "empty URL"
    if any(char.isspace() for char in text):
        return None, "URL contains whitespace"
    if text.startswith("//"):
        text = "http:" + text
    elif "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        return None, f"unsupported URL scheme '{parts.scheme}'"
    try:
        hostname = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError as exc:
        return None, f"invalid URL: {exc}"
    if not hostname:
        return None, "URL has no host"
    return text, None


def _same_document(a: str, b: str) -> bool:
    return urldefrag(a)[0].rstrip("/") == urldefrag(b)[0].rstrip("/")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Scanner:
    """Analyse URLs. Thread-safe: one instance can serve many worker threads.

    Use it as a context manager so that the browser is closed::

        with Scanner(config) as scanner:
            result = scanner.scan("https://example.com")
    """

    def __init__(
        self,
        config: Optional[DetectorConfig] = None,
        browser: Optional[BrowserService] = None,
    ) -> None:
        self.config = config or DetectorConfig()
        self.browser = browser or BrowserService(
            self.config.browser, self.config.timeouts, max_concurrency=self.config.max_workers
        )
        self._owns_browser = browser is None
        self.throttle = HostThrottle(self.config.politeness.delay)
        self.retry = RetryManager(self.config.retry)
        self.fetcher: Optional[Fetcher] = None
        self.robots: Optional[RobotsCache] = None
        self._start_lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> "Scanner":
        with self._start_lock:
            if self.fetcher is not None:
                return self
            self.browser.start()
            self.fetcher = Fetcher(
                self.browser.user_agent,
                timeout=self.config.timeouts.http_request,
                verify=not self.config.browser.ignore_https_errors,
            )
            if self.config.politeness.respect_robots:
                self.robots = RobotsCache(
                    self._fetch_robots, max_crawl_delay=self.config.politeness.max_crawl_delay
                )
        return self

    def close(self) -> None:
        if self._owns_browser:
            self.browser.close()

    def __enter__(self) -> "Scanner":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def user_agent(self) -> str:
        return self.browser.user_agent

    # -- politeness ----------------------------------------------------------

    def _fetch_robots(self, robots_url: str) -> Tuple[int, str]:
        assert self.fetcher is not None
        return self.fetcher.get_text(
            robots_url, MAX_ROBOTS_BYTES, before_request=lambda u: self.throttle.wait(host_of(u))
        )

    def _before_page_request(self, url: str) -> None:
        """robots.txt check and per-host delay before fetching a page."""
        host = host_of(url)
        if self.robots is not None:
            decision = self.robots.check(url)
            if decision.crawl_delay:
                self.throttle.set_host_delay(host, decision.crawl_delay)
            if not decision.allowed:
                raise RobotsDisallowedError(decision.detail, final_url=url)
        self.throttle.wait(host)

    # -- scanning ------------------------------------------------------------

    def _render(self, url: str) -> RenderedPage:
        self.throttle.wait(host_of(url))
        rendered = self.browser.render(url)
        if rendered.status_code is not None and rendered.status_code >= 400:
            raise ScanError(
                ErrorCategory.HTTP_ERROR,
                f"the browser received HTTP {rendered.status_code} although plain HTTP did not",
                http_status=rendered.status_code,
                final_url=rendered.document_url,
            )
        return rendered

    def _scan_once(self, url: str) -> Tuple[Analysis, RawPage, RenderedPage]:
        assert self.fetcher is not None
        raw = self.fetcher.get_page(url, before_request=self._before_page_request)
        rendered = self._render(raw.final_url)
        redirect_note = None
        if not _same_document(rendered.document_url, raw.final_url):
            how = "meta refresh" if _META_REFRESH.search(raw.html) else "JavaScript"
            target = urldefrag(rendered.document_url)[0]
            redirect_note = (
                f"client-side redirect ({how}) from {raw.final_url} to {target}; "
                "the verdict describes the target page"
            )
            raw = self.fetcher.get_page(target, before_request=self._before_page_request)
        analysis = analyze(
            raw.html,
            rendered,
            client_redirect=redirect_note,
            javascript_wait=self.config.timeouts.javascript_wait,
        )
        return analysis, raw, rendered

    def scan(self, url: str) -> ProcessingResult:
        """Analyse one URL. Never raises for problems with the site itself."""
        started = time.monotonic()
        normalized, problem = normalize_url(url)
        if normalized is None:
            return ProcessingResult(
                url=str(url),
                final_url="",
                rendering_type=RenderingType.NOT_ACCESSIBLE.value,
                status=ProcessingStatus.FAILED.value,
                processing_time_sec=time.monotonic() - started,
                timestamp=_now(),
                error_category=ErrorCategory.INVALID_URL.value,
                error_message=problem,
                reasons=[f"invalid input: {problem}"],
            )

        self.start()
        try:
            (analysis, raw, rendered), retries = self.retry.execute(
                lambda: self._scan_once(normalized), label=normalized
            )
        except BrowserNotAvailableError:
            raise
        except RobotsDisallowedError as exc:
            return ProcessingResult(
                url=str(url),
                final_url=exc.final_url or normalized,
                rendering_type=RenderingType.NOT_ACCESSIBLE.value,
                status=ProcessingStatus.SKIPPED.value,
                processing_time_sec=time.monotonic() - started,
                timestamp=_now(),
                error_category=exc.category.value,
                error_message=exc.message,
                reasons=["not fetched because robots.txt disallows it (use --ignore-robots to override)"],
            )
        except Exception as exc:
            category = categorize_error(exc)
            message = describe_error(exc)
            status_code = getattr(exc, "http_status", None)
            logger.debug("Scan of %s failed: %s", normalized, message, exc_info=True)
            return ProcessingResult(
                url=str(url),
                final_url=getattr(exc, "final_url", None) or normalized,
                rendering_type=RenderingType.NOT_ACCESSIBLE.value,
                status=ProcessingStatus.FAILED.value,
                processing_time_sec=time.monotonic() - started,
                timestamp=_now(),
                error_category=category.value,
                error_message=message,
                retry_count=getattr(exc, "retry_count", 0),
                http_status_code=status_code,
                reasons=[f"{category.value}: {message}"],
            )

        return ProcessingResult(
            url=str(url),
            final_url=urldefrag(rendered.document_url)[0] or raw.final_url,
            rendering_type=analysis.rendering_type.value,
            status=ProcessingStatus.SUCCESS.value,
            processing_time_sec=time.monotonic() - started,
            timestamp=_now(),
            frameworks=analysis.frameworks,
            retry_count=retries,
            http_status_code=raw.status_code,
            reasons=analysis.reasons,
            raw_text_length=analysis.raw_text_length,
            rendered_text_length=analysis.rendered_text_length,
            raw_text_coverage=analysis.raw_text_coverage,
        )
