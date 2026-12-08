"""Plain HTTP fetching: the page as a client without JavaScript sees it."""

from __future__ import annotations

import codecs
import email.utils
import logging
import re
import time
import warnings
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from urllib3.exceptions import InsecureRequestWarning

from .errors import ScanError
from .models import ErrorCategory

logger = logging.getLogger(__name__)

#: HTML larger than this is truncated before analysis.
MAX_HTML_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 10
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_HTML_TYPES = ("text/html", "application/xhtml+xml")

_META_CHARSET = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_\-:.]+)""", re.IGNORECASE
)
# WHATWG: these labels are decoded as windows-1252.
_WINDOWS_1252_ALIASES = {"iso-8859-1", "iso8859-1", "latin1", "latin-1", "l1", "us-ascii", "ascii"}


@dataclass
class RawPage:
    """The server's HTML for a URL after following HTTP redirects."""

    requested_url: str
    final_url: str
    status_code: int
    html: str
    content_type: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    redirects: List[str] = field(default_factory=list)


def charset_from_content_type(content_type: str) -> Optional[str]:
    match = re.search(r"charset\s*=\s*[\"']?([^;\"'\s]+)", content_type or "", re.IGNORECASE)
    return match.group(1) if match else None


def _usable_encoding(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    label = label.strip().lower()
    if label in _WINDOWS_1252_ALIASES:
        return "cp1252"
    try:
        return codecs.lookup(label).name
    except LookupError:
        return None


def decode_html(body: bytes, content_type: str = "") -> str:
    """Decode HTML bytes like a browser would.

    Order: byte order mark, charset in the Content-Type header, ``<meta
    charset>`` in the first 4 KiB, UTF-8, windows-1252.
    """
    if body.startswith(codecs.BOM_UTF8):
        return body[len(codecs.BOM_UTF8):].decode("utf-8", errors="replace")
    if body.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return body.decode("utf-16", errors="replace")
    encoding = _usable_encoding(charset_from_content_type(content_type))
    if encoding is None:
        match = _META_CHARSET.search(body[:4096])
        if match:
            encoding = _usable_encoding(match.group(1).decode("ascii", "ignore"))
    if encoding:
        return body.decode(encoding, errors="replace")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("cp1252", errors="replace")


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Seconds from a Retry-After header (delta seconds or HTTP date)."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - time.time())


def _looks_like_html(prefix: bytes) -> bool:
    head = prefix[:1024].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<!--")) or (
        b"<html" in head or b"<body" in head
    )


class Fetcher:
    """Fetch pages and robots.txt with ``requests``.

    ``before_request(url)`` is called before every request, including every
    redirect hop. The scanner uses it to apply robots.txt and the per-host
    delay. It may raise to stop the fetch.
    """

    def __init__(
        self,
        user_agent: str,
        timeout: float = 15.0,
        verify: bool = True,
        max_bytes: int = MAX_HTML_BYTES,
        max_redirects: int = MAX_REDIRECTS,
    ) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        self.verify = verify
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        if not verify:
            # Only when the user explicitly asked to ignore certificate errors.
            warnings.filterwarnings("ignore", category=InsecureRequestWarning)

    @property
    def headers(self) -> Dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

    def _get(self, url: str) -> requests.Response:
        return requests.get(
            url,
            headers=self.headers,
            timeout=(self.timeout, self.timeout),
            allow_redirects=False,
            stream=True,
            verify=self.verify,
        )

    def _read_body(self, response: requests.Response, limit: int) -> bytes:
        deadline = time.monotonic() + self.timeout
        chunks: List[bytes] = []
        size = 0
        for chunk in response.iter_content(chunk_size=65536):
            chunks.append(chunk)
            size += len(chunk)
            if size >= limit:
                logger.debug("Truncating %s at %d bytes", response.url, limit)
                break
            if time.monotonic() > deadline:
                raise ScanError(
                    ErrorCategory.TIMEOUT_ERROR,
                    f"downloading {response.url} took longer than {self.timeout:g}s",
                )
        return b"".join(chunks)[:limit]

    def get_page(
        self, url: str, before_request: Optional[Callable[[str], None]] = None
    ) -> RawPage:
        """GET an HTML page, following redirects one hop at a time."""
        redirects: List[str] = []
        current = url
        for _ in range(self.max_redirects + 1):
            if before_request is not None:
                before_request(current)
            response = self._get(current)
            try:
                status = response.status_code
                location = response.headers.get("Location")
                if status in _REDIRECT_CODES and location:
                    redirects.append(current)
                    current = urljoin(current, location)
                    continue
                if status >= 400:
                    raise ScanError(
                        ErrorCategory.HTTP_ERROR,
                        f"HTTP {status} {response.reason or ''}".strip(),
                        http_status=status,
                        retry_after=parse_retry_after(response.headers.get("Retry-After")),
                        final_url=current,
                    )
                content_type = response.headers.get("Content-Type", "")
                media_type = content_type.split(";", 1)[0].strip().lower()
                ambiguous = media_type in ("", "text/plain", "application/octet-stream")
                body = b""
                if media_type in _HTML_TYPES or ambiguous:
                    body = self._read_body(response, self.max_bytes)
                if not (media_type in _HTML_TYPES or (ambiguous and _looks_like_html(body))):
                    raise ScanError(
                        ErrorCategory.UNSUPPORTED_CONTENT,
                        f"content type {media_type or 'unknown'} is not HTML",
                        http_status=status,
                        final_url=current,
                    )
                return RawPage(
                    requested_url=url,
                    final_url=current,
                    status_code=status,
                    html=decode_html(body, content_type),
                    content_type=content_type,
                    headers=dict(response.headers),
                    redirects=redirects,
                )
            finally:
                response.close()
        raise ScanError(
            ErrorCategory.HTTP_ERROR,
            f"more than {self.max_redirects} redirects",
            final_url=current,
        )

    def get_text(
        self,
        url: str,
        limit: int,
        before_request: Optional[Callable[[str], None]] = None,
        max_redirects: int = 5,
    ) -> Tuple[int, str]:
        """GET a text resource such as robots.txt; return (status, text)."""
        current = url
        for _ in range(max_redirects + 1):
            if before_request is not None:
                before_request(current)
            response = self._get(current)
            try:
                location = response.headers.get("Location")
                if response.status_code in _REDIRECT_CODES and location:
                    current = urljoin(current, location)
                    continue
                if response.status_code >= 400:
                    return response.status_code, ""
                body = self._read_body(response, limit)
                return response.status_code, body.decode("utf-8", errors="replace")
            finally:
                response.close()
        # Too many redirects: RFC 9309 treats this like an unavailable file.
        return 404, ""
