"""The gunicorn side of the metrics (django_utils.metrics): import it from the project's
``gunicorn.conf.py``, which gunicorn reads from its working directory by itself::

    from django_utils.gunicorn_metrics import child_exit, on_starting, when_ready  # noqa: F401

The workers write their values into files of ``PROMETHEUS_MULTIPROC_DIR`` (prometheus_client's
multiprocess mode, set here before prometheus_client is imported anywhere: the workers are forked
from this master and inherit it); the master serves their sum at ``/metrics`` on ``METRICS_ADDR``
(default ``:9090``; ``off`` disables). A dead worker's files are marked so its gauges drop out.
"""
import logging
import os
import shutil
from typing import Any

MULTIPROC_DIR = os.environ.setdefault('PROMETHEUS_MULTIPROC_DIR', '/tmp/prometheus-multiproc')
METRICS_ADDR = os.environ.get('METRICS_ADDR', ':9090').strip()

log = logging.getLogger('gunicorn.error')


def on_starting(server: Any) -> None:
    """A clean directory: the files of an earlier master would add to the counters."""
    shutil.rmtree(MULTIPROC_DIR, ignore_errors=True)
    os.makedirs(MULTIPROC_DIR, exist_ok=True)


def when_ready(server: Any) -> None:
    if METRICS_ADDR == 'off':
        return
    try:
        from prometheus_client import CollectorRegistry, multiprocess, start_http_server
    except ImportError:
        log.warning('metrics: prometheus-client is not installed, /metrics is not served')
        return
    host, _, port = METRICS_ADDR.rpartition(':')
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    try:
        start_http_server(int(port), addr=host or '0.0.0.0', registry=registry)
    except OSError as e:  # the port taken: metrics are not worth an outage
        log.warning('metrics: not served on %s: %s', METRICS_ADDR, e)
        return
    log.info('metrics listening on %s', METRICS_ADDR)


def child_exit(server: Any, worker: Any) -> None:
    try:
        from prometheus_client import multiprocess
    except ImportError:
        return
    multiprocess.mark_process_dead(worker.pid)
