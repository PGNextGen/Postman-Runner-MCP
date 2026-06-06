"""Parallel execution engine for independent requests.

Executes requests concurrently using thread pools when requests
are marked as independent (no variable dependencies between them).
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from .models import ParsedRequest, RequestResult

logger = logging.getLogger(__name__)


class ParallelExecutor:
    """Executes a batch of requests concurrently.

    Uses a thread pool to run multiple HTTP requests in parallel.
    Useful when requests within a folder are independent of each other.

    Note: Variable chaining does NOT work in parallel mode since
    requests run simultaneously. Use only for independent requests.
    """

    def __init__(self, max_workers: int = 5) -> None:
        """Initialize the parallel executor.

        Args:
            max_workers: Maximum number of concurrent requests.
        """
        self._max_workers = max_workers

    def execute_batch(
        self,
        requests: list[ParsedRequest],
        execute_fn: Callable[[ParsedRequest], RequestResult],
    ) -> list[RequestResult]:
        """Execute a batch of requests in parallel.

        Args:
            requests: List of parsed requests to execute.
            execute_fn: Function that executes a single request.

        Returns:
            List of results in the same order as input requests.
        """
        if not requests:
            return []

        results: list[RequestResult | None] = [None] * len(requests)
        start_time = time.time()

        with ThreadPoolExecutor(max_workers=self._max_workers) as executor:
            future_to_index = {
                executor.submit(execute_fn, req): i
                for i, req in enumerate(requests)
            }

            for future in as_completed(future_to_index):
                index = future_to_index[future]
                try:
                    result = future.result()
                    results[index] = result
                except Exception as e:
                    results[index] = RequestResult(
                        name=requests[index].name,
                        method=requests[index].method,
                        url="(parallel execution failed)",
                        status_code=0,
                        response_body="",
                        success=False,
                        error=f"Parallel execution error: {e}",
                    )

        duration = (time.time() - start_time) * 1000
        passed = sum(1 for r in results if r and r.success)
        logger.info(
            "Parallel batch: %d requests in %.0fms (%d passed)",
            len(requests), duration, passed,
        )

        return [r for r in results if r is not None]
