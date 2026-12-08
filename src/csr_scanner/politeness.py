"""Politeness: an honest user agent, robots.txt and per-host delays."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ._version import __version__

logger = logging.getLogger(__name__)

REPOSITORY_URL = "https://github.com/Primus-Izzy/CSR-Scanner"

#: Product token matched against ``User-agent`` lines in robots.txt.
ROBOTS_TOKEN = "CSR-Scanner"

#: robots.txt files are read up to this size (RFC 9309 asks for >= 500 KiB).
MAX_ROBOTS_BYTES = 512 * 1024


def user_agent_suffix() -> str:
    """The part of the user agent that names this tool."""
    return f"{ROBOTS_TOKEN}/{__version__} (+{REPOSITORY_URL})"


def build_user_agent(browser_user_agent: Optional[str] = None) -> str:
    """User agent sent with every request.

    The browser's own user agent (which says ``HeadlessChrome``) is kept and
    the tool name, version and repository URL are appended, so site owners
    can see exactly what visited them.
    """
    if browser_user_agent:
        return f"{browser_user_agent.strip()} {user_agent_suffix()}"
    return f"Mozilla/5.0 (compatible; {ROBOTS_TOKEN}/{__version__}; +{REPOSITORY_URL})"


def host_of(url: str) -> str:
    """Lower-case host name of a URL (the key for per-host delays)."""
    return (urlsplit(url).hostname or "").lower()


def origin_of(url: str) -> str:
    """``scheme://host:port`` of a URL; robots.txt applies per origin."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return f"{scheme}://{(parts.hostname or '').lower()}:{port}"


