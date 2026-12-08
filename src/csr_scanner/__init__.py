"""CSR Scanner: find out whether web pages are rendered on the client, on the
server, or both.

Quick use::

    from csr_scanner import scan_url

    result = scan_url("https://example.com")
    print(result.rendering_type, result.frameworks, result.reasons)

For many URLs, keep one :class:`Scanner` open (it shares one browser)::

    from csr_scanner import Scanner

    with Scanner() as scanner:
        for url in urls:
            print(scanner.scan(url).to_dict())
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, List, Optional

from ._version import __version__
from .browser import BrowserNotAvailableError
from .models import (
    BrowserConfig,
    DetectorConfig,
    ErrorCategory,
    PolitenessConfig,
    ProcessingResult,
    ProcessingStatus,
    RenderingType,
    RetryConfig,
    ScannerConfig,
    TimeoutConfig,
)
from .scanner import Scanner

__author__ = "Isreal Oyarinde"
__license__ = "GPL-3.0-only"

__all__ = [
    "__version__",
    "BrowserConfig",
    "BrowserNotAvailableError",
    "DetectorConfig",
    "ErrorCategory",
    "PolitenessConfig",
    "ProcessingResult",
    "ProcessingStatus",
    "RenderingType",
    "RetryConfig",
    "Scanner",
    "ScannerConfig",
    "TimeoutConfig",
    "scan_url",
    "scan_urls",
]


def scan_url(url: str, config: Optional[DetectorConfig] = None) -> ProcessingResult:
    """Analyse a single URL (starts and stops a browser)."""
    with Scanner(config) as scanner:
        return scanner.scan(url)


def scan_urls(urls: Iterable[str], config: Optional[DetectorConfig] = None) -> List[ProcessingResult]:
    """Analyse several URLs concurrently; results keep the input order."""
    config = config or DetectorConfig()
    with Scanner(config) as scanner, ThreadPoolExecutor(max_workers=config.max_workers) as pool:
        return list(pool.map(scanner.scan, urls))
