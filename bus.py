"""The balancer's message bus (deploy's proxy): publishing from Django and authorizing browsers.

Publishing is the bus's HTTP endpoint: ``POST http://proxy:7070/publish`` — the host and port of
``BUS_URL`` (``ws://proxy:7070/bus``, set by deploy with deploy.json ``bus.enabled``), path
``/publish``, scheme http — with ``Authorization: Bearer <BUS_TOKEN>`` and the body
``{"channel": "<project>.…", "data": <JSON>}``; the balancer answers 204. A message reaches every
subscriber of the channel: services on the bus and browsers subscribed at ``/_bus``. Delivery is
at most once and nothing is stored: clients resync over HTTP after a reconnect.

``BUS_URL`` and ``BUS_TOKEN`` are read from the Django settings, else from the environment, at
the first publish.

Channels: at most 200 bytes, dot-separated segments of lowercase letters, digits, ``_`` and
``-`` (``CHANNEL_RE``), inside the project's namespace (``drawr.game.<key>``). Never put secrets
in a channel name.

A browser subscription to a channel the route does not list as public is checked by the
balancer with ``GET <auth path>?channel=<name>`` carrying the browser's cookies:
``bus_auth_view(allow)`` makes that view.
"""
import asyncio
import os
import re
import threading
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

import requests
from pydantic_core import to_json
from asgiref.sync import iscoroutinefunction
from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.http import require_GET

CHANNEL_RE = re.compile(r'^[a-z0-9_-]+(\.[a-z0-9_-]+)*$')
CHANNEL_MAX_BYTES = 200

# Seconds for the connection and for the answer of one publish.
TIMEOUT = 5.0


class BusError(Exception):
    """A publish the bus refused or that did not reach it."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def valid_channel(channel: str) -> bool:
    """Whether ``channel`` is a valid name for the bus."""
    return len(channel.encode()) <= CHANNEL_MAX_BYTES and CHANNEL_RE.fullmatch(channel) is not None


def _setting(name: str) -> str:
    value = getattr(settings, name, None) or os.environ.get(name, '')
    if not value:
        raise BusError(f'{name} is not set: enable "bus" in deploy.json')
    return str(value)


def publish_url(bus_url: str) -> str:
    """``ws://proxy:7070/bus`` → ``http://proxy:7070/publish`` (wss → https)."""
    parts = urlsplit(bus_url)
    scheme = 'https' if parts.scheme in ('wss', 'https') else 'http'
    return urlunsplit((scheme, parts.netloc, '/publish', '', ''))


_lock = threading.Lock()
_session: requests.Session | None = None


def _get_session() -> requests.Session:
    """One session per process: its connection pool keeps the connection to the balancer."""
    global _session
    with _lock:
        if _session is None:
            session = requests.Session()
            session.headers['Authorization'] = f'Bearer {_setting("BUS_TOKEN")}'
            session.headers['Content-Type'] = 'application/json'
            _session = session
        return _session


def publish(channel: str, data: Any) -> None:
    """Publishes ``data`` to ``channel``; raises ``BusError`` unless 204.

    ``data`` is serialized by pydantic: dataclasses (the response schemas), datetimes, enums,
    Decimal, UUID and sets are allowed besides plain JSON values.
    """
    if not valid_channel(channel):
        raise BusError(f'invalid channel name {channel!r}')
    url = publish_url(_setting('BUS_URL'))
    try:
        body = to_json({'channel': channel, 'data': data})
    except Exception as e:
        raise BusError(f'publish to {channel}: data is not serializable: {e}') from e
    try:
        response = _get_session().post(url, data=body, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise BusError(f'publish to {channel}: {e}') from e
    if response.status_code != 204:
        raise BusError(
            f'publish to {channel}: {response.status_code} {response.text.strip()[:200]}',
            status=response.status_code,
        )


async def apublish(channel: str, data: Any) -> None:
    """``publish`` from async code (the request runs in a thread)."""
    await asyncio.to_thread(publish, channel, data)


AllowFunc = Callable[[HttpRequest, str], bool] | Callable[[HttpRequest, str], Awaitable[bool]]


def bus_auth_view(allow: AllowFunc) -> Callable[[HttpRequest], Any]:
    """A view for deploy.json ``bus.browser.auth``: the balancer asks it, with the browser's
    cookies, whether the browser may subscribe to ``?channel=``.

    ``allow(request, channel)`` (sync or async; ``request.user`` is the browser's user) decides:
    204 when it returns True, 403 when False, 400 for a missing or invalid channel. GET only
    (405 otherwise). It must have no side effects: every subscribe is checked again.
    """
    if iscoroutinefunction(allow):
        async_allow: Callable[[HttpRequest, str], Awaitable[bool]] = allow  # type: ignore[assignment]

        @require_GET
        async def async_view(request: HttpRequest) -> HttpResponse:
            channel = request.GET.get('channel', '')
            if not valid_channel(channel):
                return HttpResponse('invalid channel', status=400, content_type='text/plain')
            if await async_allow(request, channel):
                return HttpResponse(status=204)
            return HttpResponse('forbidden', status=403, content_type='text/plain')

        return async_view

    sync_allow: Callable[[HttpRequest, str], bool] = allow  # type: ignore[assignment]

    @require_GET
    def view(request: HttpRequest) -> HttpResponse:
        channel = request.GET.get('channel', '')
        if not valid_channel(channel):
            return HttpResponse('invalid channel', status=400, content_type='text/plain')
        if sync_allow(request, channel):
            return HttpResponse(status=204)
        return HttpResponse('forbidden', status=403, content_type='text/plain')

    return view
