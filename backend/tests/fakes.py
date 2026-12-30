"""In-memory stand-ins for outside services, for tests that go through the HTTP API."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from postgrest.exceptions import APIError


class FakeSupabase:
    """Behaves like the Supabase client for the tables in ``_DEFAULTS``.

    Column defaults, updated_at triggers and the unique Brand name index mirror
    supabase/migrations. Query methods the API doesn't need yet are absent, so
    using one fails loudly instead of being silently ignored.
    """

    _DEFAULTS = {
        "profiles": lambda now: {"user_id": str(uuid4()), "created_at": now},
        "brands": lambda now: {
            "id": str(uuid4()),
            "logo_path": None,
            "created_at": now,
            "updated_at": now,
        },
        "brand_kits": lambda now: {"created_at": now, "updated_at": now},
    }

    def __init__(self):
        self.rows = {name: [] for name in self._DEFAULTS}
        self._now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def table(self, name):
        return _FakeQuery(self, name)

    def tick(self) -> str:
        """Advance the database clock, so rows never share a timestamp."""
        self._now += timedelta(seconds=1)
        return self._now.isoformat()

    def insert_row(self, table, values):
        row = {**self._DEFAULTS[table](self.tick()), **values}
        self._check_unique(table, row)
        self.rows[table].append(row)
        return row

    def update_row(self, table, row, values):
        self._check_unique(table, {**row, **values}, replacing=row)
        row.update(values)
        if "updated_at" in row:
            row["updated_at"] = self.tick()
        return row

    def _check_unique(self, table, candidate, replacing=None):
        if table != "brands":
            return
        for row in self.rows["brands"]:
            if (
                row is not replacing
                and row["owner_user_id"] == candidate["owner_user_id"]
                and row["name"].lower() == candidate["name"].lower()
            ):
                raise APIError(
                    {
                        "code": "23505",
                        "message": "duplicate key value violates unique constraint "
                        '"uq_brands_owner_name_ci"',
                        "details": None,
                        "hint": None,
                    }
                )


class _FakeQuery:
    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._run = None
        self._filters = []
        self._order = None
        self._single = False

    def select(self, columns):
        def run():
            rows = self._matching()
            if self._order:
                column, desc = self._order
                rows = sorted(rows, key=lambda r: r[column], reverse=desc)
            if columns == "*":
                return [dict(row) for row in rows]
            names = [c.strip() for c in columns.split(",")]
            return [{name: row[name] for name in names} for row in rows]

        self._run = run
        return self

    def insert(self, values):
        self._run = lambda: [dict(self._db.insert_row(self._table, values))]
        return self

    def update(self, values):
        self._run = lambda: [
            dict(self._db.update_row(self._table, row, values))
            for row in self._matching()
        ]
        return self

    def upsert(self, values, on_conflict, ignore_duplicates=False):
        def run():
            for row in self._db.rows[self._table]:
                if row[on_conflict] == values[on_conflict]:
                    if ignore_duplicates:
                        return []
                    return [dict(self._db.update_row(self._table, row, values))]
            return [dict(self._db.insert_row(self._table, values))]

        self._run = run
        return self

    def eq(self, column, value):
        self._filters.append(lambda row: row[column] == value)
        return self

    def in_(self, column, values):
        self._filters.append(lambda row: row[column] in values)
        return self

    def order(self, column, desc=False):
        self._order = (column, desc)
        return self

    def maybe_single(self):
        self._single = True
        return self

    def execute(self):
        rows = self._run()
        if self._single:
            # postgrest returns no response object at all when nothing matches.
            return SimpleNamespace(data=rows[0]) if rows else None
        return SimpleNamespace(data=rows)

    def _matching(self):
        return [
            row
            for row in self._db.rows[self._table]
            if all(matches(row) for matches in self._filters)
        ]
