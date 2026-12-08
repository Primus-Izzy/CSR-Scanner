"""Error categorisation and retry decisions.

Errors are categorised by exception type first and by message only where the
underlying library gives no better signal (Chromium ``net::ERR_*`` codes).
"""

from __future__ import annotations

import re
import socket
import ssl
from typing import Optional, Tuple

import requests

from .models import ErrorCategory

#: HTTP status codes that are worth retrying.
RETRYABLE_HTTP_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})

#: Categories that are retried (HTTP errors depend on the status code).
RETRYABLE_CATEGORIES = frozenset(
    {
        ErrorCategory.TIMEOUT_ERROR,
        ErrorCategory.NETWORK_ERROR,
        ErrorCategory.BROWSER_ERROR,
    }
)


class ScanError(Exception):
    """An error whose category is already known."""

    def __init__(
        self,
        category: ErrorCategory,
        message: str,
        *,
        http_status: Optional[int] = None,
        retry_after: Optional[float] = None,
        final_url: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.category = category
        self.message = message
        self.http_status = http_status
        self.retry_after = retry_after
        self.final_url = final_url


class RobotsDisallowedError(ScanError):
    """robots.txt does not allow fetching the URL."""

    def __init__(self, message: str, final_url: Optional[str] = None) -> None:
        super().__init__(ErrorCategory.ROBOTS_DISALLOWED, message, final_url=final_url)


_CHROMIUM_NET_ERRORS = (
    ("ERR_NAME_NOT_RESOLVED", ErrorCategory.DNS_ERROR),
    ("ERR_NAME_RESOLUTION_FAILED", ErrorCategory.DNS_ERROR),
    ("ERR_CERT_", ErrorCategory.SSL_ERROR),
    ("ERR_SSL_", ErrorCategory.SSL_ERROR),
    ("ERR_BAD_SSL_CLIENT_AUTH_CERT", ErrorCategory.SSL_ERROR),
    ("ERR_TIMED_OUT", ErrorCategory.TIMEOUT_ERROR),
    ("ERR_CONNECTION_TIMED_OUT", ErrorCategory.TIMEOUT_ERROR),
    ("ERR_CONNECTION_", ErrorCategory.NETWORK_ERROR),
    ("ERR_ADDRESS_", ErrorCategory.NETWORK_ERROR),
    ("ERR_INTERNET_DISCONNECTED", ErrorCategory.NETWORK_ERROR),
    ("ERR_EMPTY_RESPONSE", ErrorCategory.NETWORK_ERROR),
    ("ERR_NETWORK_", ErrorCategory.NETWORK_ERROR),
    ("ERR_PROXY_", ErrorCategory.NETWORK_ERROR),
    ("ERR_TOO_MANY_REDIRECTS", ErrorCategory.HTTP_ERROR),
    ("ERR_HTTP_RESPONSE_CODE_FAILURE", ErrorCategory.HTTP_ERROR),
    ("ERR_INVALID_URL", ErrorCategory.INVALID_URL),
)

_DNS_MESSAGES = (
    "name or service not known",
    "nodename nor servname provided",
    "getaddrinfo failed",
    "no address associated with hostname",
    "temporary failure in name resolution",
    "failed to resolve",
)


def _iter_causes(exc: BaseException):
    """Yield the exception and everything it wraps.

    requests wraps urllib3's ``MaxRetryError`` in its first argument, and
    urllib3 keeps the real reason (``NameResolutionError``, ...) in ``reason``.
    """
    seen = set()
    stack = [exc]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        linked = [getattr(current, "reason", None), current.__cause__, current.__context__]
        linked.extend(getattr(current, "args", ()))
        stack.extend(item for item in linked if isinstance(item, BaseException))


def _is_dns_failure(exc: BaseException) -> bool:
    for cause in _iter_causes(exc):
        if isinstance(cause, socket.gaierror):
            return True
        if type(cause).__name__ == "NameResolutionError":
            return True
    message = str(exc).lower()
    return any(text in message for text in _DNS_MESSAGES)


def _playwright_error_types() -> Tuple[type, ...]:
    try:
        from playwright.async_api import Error as AsyncError
        from playwright.sync_api import Error as SyncError
    except ImportError:  # pragma: no cover - playwright is a hard dependency
        return ()
    return (AsyncError, SyncError)


def _playwright_timeout_types() -> Tuple[type, ...]:
    try:
        from playwright.async_api import TimeoutError as AsyncTimeout
        from playwright.sync_api import TimeoutError as SyncTimeout
    except ImportError:  # pragma: no cover
        return ()
    return (AsyncTimeout, SyncTimeout)


def categorize_error(exc: BaseException) -> ErrorCategory:
    """Map an exception to an :class:`ErrorCategory`."""
    if isinstance(exc, ScanError):
        return exc.category

    # requests / urllib3 (plain HTTP fetches and robots.txt)
    if isinstance(exc, requests.exceptions.SSLError):
        return ErrorCategory.SSL_ERROR
    if isinstance(exc, requests.exceptions.Timeout):
        return ErrorCategory.TIMEOUT_ERROR
    if isinstance(exc, requests.exceptions.ConnectionError):
        if _is_dns_failure(exc):
            return ErrorCategory.DNS_ERROR
        return ErrorCategory.NETWORK_ERROR
    if isinstance(exc, requests.exceptions.TooManyRedirects):
        return ErrorCategory.HTTP_ERROR
    if isinstance(
        exc,
        (
            requests.exceptions.InvalidURL,
            requests.exceptions.MissingSchema,
            requests.exceptions.InvalidSchema,
        ),
    ):
        return ErrorCategory.INVALID_URL
    if isinstance(exc, requests.exceptions.HTTPError):
        return ErrorCategory.HTTP_ERROR

    # Playwright (browser rendering)
    if isinstance(exc, _playwright_timeout_types()):
        return ErrorCategory.TIMEOUT_ERROR
    if isinstance(exc, _playwright_error_types()):
        message = str(exc)
        for code, category in _CHROMIUM_NET_ERRORS:
            if code in message:
                return category
        return ErrorCategory.BROWSER_ERROR

    # Standard library
    if isinstance(exc, socket.gaierror):
        return ErrorCategory.DNS_ERROR
    if isinstance(exc, ssl.SSLError):
        return ErrorCategory.SSL_ERROR
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return ErrorCategory.TIMEOUT_ERROR
    if isinstance(exc, ConnectionError):
        return ErrorCategory.NETWORK_ERROR
    if isinstance(exc, (UnicodeError, ValueError)):
        return ErrorCategory.PARSE_ERROR
    return ErrorCategory.UNKNOWN_ERROR


def is_retryable(category: ErrorCategory, http_status: Optional[int] = None) -> bool:
    """Return True if an error of this kind is worth retrying."""
    if category == ErrorCategory.HTTP_ERROR:
        return http_status in RETRYABLE_HTTP_STATUS
    return category in RETRYABLE_CATEGORIES


_CERT_REASON = re.compile(r"certificate verify failed: ([^(\]'\"]+)", re.IGNORECASE)
_CAUSED_BY = re.compile(r"\(Caused by (\w+)\((.*)\)\)\s*$", re.DOTALL)
_INNER_MESSAGE = re.compile(r"""['"]([^'"]{8,})['"]""")


def describe_error(exc: BaseException) -> str:
    """A short, human readable description of an exception."""
    if isinstance(exc, ScanError):
        return exc.message

    category = categorize_error(exc)
    message = str(exc).strip() or type(exc).__name__

    if category == ErrorCategory.SSL_ERROR:
        match = _CERT_REASON.search(message)
        if match:
            return f"TLS certificate verification failed: {match.group(1).strip()}"
        if "net::ERR_CERT_" in message:
            code = re.search(r"net::(ERR_CERT_\w+)", message)
            return f"TLS certificate rejected by the browser ({code.group(1)})" if code else message
        return f"TLS error: {_shorten(message)}"

    if category == ErrorCategory.DNS_ERROR:
        host = re.search(r"host='([^']+)'", message)
        if host:
            return f"could not resolve host {host.group(1)}"
        return f"DNS lookup failed: {_shorten(message)}"

    if isinstance(exc, requests.exceptions.RequestException):
        errno_text = re.search(r"\[Errno -?\d+\] ([^'\")(]+)", message)
        endpoint = re.search(r"host='([^']+)', port=(\d+)", message)
        if errno_text and endpoint:
            return f"{errno_text.group(1).strip()} ({endpoint.group(1)}:{endpoint.group(2)})"
        caused = _CAUSED_BY.search(message)
        if caused:
            inner = _INNER_MESSAGE.search(caused.group(2))
            detail = inner.group(1) if inner else caused.group(2)
            return f"{caused.group(1)}: {_shorten(detail)}"
        message = re.sub(r"^\w+ConnectionPool\([^)]*\):\s*", "", message)

    # Playwright messages carry a multi-line call log; keep the first line.
    return _shorten(message.splitlines()[0] if message else message)


def _shorten(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."
