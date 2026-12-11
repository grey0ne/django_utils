"""``manage.py load_fixtures [dir|file.json ...]``: dev data from backend-independent JSON files.

The same format and the same SQL as go_utils' ``fixtures`` package, run by the deploy module's
``pc load_fixtures`` (``fixtures/*.json`` at the top of the project, mounted at ``/fixtures``).
Enabled in a project by ``'django_utils'`` in ``INSTALLED_APPS``.

A file lists tables in the order their rows go in (referenced tables first)::

    {"tables": [
      {"table": "auth_user", "rows": [{"id": 1, "username": "dev", "password": "!"}]},
      {"table": "events_event", "rows": [{"id": 1, "owner_id": 1, "title": "Demo"}]}
    ]}

Every row is upserted by the table's primary key, which it must contain: loading again updates
the rows instead of adding them. Only the columns a row names are written; values are JSON as
Postgres reads it into the column's type (``json_populate_recordset``). Unknown tables and columns
are errors. All files load in one transaction, in name order; then the sequences of the tables'
serial/identity columns move past their largest value. Rows go straight into the tables: no
model ``save()``, signals or validation.
"""
import json
import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection, transaction

ENV_ALLOW = 'FIXTURES_DEV'
DEFAULT_DIR = '/fixtures'


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def upsert_sql(table: str, cols: list[str], key: list[str]) -> str:
    """The statement writing the rows of the JSON array parameter into ``table`` by its primary key
    (go_utils' ``fixtures.UpsertSQL`` builds the same, with ``$1`` for ``%s``)."""
    quoted = [quote(c) for c in cols]
    updates = [f'{q} = EXCLUDED.{q}' for c, q in zip(cols, quoted) if c not in key]
    names = ', '.join(quoted)
    conflict = 'DO UPDATE SET ' + ', '.join(updates) if updates else 'DO NOTHING'
    return (
        f'INSERT INTO {table} ({names}) SELECT {names} FROM json_populate_recordset(NULL::{table}, %s::json)'
        f' ON CONFLICT ({", ".join(quote(k) for k in key)}) {conflict}'
    )


def fixture_paths(args: list[str], default: str = DEFAULT_DIR) -> list[Path]:
    paths: list[Path] = []
    for arg in args or [default]:
        path = Path(arg)
        if path.is_dir():
            paths.extend(sorted(path.glob('*.json')))
        elif path.exists():
            paths.append(path)
        else:
            raise CommandError(f'{arg}: no such file or directory')
    if not paths:
        raise CommandError(f'no fixture files (*.json) in {", ".join(args or [default])}')
    return paths


def read_fixture(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as e:
        raise CommandError(f'{path}: {e}') from e
    if not isinstance(data, dict) or set(data) != {'tables'} or not isinstance(data['tables'], list):
        raise CommandError(f'{path}: expected {{"tables": [...]}}')
    for i, table in enumerate(data['tables']):
        if not isinstance(table, dict) or not table.get('table') or not isinstance(table.get('rows', []), list) \
                or set(table) - {'table', 'rows'}:
            raise CommandError(f'{path}: tables[{i}]: expected {{"table": "...", "rows": [...]}}')
    return data['tables']


def load_table(cursor: Any, table: dict[str, Any]) -> str:
    cursor.execute('SELECT to_regclass(%s)::text', [table['table']])
    name = cursor.fetchone()[0]
    if name is None:
        raise CommandError('no such table')
    cursor.execute(
        """SELECT ARRAY(SELECT attname::text FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum),
                  ARRAY(SELECT a.attname::text FROM pg_index i
                        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
                        WHERE i.indrelid = %s::regclass AND i.indisprimary
                        ORDER BY array_position(i.indkey::int2[], a.attnum))""",
        [name, name],
    )
    columns, key = cursor.fetchone()
    if not key:
        raise CommandError('the table has no primary key')
    rows: list[dict[str, Any]] = table.get('rows', [])
    start = 0
    while start < len(rows):
        cols = sorted(rows[start])
        end = start + 1
        while end < len(rows) and sorted(rows[end]) == cols:
            end += 1
        for col in cols:
            if col not in columns:
                raise CommandError(f'row {start + 1}: no column "{col}"')
        for col in key:
            if col not in cols:
                raise CommandError(f'row {start + 1}: the primary key column "{col}" is missing')
        cursor.execute(upsert_sql(name, cols, key), [json.dumps(rows[start:end])])
        start = end
    return name


def move_sequences(cursor: Any, table: str) -> None:
    """Each serial/identity sequence of the table to its column's largest value."""
    cursor.execute(
        """SELECT attname::text, pg_get_serial_sequence(%s, attname::text)
           FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped""",
        [table, table],
    )
    for col, seq in cursor.fetchall():
        if seq is not None:
            cursor.execute(
                f'SELECT setval(%s, m) FROM (SELECT max({quote(col)}) AS m FROM {table}) x WHERE m IS NOT NULL', [seq],
            )


def load(paths: list[Path]) -> dict[str, int]:
    """Upsert the files' rows in one transaction; rows written per table, in the order first met."""
    files = [(path, read_fixture(path)) for path in paths]
    counts: dict[str, int] = {}
    with transaction.atomic(), connection.cursor() as cursor:
        for path, tables in files:
            for table in tables:
                try:
                    name = load_table(cursor, table)
                except CommandError as e:
                    raise CommandError(f'{path}: {table["table"]}: {e}') from e
                except Exception as e:  # a database error names the file and the table too
                    raise CommandError(f'{path}: {table["table"]}: {e}') from e
                counts[name] = counts.get(name, 0) + len(table.get('rows', []))
        for name in counts:
            move_sequences(cursor, name)
    return counts


class Command(BaseCommand):
    help = 'Load dev fixtures (backend-independent JSON, see the module docstring); dev only.'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('paths', nargs='*', help=f'fixture files or directories (default {DEFAULT_DIR})')

    def handle(self, *args: Any, **options: Any) -> None:
        if os.environ.get(ENV_ALLOW) != '1':
            raise CommandError(f'load_fixtures writes into the database: dev only ({ENV_ALLOW}=1, set by `pc load_fixtures`)')
        counts = load(fixture_paths(options['paths']))
        for name, rows in counts.items():
            self.stdout.write(f'fixtures loaded: {name}: {rows} rows')