def robots_url_for(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/robots.txt"


class HostThrottle:
    """Keep a minimum interval between requests to the same host.

    ``wait(host)`` reserves the next free slot for that host and sleeps until
    it arrives. It is safe to call from many threads; requests to different
    hosts never wait for each other.
    """

    def __init__(
        self,
        delay: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.delay = max(0.0, float(delay))
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_slot: Dict[str, float] = {}
        self._host_delay: Dict[str, float] = {}

    def set_host_delay(self, host: str, delay: float) -> None:
        """Use a longer delay for one host (from a robots.txt Crawl-delay)."""
        with self._lock:
            self._host_delay[host] = max(self.delay, float(delay))

    def delay_for(self, host: str) -> float:
        return self._host_delay.get(host, self.delay)

    def wait(self, host: str) -> float:
        """Block until a request to ``host`` may be sent; return seconds waited."""
        with self._lock:
            now = self._clock()
            delay = self._host_delay.get(host, self.delay)
            slot = max(now, self._next_slot.get(host, 0.0))
            self._next_slot[host] = slot + delay
        waited = slot - now
        if waited > 0:
            self._sleep(waited)
        return max(0.0, waited)


@dataclass
class _Group:
    agents: List[str] = field(default_factory=list)
    rules: List[Tuple[bool, str]] = field(default_factory=list)
    crawl_delay: Optional[float] = None


def _compile_pattern(pattern: str) -> "re.Pattern[str]":
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(regex + ("$" if anchored else ""), re.DOTALL)


class RobotsRules:
    """Parsed robots.txt following RFC 9309.

    * groups are selected by case-insensitive product token, falling back to
      ``*``; several matching groups are merged
    * the longest matching rule wins and ``Allow`` wins a tie
    * ``*`` and ``$`` are supported in paths
    * ``Crawl-delay`` (not part of the RFC, but common) is read as well
    """

    def __init__(self, groups: List[_Group]) -> None:
        self._groups = groups

    @classmethod
    def parse(cls, text: str) -> "RobotsRules":
        groups: List[_Group] = []
        current: Optional[_Group] = None
        in_agent_lines = False
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if current is None or not in_agent_lines:
                    current = _Group()
                    groups.append(current)
                current.agents.append(value)
                in_agent_lines = True
                continue
            if current is None:
                continue  # rules before any user-agent line are ignored
            in_agent_lines = False
            if key in ("allow", "disallow"):
                if value:
                    current.rules.append((key == "allow", value))
            elif key == "crawl-delay":
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    pass
        return cls(groups)

    def _matching_groups(self, token: str) -> List[_Group]:
        token = token.lower()
        named = [
            group
            for group in self._groups
            if any(agent.split("/", 1)[0].strip().lower() == token for agent in group.agents)
        ]
        if named:
            return named
        return [group for group in self._groups if "*" in (a.strip() for a in group.agents)]

    def crawl_delay(self, token: str) -> Optional[float]:
        for group in self._matching_groups(token):
            if group.crawl_delay is not None:
                return group.crawl_delay
        return None

    def can_fetch(self, token: str, path: str) -> bool:
        if not path.startswith("/"):
            path = "/" + path
        if path == "/robots.txt":
            return True
        best: Optional[Tuple[int, bool]] = None
        for group in self._matching_groups(token):
            for allow, pattern in group.rules:
                if not _compile_pattern(pattern).match(path):
                    continue
                length = len(pattern)
                if best is None or length > best[0] or (length == best[0] and allow):
                    best = (length, allow)
        return True if best is None else best[1]


@dataclass
class RobotsDecision:
    allowed: bool
    detail: str
    crawl_delay: Optional[float] = None


#: ``fetch(url) -> (status_code, text)``; network errors are raised.
RobotsFetcher = Callable[[str], Tuple[int, str]]


class RobotsCache:
    """Fetch robots.txt once per origin and answer ``check(url)`` from it.

    Status handling follows RFC 9309: 2xx is parsed, 4xx means no
    restrictions, 5xx means the whole site is treated as disallowed. Network
    errors (DNS, refused connections, TLS, timeouts) are raised to the caller,
    because the page itself could not be fetched either.
    """

    def __init__(
        self,
        fetch: RobotsFetcher,
        token: str = ROBOTS_TOKEN,
        max_crawl_delay: float = 30.0,
    ) -> None:
        self._fetch = fetch
        self._token = token
        self._max_crawl_delay = max_crawl_delay
        self._entries: Dict[str, Tuple[str, Optional[RobotsRules], str]] = {}
        self._locks: Dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self.fetch_count = 0

    def _origin_lock(self, origin: str) -> threading.Lock:
        with self._lock:
            return self._locks.setdefault(origin, threading.Lock())

    def _load(self, url: str) -> Tuple[str, Optional[RobotsRules], str]:
        origin = origin_of(url)
        entry = self._entries.get(origin)
        if entry is not None:
            return entry
        with self._origin_lock(origin):
            entry = self._entries.get(origin)
            if entry is not None:
                return entry
            robots_url = robots_url_for(url)
            with self._lock:
                self.fetch_count += 1
            status, text = self._fetch(robots_url)
            if 200 <= status < 300:
                entry = ("rules", RobotsRules.parse(text[:MAX_ROBOTS_BYTES]), robots_url)
            elif 400 <= status < 500:
                entry = ("allow", None, f"{robots_url} returned HTTP {status} (no restrictions)")
            else:
                entry = (
                    "disallow",
                    None,
                    f"{robots_url} returned HTTP {status}; RFC 9309 says to treat "
                    "the whole site as disallowed",
                )
            logger.debug("robots.txt for %s: %s", origin, entry[0])
            self._entries[origin] = entry
            return entry

    def check(self, url: str) -> RobotsDecision:
        kind, rules, detail = self._load(url)
        if kind == "allow":
            return RobotsDecision(True, detail)
        if kind == "disallow":
            return RobotsDecision(False, detail)
        assert rules is not None
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        delay = rules.crawl_delay(self._token)
        if delay is not None:
            delay = min(max(delay, 0.0), self._max_crawl_delay)
        if rules.can_fetch(self._token, path):
            return RobotsDecision(True, f"allowed by {detail}", delay)
        return RobotsDecision(False, f"{detail} disallows {path} for {self._token}", delay)
