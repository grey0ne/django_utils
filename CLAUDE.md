# django_utils

Shared Django helpers for personal projects (django-ninja + dataclass-based ORM querying). Used as a git submodule at `<project>/backend/django_utils` in several projects — keep it project-agnostic.

Host projects import it as a top-level package (`from django_utils.api import ...`) and their settings do `from django_utils.base_settings import *`.

## Modules

- `errors.py` — `ApiError(status, code, message, **params)`: an error shown to the user, answered as `{"code", "detail", "params"}` (the frontend translates `code`, see next_utils `useFormatApiError`). Register `add_api_error_handler(api)` on the project's `NinjaAPI`.
- `api.py` — endpoint decorators wrapping a ninja `Router`: `single_item`, `id_paginated`, `unpaginated_list`, `action` (POST), plus `get_single_item_or_404`. Default auth is `django_auth` from `auth.py`; pass `auth=None` for public endpoints.
- `queries.py` — the "dataorm" core: builds `.values()` queries from dataclass field definitions and returns typed dataclasses (`typed_data_list`, `typed_data_dict`, `dict_from_dataclass`, nested/related field handling, file/base64 fields).
- `queries_helpers.py` — type introspection helpers used by `queries.py`.
- `schema.py` — shared types (`DataclassProtocol`, `Error`, `EmptyResponse`, `Locale`, `LOCALES`, login/translation payloads).
- `pagination.py` — `IDPagination`, `DateIDPagination` (cursor-style).
- `auth.py`, `jwt.py`, `middleware.py` — JWT-cookie session engine (`SESSION_ENGINE = "django_utils.jwt"`), async auth classes, domain routing middleware.
- `api_enpoints.py` — shared auth/translation endpoints.
- `base_settings.py` — base Django settings driven by env vars (`settings_helpers.config_get_str`): S3 storage, static/media domains, Sentry, JWT, cookies, the database pool (per process: no idle connections, at most `DATABASE_POOL_MAX_SIZE`, default 3 — the production database is shared and its connection limit is small).
- `models.py` — `BaseUser` (AbstractUser).
- `chatgpt.py` — OpenAI async client helpers (text + image generation).
- `auth_backends.py` — `AsyncModelBackend`, social-auth backends: `GreyIDOpenIdConnect` (Grey ID, `name = "greyid"`, drops unverified emails), `YandexOAuth2Backend`.
- `i18n.py`, `fields.py`, `helpers.py`, `constants.py` — misc helpers.
- `metrics.py` — Prometheus metrics for the metrics project, the names and labels of go_utils metricsx: `MetricsMiddleware` (first in base_settings' `MIDDLEWARE`; sync and async) records `http_requests_total{route, method, status}` and `http_request_duration_seconds{route, method}` (`le` buckets) — route = the resolved URL pattern (`request.resolver_match.route`), never the raw path, "unmatched" without one — and `app_version_info{version}`. Needs `prometheus-client` in the host project (without it the middleware is left out). Label values only from fixed sets.
- `gunicorn_metrics.py` — the gunicorn hooks (`on_starting`, `when_ready`, `child_exit`) imported by the host project's `gunicorn.conf.py` (gunicorn reads it from `/app/src`): prometheus_client's multiprocess mode (`PROMETHEUS_MULTIPROC_DIR`, default `/tmp/prometheus-multiproc`, set before prometheus_client is imported) and the sum of the workers served from the master on `METRICS_ADDR` (default `:9090`, `off` disables; never routed by the balancer). The metrics project scrapes `<project>-django:9090`.
- `bus.py` — the balancer's message bus (deploy.json `bus.enabled`; deploy's `proxy/README.md`): `publish(channel, data)` / `await apublish(channel, data)` POST `{"channel", "data"}` (serialized by pydantic: dataclasses, datetimes, enums allowed) to `http://<host:port of BUS_URL>/publish` with `Authorization: Bearer BUS_TOKEN` (both from settings, else env; one `requests.Session` per process, 5 s timeout; `BusError` with `status` unless 204; `apublish` runs it in a thread). Channels (`valid_channel`): ≤ 200 bytes, `^[a-z0-9_-]+(\.[a-z0-9_-]+)*$`, inside the project's namespace (`<project>.…`), never secrets. Delivery is at most once, nothing stored: subscribers resync over HTTP after reconnecting. `bus_auth_view(allow)` — the view of deploy.json `bus.browser.auth`: the balancer calls `GET <path>?channel=` with the browser's cookies; `allow(request, channel)` (sync or async — in async use `await request.auser()`) → 204 / 403, 400 for an invalid channel, GET only; no side effects (every subscribe is checked again). Needs `requests` in the host project.
- `management/commands/load_fixtures.py` — `manage.py load_fixtures [dir|file ...]`: dev data from the project's backend-independent `fixtures/*.json` (`{"tables": [{"table", "rows"}]}`), upserted by primary key straight into the tables in one transaction, sequences moved past explicit ids; the same format and SQL as go_utils' `fixtures` package. Run by the deploy module's `pc load_fixtures` (mounts `fixtures/` at `/fixtures`, sets `FIXTURES_DEV=1`; refused without it). A project enables it with `'django_utils'` in `INSTALLED_APPS`.

## Conventions

- Response/request schemas are frozen `@dataclass`es (`slots=True, kw_only=True`), not ninja `Schema` classes.
- Code is async-first (async views and ORM calls).
- Strictly typed for mypy with `django-stubs`: the package must pass mypy cleanly in host projects (`--explicit-package-bases`). `# type: ignore` only where ninja/stubs lack typing or for the optional `openai` dependency.
- `ResultType` is defined once, in `schema.py` (bound to `DataclassProtocol`); redefining a TypeVar breaks every generic function using it.
- `openai` is optional: only `chatgpt.py` imports it, endpoints import it lazily.
- No tests live here; verify changes against a host project (`./deploy/dc django check`, mypy).
