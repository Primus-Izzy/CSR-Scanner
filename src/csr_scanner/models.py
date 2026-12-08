"""Data models shared by the scanner, the batch runner and the CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class ErrorCategory(Enum):
    """Why a URL could not be analysed."""

    TIMEOUT_ERROR = "TimeoutError"
    HTTP_ERROR = "HTTPError"
    SSL_ERROR = "SSLError"
    NETWORK_ERROR = "NetworkError"
    BROWSER_ERROR = "BrowserError"
    PARSE_ERROR = "ParseError"
    DNS_ERROR = "DNSError"
    INVALID_URL = "InvalidURL"
    UNSUPPORTED_CONTENT = "UnsupportedContent"
    ROBOTS_DISALLOWED = "RobotsDisallowed"
    UNKNOWN_ERROR = "UnknownError"


class RenderingType(Enum):
    """Verdict for a page.

    * ``CLIENT_SIDE_RENDERED``: most of the visible text only exists after
      JavaScript has run (the server sends an app shell).
    * ``SERVER_SIDE_RENDERED``: the server HTML already contains the visible
      text and no client-side framework takes over the markup.
    * ``HYBRID``: the server HTML contains the content and a framework hydrates
      it (for example ``__NEXT_DATA__``, ``__NUXT__``, Astro islands), or the
      server sends most of the content and JavaScript renders a significant
      part of it.
    * ``NOT_ACCESSIBLE``: the page could not be analysed (HTTP error, timeout,
      TLS error, robots.txt, invalid URL, not HTML, ...).
    """

    SERVER_SIDE_RENDERED = "Server-Side Rendered"
    CLIENT_SIDE_RENDERED = "Client-Side Rendered"
    HYBRID = "Hybrid"
    NOT_ACCESSIBLE = "Not Accessible"


class ProcessingStatus(Enum):
    """Outcome of processing one URL."""

    SUCCESS = "Success"
    FAILED = "Failed"
    SKIPPED = "Skipped"


#: Column order of the CSV output.
OUTPUT_COLUMNS = [
    "url",
    "final_url",
    "rendering_type",
    "status",
    "processing_time_sec",
    "timestamp",
    "frameworks",
    "error_category",
    "error_message",
    "retry_count",
    "http_status_code",
    "reasons",
    "raw_text_length",
    "rendered_text_length",
    "raw_text_coverage",
]


def _one_line(value: str) -> str:
    """Collapse newlines so that every CSV record is exactly one line."""
    return " ".join(value.split())


@dataclass
class ProcessingResult:
    """Result of analysing one URL (one row of the CSV output)."""

    url: str
    final_url: str
    rendering_type: str
    status: str
    processing_time_sec: float
    timestamp: str
    frameworks: List[str] = field(default_factory=list)
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    retry_count: int = 0
    http_status_code: Optional[int] = None
    reasons: List[str] = field(default_factory=list)
    raw_text_length: Optional[int] = None
    rendered_text_length: Optional[int] = None
    raw_text_coverage: Optional[float] = None

    @property
    def ok(self) -> bool:
        return self.status == ProcessingStatus.SUCCESS.value

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a flat dictionary with the CSV column names."""

        def opt(value: Any) -> Any:
            return "" if value is None else value

        return {
            "url": self.url,
            "final_url": self.final_url,
            "rendering_type": self.rendering_type,
            "status": self.status,
            "processing_time_sec": round(self.processing_time_sec, 3),
            "timestamp": self.timestamp,
            "frameworks": ",".join(self.frameworks),
            "error_category": self.error_category or "",
            "error_message": _one_line(self.error_message or ""),
            "retry_count": self.retry_count,
            "http_status_code": opt(self.http_status_code),
            "reasons": _one_line("; ".join(self.reasons)),
            "raw_text_length": opt(self.raw_text_length),
            "rendered_text_length": opt(self.rendered_text_length),
            "raw_text_coverage": (
                "" if self.raw_text_coverage is None else f"{self.raw_text_coverage:.2f}"
            ),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProcessingResult":
        """Create a result from a CSV row (used when resuming a batch)."""

        def text(key: str) -> str:
            value = data.get(key)
            return "" if value is None else str(value)

        def opt_int(key: str) -> Optional[int]:
            value = text(key).strip()
            return int(value) if value.isdigit() else None

        def opt_float(key: str) -> Optional[float]:
            try:
                return float(text(key))
            except ValueError:
                return None

        frameworks = [f.strip() for f in text("frameworks").split(",") if f.strip()]
        reasons = [r.strip() for r in text("reasons").split(";") if r.strip()]
        return cls(
            url=text("url"),
            final_url=text("final_url"),
            rendering_type=text("rendering_type"),
            status=text("status"),
            processing_time_sec=opt_float("processing_time_sec") or 0.0,
            timestamp=text("timestamp"),
            frameworks=frameworks,
            error_category=text("error_category") or None,
            error_message=text("error_message") or None,
            retry_count=opt_int("retry_count") or 0,
            http_status_code=opt_int("http_status_code"),
            reasons=reasons,
            raw_text_length=opt_int("raw_text_length"),
            rendered_text_length=opt_int("rendered_text_length"),
            raw_text_coverage=opt_float("raw_text_coverage"),
        )


@dataclass
class RetryConfig:
    """Retry behaviour for transient failures.

    ``max_retries`` is the number of retries after the first attempt, so a URL
    is tried at most ``max_retries + 1`` times.
    """

    max_retries: int = 2
    backoff_base: float = 1.0
    backoff_multiplier: float = 2.0
    max_backoff: float = 60.0

    def get_backoff_delay(self, retry_number: int) -> float:
        """Delay before retry number ``retry_number`` (1-based)."""
        if retry_number < 1:
            return 0.0
        delay = self.backoff_base * (self.backoff_multiplier ** (retry_number - 1))
        return min(delay, self.max_backoff)


@dataclass
class TimeoutConfig:
    """Timeouts in seconds."""

    #: Timeout of each plain HTTP request (connect and read).
    http_request: float = 15.0
    #: Timeout of the browser navigation (until DOMContentLoaded).
    browser_load: float = 20.0
    #: Maximum time to wait for client-side rendering to settle after load.
    javascript_wait: float = 5.0


@dataclass
class BrowserConfig:
    """Headless browser settings (Playwright, Chromium)."""

    headless: bool = True
    disable_images: bool = True
    disable_css: bool = False
    window_width: int = 1280
    window_height: int = 800
    #: Playwright browser channel, e.g. ``"chrome"`` or ``"msedge"``.
    channel: Optional[str] = None
    #: Path to a Chromium-based browser executable.
    executable_path: Optional[str] = None
    #: Analyse pages even if their TLS certificate is invalid.
    ignore_https_errors: bool = False


@dataclass
class PolitenessConfig:
    """How considerate the scanner is towards the sites it visits."""

    #: Minimum number of seconds between two requests to the same host.
    delay: float = 1.0
    #: Check robots.txt before fetching a page.
    respect_robots: bool = True
    #: Upper bound for a ``Crawl-delay`` read from robots.txt.
    max_crawl_delay: float = 30.0


@dataclass
class DetectorConfig:
    """Complete scanner configuration."""

    max_workers: int = 5
    save_progress_interval: int = 10
    timeouts: TimeoutConfig = field(default_factory=TimeoutConfig)
    retry: RetryConfig = field(default_factory=RetryConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    politeness: PolitenessConfig = field(default_factory=PolitenessConfig)


#: Friendlier alias used in the documentation.
ScannerConfig = DetectorConfig


@dataclass
class ProcessingStats:
    """Counters for a batch run."""

    total_urls: int = 0
    processed_urls: int = 0
    successful_urls: int = 0
    failed_urls: int = 0
    skipped_urls: int = 0
    ssr_count: int = 0
    csr_count: int = 0
    hybrid_count: int = 0
    not_accessible_count: int = 0
    total_processing_time: float = 0.0
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    error_breakdown: Dict[str, int] = field(default_factory=dict)
    framework_counts: Dict[str, int] = field(default_factory=dict)

    def add_result(self, result: ProcessingResult) -> None:
        self.processed_urls += 1
        self.total_processing_time += result.processing_time_sec

        if result.status == ProcessingStatus.SUCCESS.value:
            self.successful_urls += 1
        elif result.status == ProcessingStatus.SKIPPED.value:
            self.skipped_urls += 1
        else:
            self.failed_urls += 1

        if result.rendering_type == RenderingType.SERVER_SIDE_RENDERED.value:
            self.ssr_count += 1
        elif result.rendering_type == RenderingType.CLIENT_SIDE_RENDERED.value:
            self.csr_count += 1
        elif result.rendering_type == RenderingType.HYBRID.value:
            self.hybrid_count += 1
        else:
            self.not_accessible_count += 1

        if result.error_category:
            key = result.error_category
            self.error_breakdown[key] = self.error_breakdown.get(key, 0) + 1
        for name in result.frameworks:
            self.framework_counts[name] = self.framework_counts.get(name, 0) + 1

    def get_success_rate(self) -> float:
        if self.processed_urls == 0:
            return 0.0
        return self.successful_urls / self.processed_urls * 100

    def get_elapsed_seconds(self) -> float:
        if not self.start_time or not self.end_time:
            return 0.0
        return (self.end_time - self.start_time).total_seconds()

    def get_processing_speed(self) -> float:
        elapsed = self.get_elapsed_seconds()
        return self.processed_urls / elapsed if elapsed > 0 else 0.0

    def get_average_processing_time(self) -> float:
        if self.processed_urls == 0:
            return 0.0
        return self.total_processing_time / self.processed_urls
