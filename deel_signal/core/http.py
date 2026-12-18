"""The one HTTP client every collector and provider uses.

It enforces the rules in code rather than in comments:
- never sends a request to LinkedIn (checked before sending and on every redirect hop);
- one request per `seconds_per_request` per registrable domain (raised by robots.txt Crawl-delay);
- retries 429/5xx and network errors, waiting what Retry-After asks (up to 30 s), else
  exponential backoff with jitter;
- caps response size, caches responses in SQLite, and writes every real fetch to the audit log.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import structlog
from aiolimiter import AsyncLimiter
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from deel_signal.core import db
from deel_signal.core.dedupe import canonical_domain
from deel_signal.core.models import HttpCacheRow

# LinkedIn data may only come from licensed providers; we never fetch it ourselves.
BLOCKED_DOMAINS = ("linkedin.com", "linkedin.cn", "lnkd.in", "licdn.com")


class ForbiddenHostError(RuntimeError):
    """Raised instead of sending a request to a blocked host."""


class _RetryableStatus(Exception):
    def __init__(self, response: Response, retry_after: float | None = None) -> None:
        super().__init__(f"HTTP {response.status}")
        self.response = response
        self.retry_after = retry_after


MAX_RETRY_AFTER = 30.0  # seconds; a longer ask fails the call instead of hanging the page


def retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (delta-seconds form), capped. Dates aren't parsed."""
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER) if value else None
    except ValueError:
        return None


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

    def json(self) -> Any:
        return json.loads(self.text)


Params = Mapping[str, str] | Sequence[tuple[str, str]]  # a sequence allows repeated keys (a[]=1)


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
        self._backoff = wait_exponential_jitter(multiplier=retry_wait, max=10 * retry_wait,
                                                jitter=retry_wait)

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
        params: Params | None = None,
        headers: dict[str, str] | None = None,
        ttl: timedelta | None = None,
    ) -> Response:
        """GET with cache, rate limit and retries. Non-200 statuses are returned, not raised."""
        return await self.request("GET", url, source=source, params=params, headers=headers,
                                  ttl=ttl)

    async def post(self, url: str, *, source: str, params: Params | None = None,
                   headers: dict[str, str] | None = None,
                   body: dict[str, Any] | None = None) -> Response:
        return await self.request("POST", url, source=source, params=params, headers=headers,
                                  body=body)

    async def request(
        self,
        method: str,
        url: str,
        *,
        source: str,
        params: Params | None = None,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        ttl: timedelta | None = None,
    ) -> Response:
        """Credentials go in `headers`, never in the URL: the URL is written to the audit log."""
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
                wait=self._wait,
                reraise=True,
            ):
                with attempt:
                    resp = await self._fetch(method, key, headers, body)
        except _RetryableStatus as e:  # still 429/5xx after every retry
            resp = e.response

        request_id = structlog.contextvars.get_contextvars().get("request_id")
        # host and path only: provider queries carry names and emails, which stay out of the log
        where = str(full.copy_with(query=None, fragment=None))
        db.audit("fetch", source, f"{resp.status} {method + ' ' if method != 'GET' else ''}"
                 f"{where}", request_id=request_id)
        if ttl and method == "GET" and resp.status < 500 and resp.status != 429:
            _cache_put(key, resp)
        return resp

    def _wait(self, state: RetryCallState) -> float:
        """The server's Retry-After when it sent one, else exponential backoff with jitter."""
        err = state.outcome.exception() if state.outcome else None
        if isinstance(err, _RetryableStatus) and err.retry_after is not None:
            return err.retry_after * (self._retry_wait > 0)  # tests run with no wait
        return self._backoff(state)

    async def _fetch(self, method: str, url: str, headers: dict[str, str] | None,
                     payload: dict[str, Any] | None) -> Response:
        async with self._limit(httpx.URL(url).host), self._client.stream(
                method, url, headers=headers, json=payload) as r:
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
            raise _RetryableStatus(resp, retry_after(r.headers.get("retry-after")))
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
