"""The one HTTP client every collector and provider uses.

It enforces the rules in code rather than in comments:
- never sends a request to LinkedIn (checked before sending and on every redirect hop);
- one request per `seconds_per_request` per registrable domain (raised by robots.txt Crawl-delay);
- retries 429/5xx and network errors with exponential backoff and jitter;
- caps response size, caches responses in SQLite, and writes every real fetch to the audit log.
"""

from __future__ import annotations

import time
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import structlog
from aiolimiter import AsyncLimiter
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from deel_signal.core import db
from deel_signal.core.dedupe import canonical_domain
from deel_signal.core.models import HttpCacheRow

# LinkedIn data may only come from licensed providers; we never fetch it ourselves.
BLOCKED_DOMAINS = ("linkedin.com",)


class ForbiddenHostError(RuntimeError):
    """Raised instead of sending a request to a blocked host."""


class _RetryableStatus(Exception):
    def __init__(self, response: Response) -> None:
        super().__init__(f"HTTP {response.status}")
        self.response = response


@dataclass(frozen=True)
class Response:
    url: str  # final URL after redirects
    status: int
    text: str
    content_type: str = ""
    cached: bool = False

    @property
    def ok(self) -> bool:
        return self.status == 200

    @property
    def is_html(self) -> bool:
        return "html" in self.content_type


def is_blocked(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS)


def _rate_key(host: str) -> str:
    try:
        return canonical_domain(host)
    except ValueError:
        return host


async def _guard(request: httpx.Request) -> None:
    if is_blocked(request.url.host):
        raise ForbiddenHostError(f"Refused to fetch {request.url.host}: LinkedIn data comes only "
                                 "from licensed providers.")


class Http:
    def __init__(
        self,
        user_agent: str,
        seconds_per_request: float,
        *,
        timeout: float = 15.0,
        max_bytes: int = 2_000_000,
        attempts: int = 3,
        retry_wait: float = 1.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent, "Accept-Language": "en"},
            timeout=timeout,
            follow_redirects=True,
            max_redirects=5,
            event_hooks={"request": [_guard]},
            transport=transport,
        )
        self._interval = seconds_per_request
        self._limiters: dict[str, AsyncLimiter] = {}
        self._max_bytes = max_bytes
        self._attempts = attempts
        self._retry_wait = retry_wait

    async def aclose(self) -> None:
        await self._client.aclose()

    def slow_down(self, domain: str, seconds: float) -> None:
        """Honour a robots.txt Crawl-delay that is slower than our default rate."""
        if seconds > self._interval:
            self._limiters[_rate_key(domain)] = AsyncLimiter(1, seconds)

    def _limit(self, host: str) -> AbstractAsyncContextManager[Any]:
        if self._interval <= 0:
            return nullcontext()
        return self._limiters.setdefault(_rate_key(host), AsyncLimiter(1, self._interval))

    async def get(
        self,
        url: str,
        *,
        source: str,
        params: dict[str, str] | None = None,
        ttl: timedelta | None = None,
    ) -> Response:
        """GET with cache, rate limit and retries. Non-200 statuses are returned, not raised."""
        full = httpx.URL(url, params=params)
        if is_blocked(full.host):
            raise ForbiddenHostError(f"Refused to fetch {full.host}: LinkedIn is never fetched.")
        key = str(full)
        if ttl and (hit := _cache_get(key, ttl)):
            return hit

        try:
            async for attempt in AsyncRetrying(
                retry=retry_if_exception_type((_RetryableStatus, httpx.TransportError)),
                stop=stop_after_attempt(self._attempts),
                wait=wait_exponential_jitter(multiplier=self._retry_wait,
                                             max=10 * self._retry_wait, jitter=self._retry_wait),
                reraise=True,
            ):
                with attempt:
                    resp = await self._fetch(key)
        except _RetryableStatus as e:  # still 429/5xx after every retry
            resp = e.response

        request_id = structlog.contextvars.get_contextvars().get("request_id")
        db.audit("fetch", source, f"{resp.status} {key}", request_id=request_id)
        if ttl and resp.status < 500 and resp.status != 429:
            _cache_put(key, resp)
        return resp

    async def _fetch(self, url: str) -> Response:
        async with self._limit(httpx.URL(url).host), self._client.stream("GET", url) as r:
            body = bytearray()
            async for chunk in r.aiter_bytes():
                body.extend(chunk)
                if len(body) > self._max_bytes:
                    del body[self._max_bytes:]  # shortcut: parse the first max_bytes only
                    break
            resp = Response(
                url=str(r.url),
                status=r.status_code,
                text=body.decode(r.encoding or "utf-8", errors="replace"),
                content_type=r.headers.get("content-type", ""),
            )
        if resp.status == 429 or resp.status >= 500:
            raise _RetryableStatus(resp)
        return resp


def _cache_get(key: str, ttl: timedelta) -> Response | None:
    with db.session() as s:
        row = s.get(HttpCacheRow, key)
        if row is None or time.time() - row.fetched_ts > ttl.total_seconds():
            return None
        return Response(row.final_url or key, row.status, row.body, row.content_type, cached=True)


def _cache_put(key: str, resp: Response) -> None:
    with db.session() as s:
        s.merge(HttpCacheRow(url=key, fetched_ts=time.time(), status=resp.status,
                             content_type=resp.content_type, final_url=resp.url, body=resp.text))
