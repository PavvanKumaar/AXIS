"""HTTP with retry and exponential backoff for the external sources."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

import httpx

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
T = TypeVar("T")


class FetchError(RuntimeError):
    """A fetch that still failed after every retry."""


class RetryableStatus(Exception):
    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


def with_retry[T](
    action: Callable[[], T],
    *,
    what: str,
    attempts: int = 4,
    backoff: float = 2.0,
    sleep: Callable[[float], None] | None = None,
) -> T:
    """Run `action`, retrying transport errors and 429/5xx responses with exponential backoff."""
    last = "no attempt made"
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except (httpx.TransportError, RetryableStatus) as exc:
            last = str(exc) or type(exc).__name__
        if attempt < attempts:
            (time.sleep if sleep is None else sleep)(backoff * 2 ** (attempt - 1))
    raise FetchError(f"{what} failed after {attempts} attempts: {last}")


def check(response: httpx.Response) -> httpx.Response:
    """Raise RetryableStatus for 429/5xx, httpx.HTTPStatusError for other errors."""
    if response.status_code in RETRY_STATUS:
        raise RetryableStatus(response.status_code)
    response.raise_for_status()
    return response


def get_json(client: httpx.Client, url: str, *, what: str, sleep=None, **kwargs) -> bytes:
    """GET with retry; returns the raw body bytes so they can be landed unchanged."""
    return with_retry(lambda: check(client.get(url, **kwargs)).content, what=what, sleep=sleep)
