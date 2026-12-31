"""In-memory stand-ins for outside services, for tests that go through the HTTP API."""

import math
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from postgrest.exceptions import APIError
from storage3.exceptions import StorageApiError

# What PostgREST returns at most, without saying so (max_rows in supabase/config.toml).
MAX_ROWS = 1000
UNFINISHED = ("pending", "processing")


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
        "provider_keys": lambda now: {
            "id": str(uuid4()),
            "label": None,
            "key_hint": None,
            "is_active": True,
            "is_valid": None,
            "last_validated_at": None,
            "last_validation_error": None,
            "last_used_at": None,
            "created_at": now,
            "updated_at": now,
        },
        "generations": lambda now: {
            "id": str(uuid4()),
            "logo_mode": "none",
            "status": "pending",
            "provider_request_id": None,
            "image_path": None,
            "error_code": None,
            "error_message": None,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "source": "web",
            "agent_connection_id": None,
            "agent_user_id": None,
            "agent_request_id": None,
        },
        "agent_connections": lambda now: {
            "id": str(uuid4()),
            "can_generate": False,
            "disconnected_at": None,
            "first_used_at": now,
            "last_used_at": now,
        },
    }

    def __init__(self):
        self.rows = {name: [] for name in self._DEFAULTS}
        self.secrets = {}
        self.storage = FakeStorage()
        self.before_delete = lambda: None
        self.before_kit_write = lambda: None
        self.before_agent_start = lambda: None
        self._now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def table(self, name):
        return _FakeQuery(self, name)

    def rpc(self, function, params):
        run = {
            "read_vault_secret": lambda: self.secrets.get(params["secret_id"]),
            "delete_vault_secret": lambda: self.secrets.pop(params["secret_id"], None),
            "fail_lost_generations": lambda: self._fail_lost(params["p_user_id"]),
            "start_agent_generation": lambda: self._start_agent_generation(
                params["p_request"]
            ),
        }.get(function)
        if run is None:
            raise NotImplementedError(function)
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=run()))

    def _start_agent_generation(self, request):
        """Mirrors migration 00020, which test_database.py runs for real."""
        self.before_agent_start()
        connection = next(
            (
                row
                for row in self.rows["agent_connections"]
                if row["id"] == request["agent_connection_id"]
                and row["user_id"] == request["agent_user_id"]
            ),
            None,
        )
        if connection is None or connection["disconnected_at"] is not None:
            return {"outcome": "disconnected"}
        if not any(
            brand["id"] == request["brand_id"]
            and brand["owner_user_id"] == request["agent_user_id"]
            for brand in self.rows["brands"]
        ):
            return {"outcome": "brand_not_found"}
        for row in self.rows["generations"]:
            if (row["agent_user_id"], row["agent_request_id"]) == (
                request["agent_user_id"],
                request["agent_request_id"],
            ):
                return {"outcome": "existing", "generation": dict(row)}
        if not connection["can_generate"]:
            return {"outcome": "no_spending_permission"}
        self._fail_lost(request["agent_user_id"])
        of_agents = [
            row
            for row in self.rows["generations"]
            if row["agent_user_id"] == request["agent_user_id"]
        ]
        today = [
            row
            for row in of_agents
            if datetime.fromisoformat(row["created_at"])
            > self._now - timedelta(hours=24)
        ]
        if len(today) >= request["max_daily"]:
            return self._limit_reached(
                "daily_limit", today[-request["max_daily"]], timedelta(hours=24)
            )
        unfinished = [r for r in of_agents if r["status"] in UNFINISHED]
        if len(unfinished) >= request["max_unfinished"]:
            return self._limit_reached(
                "unfinished_limit",
                unfinished[-request["max_unfinished"]],
                timedelta(minutes=5),
            )
        columns = {k: v for k, v in request.items() if not k.startswith("max_")}
        row = self.insert_row("generations", {**columns, "source": "agent"})
        return {"outcome": "created", "generation": dict(row)}

    def _limit_reached(self, outcome, blocking_row, counts_for):
        counts_until = datetime.fromisoformat(blocking_row["created_at"]) + counts_for
        retry_at = datetime.fromtimestamp(
            math.ceil(counts_until.timestamp()), timezone.utc
        )
        return {
            "outcome": outcome,
            "retry_at": retry_at.isoformat(),
            "retry_in_seconds": math.ceil((counts_until - self._now).total_seconds()),
        }

    def _fail_lost(self, user_id):
        """Mirrors migration 00018, which test_database.py runs for real."""
        brand_ids = {
            brand["id"]
            for brand in self.rows["brands"]
            if brand["owner_user_id"] == user_id
        }
        for row in self.rows["generations"]:
            if (
                row["brand_id"] in brand_ids
                and row["status"] in UNFINISHED
                and datetime.fromisoformat(row["created_at"])
                <= self._now - timedelta(minutes=5)
            ):
                self.update_row(
                    "generations",
                    row,
                    {
                        "status": "failed",
                        "error_code": "LOST",
                        "error_message": "This generation was interrupted before it "
                        "finished. You may have been charged by the provider.",
                        "completed_at": self._now.isoformat(),
                    },
                )

    def pass_time(self, **duration):
        """Move the database clock forward, e.g. ``pass_time(minutes=6)``."""
        self._now += timedelta(**duration)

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

    def delete_rows_of_brands(self, brand_ids):
        """The ON DELETE CASCADE from brands."""
        for table in ("brand_kits", "provider_keys", "generations"):
            self.rows[table] = [
                row for row in self.rows[table] if row["brand_id"] not in brand_ids
            ]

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


