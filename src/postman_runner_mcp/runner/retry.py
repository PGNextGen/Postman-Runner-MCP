"""Retry mechanism with exponential backoff.

Provides configurable retry logic for transient HTTP failures
(timeouts, 5xx responses, connection errors).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from .models import RequestResult

logger = logging.getLogger(__name__)


@dataclass
class RetryConfig:
    """Configuration for retry behavior.

    Attributes:
        max_retries: Maximum number of retry attempts (0 = no retries).
        backoff_factor: Multiplier for exponential backoff (seconds).
                        Wait = backoff_factor * (2 ** attempt).
        retry_on_status: HTTP status codes that trigger a retry.
        retry_on_timeout: Whether to retry on connection timeouts.
        max_backoff: Maximum backoff time in seconds.
    """

    max_retries: int = 3
    backoff_factor: float = 1.0
    retry_on_status: tuple[int, ...] = (429, 500, 502, 503, 504)
    retry_on_timeout: bool = True
    max_backoff: float = 30.0


def execute_with_retry(
    execute_fn: Callable[[], RequestResult],
    config: RetryConfig,
) -> RequestResult:
    """Execute a request function with retry logic.

    Args:
        execute_fn: Callable that executes the request and returns a result.
        config: Retry configuration.

    Returns:
        The final RequestResult (either successful or after all retries exhausted).
    """
    last_result: RequestResult | None = None

    for attempt in range(config.max_retries + 1):
        result = execute_fn()
        last_result = result

        # Success — no retry needed
        if result.success:
            if attempt > 0:
                logger.info(
                    "Request '%s' succeeded on attempt %d", result.name, attempt + 1
                )
            return result

        # Check if we should retry
        should_retry = False

        if result.status_code in config.retry_on_status:
            should_retry = True
        elif result.status_code == 0 and config.retry_on_timeout:
            # Connection error / timeout
            should_retry = True

        if not should_retry or attempt >= config.max_retries:
            break

        # Calculate backoff
        wait_time = min(
            config.backoff_factor * (2 ** attempt),
            config.max_backoff,
        )

        logger.info(
            "Retrying '%s' (attempt %d/%d) after %.1fs — status: %d",
            result.name,
            attempt + 1,
            config.max_retries,
            wait_time,
            result.status_code,
        )
        time.sleep(wait_time)

    return last_result  # type: ignore[return-value]
