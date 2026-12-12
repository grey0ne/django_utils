"""Prometheus metrics of a Django project, scraped by the metrics project (metrics.grey.one).

The same names and labels as the Go backends (go_utils metricsx), so dashboards and checks fit
both:

- ``http_requests_total{route, method, status}`` — the route is the URL pattern Django resolved
  ("/api/pictures/<int:picture_id>"), never the raw path: every distinct value is a series of
  its own; "unmatched" when no pattern matched; unusual methods are "other";
- ``http_request_duration_seconds{route, method}`` — a histogram with ``le`` buckets
  (``histogram_quantile(0.95, sum by (le, route) (rate(http_request_duration_seconds_bucket[5m])))``);
- ``app_version_info{version}`` — ``PROJECT_VERSION``.

``MetricsMiddleware`` (first in ``MIDDLEWARE``; base_settings has it) records the requests.
Production runs gunicorn with several worker processes: ``gunicorn_metrics`` (the project's
``gunicorn.conf.py``) keeps the values of every worker in files (prometheus_client's multiprocess
mode) and serves their sum on ``METRICS_ADDR`` (default ``:9090``, a port the balancer never
routes) from the gunicorn master. Without ``prometheus-client`` installed the middleware is left
out (``MiddlewareNotUsed``): add ``prometheus-client`` to the project's dependencies.
"""
import os
import time
from typing import Any, Awaitable, Callable

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.core.exceptions import MiddlewareNotUsed
from django.http import HttpRequest, HttpResponse

METHODS = frozenset({'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'})

# Seconds: from a cache hit to a slow upload.
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

_metrics: Any = None


def _load() -> Any:
    """The metrics, created once per process (None without prometheus_client)."""
    global _metrics
    if _metrics is not None:
        return _metrics or None
    try:
        from prometheus_client import Counter, Gauge, Histogram
    except ImportError:
        _metrics = False
        return None

    class Metrics:
        requests = Counter('http_requests_total', 'HTTP requests by route, method and status.',
                           ['route', 'method', 'status'])
        duration = Histogram('http_request_duration_seconds', 'Duration of the HTTP requests.',
                             ['route', 'method'], buckets=BUCKETS)
        # In the multiprocess mode the gauge of the live workers: any of them says the version.
        version = Gauge('app_version_info', 'The running version.', ['version'], multiprocess_mode='max')

    Metrics.version.labels(os.environ.get('PROJECT_VERSION') or 'unknown').set(1)
    _metrics = Metrics
    return Metrics


def route_of(request: HttpRequest) -> str:
    """The URL pattern of the request ("unmatched" when none was resolved)."""
    match = getattr(request, 'resolver_match', None)
    route = getattr(match, 'route', None)
    if not route:
        return 'unmatched'
    return '/' + route.lstrip('^').rstrip('$')


def observe(request: HttpRequest, status: int, started: float) -> None:
    metrics = _load()
    if metrics is None:
        return
    method = request.method if request.method in METHODS else 'other'
    route = route_of(request)
    metrics.requests.labels(route, method, str(status)).inc()
    metrics.duration.labels(route, method).observe(time.perf_counter() - started)


class MetricsMiddleware:
    """Counts the requests and their durations (sync and async: Django picks the right one)."""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Callable[[HttpRequest], Any]):
        if _load() is None:
            raise MiddlewareNotUsed('prometheus-client is not installed')
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if self.is_async:
            return self.__acall__(request)
        started = time.perf_counter()
        try:
            response: HttpResponse = self.get_response(request)
        except BaseException:
            observe(request, 500, started)
            raise
        observe(request, response.status_code, started)
        return response

    async def __acall__(self, request: HttpRequest) -> HttpResponse:
        started = time.perf_counter()
        get_response: Callable[[HttpRequest], Awaitable[HttpResponse]] = self.get_response
        try:
            response = await get_response(request)
        except BaseException:
            observe(request, 500, started)
            raise
        observe(request, response.status_code, started)
        return response