class FakeStorage:
    """Supabase Storage, with every bucket's files in ``files`` by path."""

    def __init__(self):
        self.files = {}
        self.remove_error = None
        self.after_upload = lambda: None

    def from_(self, _bucket):
        return self

    def upload(self, path, file, file_options):
        if path in self.files and file_options.get("upsert") != "true":
            raise StorageApiError("The resource already exists", "Duplicate", 409)
        self.files[path] = file
        self.after_upload()

    def download(self, path):
        if path not in self.files:
            raise StorageApiError("Object not found", "not_found", 404)
        return self.files[path]

    def remove(self, paths):
        if self.remove_error is not None:
            raise self.remove_error
        for path in paths:
            self.files.pop(path, None)


class _FakeQuery:
    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._run = None
        self._filters = []
        self._orders = []
        self._limit = None
        self._single = False

    def select(self, columns):
        def run():
            rows = self._matching()
            for column, desc in reversed(self._orders):
                rows = sorted(rows, key=lambda r: r[column], reverse=desc)
            rows = rows[: self._limit][:MAX_ROWS]
            if columns == "*":
                return [dict(row) for row in rows]
            if columns == "*, agent_connections(name)":
                return [
                    {**row, "agent_connections": self._agent_name_of(row)}
                    for row in rows
                ]
            names = [c.strip() for c in columns.split(",")]
            return [{name: row[name] for name in names} for row in rows]

        self._run = run
        return self

    def _agent_name_of(self, generation):
        """What PostgREST embeds through generations.agent_connection_id."""
        for row in self._db.rows["agent_connections"]:
            if row["id"] == generation["agent_connection_id"]:
                return {"name": row["name"]}
        return None

    def insert(self, values):
        self._run = lambda: [dict(self._db.insert_row(self._table, values))]
        return self

    def update(self, values):
        def run():
            self._about_to_write()
            return [
                dict(self._db.update_row(self._table, row, values))
                for row in self._matching()
            ]

        self._run = run
        return self

    def delete(self):
        def run():
            self._db.before_delete()
            deleted = self._matching()
            kept = [r for r in self._db.rows[self._table] if r not in deleted]
            self._db.rows[self._table] = kept
            if self._table == "brands":
                self._db.delete_rows_of_brands({brand["id"] for brand in deleted})
            return deleted

        self._run = run
        return self

    def upsert(self, values, on_conflict, ignore_duplicates=False):
        keys = on_conflict.split(",")

        def run():
            self._about_to_write()
            for row in self._db.rows[self._table]:
                if all(row[key] == values[key] for key in keys):
                    if ignore_duplicates:
                        return []
                    return [dict(self._db.update_row(self._table, row, values))]
            return [dict(self._db.insert_row(self._table, values))]

        self._run = run
        return self

    def eq(self, column, value):
        self._filters.append(lambda row: row[column] == value)
        return self

    def gt(self, column, value):
        self._filters.append(lambda row: row[column] > value)
        return self

    def is_(self, column, value):
        if value != "null":
            raise NotImplementedError(value)
        self._filters.append(lambda row: row[column] is None)
        return self

    def in_(self, column, values):
        self._filters.append(lambda row: row[column] in values)
        return self

    def or_(self, filters):
        """Supports only "comes after this row" in newest-first order."""
        match = re.fullmatch(
            r"created_at\.lt\.(.+),and\(created_at\.eq\.\1,id\.lt\.(.+)\)", filters
        )
        if match is None:
            raise NotImplementedError(filters)
        self._filters.append(lambda row: (row["created_at"], row["id"]) < match.groups())
        return self

    def order(self, column, desc=False):
        self._orders.append((column, desc))
        return self

    def limit(self, size):
        self._limit = size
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

    def _about_to_write(self):
        if self._table == "brand_kits":
            self._db.before_kit_write()

    def _matching(self):
        return [
            row
            for row in self._db.rows[self._table]
            if all(matches(row) for matches in self._filters)
        ]
