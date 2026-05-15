"""Retry helpers dùng tenacity — wrap API calls chống timeout/rate-limit."""
from __future__ import annotations

import logging
from typing import Callable, Tuple, Type

logger = logging.getLogger("VideoFactory")

try:
    from tenacity import (
        retry,
        retry_if_exception_type,
        stop_after_attempt,
        wait_exponential,
        before_sleep_log,
        RetryError,
    )
    _TENACITY_OK = True
except ImportError:
    _TENACITY_OK = False


def api_retry(
    max_attempts: int = 3,
    min_wait: float = 2.0,
    max_wait: float = 60.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
):
    """
    Decorator retry với exponential backoff.

    Tự động degrade thành no-op nếu tenacity chưa cài.

    Usage:
        @api_retry(max_attempts=3, min_wait=2)
        async def call_api(...): ...
    """
    def _noop(fn: Callable) -> Callable:
        return fn

    if not _TENACITY_OK:
        logger.debug("tenacity chưa cài — api_retry bị bỏ qua. pip install tenacity")
        return _noop

    def decorator(fn: Callable) -> Callable:
        return retry(
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=1, min=min_wait, max=max_wait),
            retry=retry_if_exception_type(exceptions),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )(fn)

    return decorator
