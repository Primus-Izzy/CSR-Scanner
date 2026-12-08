"""Retry with exponential backoff for transient failures."""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional, Tuple, TypeVar

from .errors import categorize_error, is_retryable
from .models import RetryConfig

logger = logging.getLogger(__name__)

T = TypeVar("T")


class RetryManager:
    """Run a callable and retry it on retryable errors.

    The manager keeps no per-URL state, so one instance can be shared by any
    number of worker threads.
    """

    def __init__(
        self,
        config: Optional[RetryConfig] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or RetryConfig()
        self._sleep = sleep

    def delay_for(self, retry_number: int, exc: BaseException) -> float:
        """Seconds to wait before retry number ``retry_number`` (1-based)."""
        delay = self.config.get_backoff_delay(retry_number)
        retry_after = getattr(exc, "retry_after", None)
        if retry_after:
            delay = max(delay, min(float(retry_after), self.config.max_backoff))
        return delay

    def execute(self, func: Callable[[], T], label: str = "") -> Tuple[T, int]:
        """Call ``func`` until it succeeds or the error is not worth retrying.

        Returns ``(result, retries)``. When it gives up, the last exception is
        re-raised with a ``retry_count`` attribute holding the number of
        retries that were made.
        """
        retries = 0
        while True:
            try:
                return func(), retries
            except Exception as exc:
                category = categorize_error(exc)
                status = getattr(exc, "http_status", None)
                if retries >= self.config.max_retries or not is_retryable(category, status):
                    try:
                        exc.retry_count = retries  # type: ignore[attr-defined]
                    except AttributeError:  # pragma: no cover - exotic exception types
                        pass
                    raise
                retries += 1
                delay = self.delay_for(retries, exc)
                logger.info(
                    "Retry %d/%d for %s in %.1fs after %s",
                    retries,
                    self.config.max_retries,
                    label or "operation",
                    delay,
                    category.value,
                )
                if delay > 0:
                    self._sleep(delay)
