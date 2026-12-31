"""The real postgrest client on the temporary Postgres, for a table's own conditions.

Stands in for PostgREST: turns the few kinds of request the Brand Kit code sends into SQL.
Unlike FakeSupabase, it shows what the client puts in the address and how Postgres
compares it.
"""

import json

import httpx
from postgrest import SyncPostgrestClient


def rest_client(postgres, before_write) -> SyncPostgrestClient:
    """``before_write`` is called before each write reaches the database."""

    def answer(request: httpx.Request) -> httpx.Response:
        table = request.url.path.rsplit("/", 1)[-1]
        prefer = request.headers.get("prefer", "")
        filters = [
            f"{table}.{column} = {_quoted(value.removeprefix('eq.'))}"
            for column, value in request.url.params.items()
            if value.startswith("eq.")
        ]
        where = " AND ".join(filters) or "true"
        if request.method == "GET":
            sql = f"SELECT * FROM {table} WHERE {where}"
        else:
            before_write()
            row = json.loads(request.content)
            columns = ", ".join(row)
            # The values take the types of the table's columns, as in PostgREST.
            values = (
                f"SELECT {columns} FROM json_populate_record("
                f"NULL::{table}, {_quoted(json.dumps(row))})"
            )
            if request.method == "PATCH":
                sql = f"UPDATE {table} SET ({columns}) = ({values}) WHERE {where}"
            else:
                assert "resolution=ignore-duplicates" in prefer, prefer
                sql = (
                    f"INSERT INTO {table} ({columns}) {values} "
                    f"ON CONFLICT ({request.url.params['on_conflict']}) DO NOTHING"
                )
            sql += " RETURNING *"
        [[rows]] = postgres.run(
            f"SET ROLE service_role; WITH result AS ({sql}) "
            "SELECT coalesce(json_agg(result)::jsonb, '[]') FROM result;"
        )
        rows = json.loads(rows)
        if "vnd.pgrst.object" not in request.headers.get("accept", ""):
            return httpx.Response(200, json=rows)
        if rows:
            return httpx.Response(200, json=rows[0])
        error = {
            "code": "PGRST116",
            "message": "Cannot coerce the result to a single JSON object",
            "details": "The result contains 0 rows",
            "hint": None,
        }
        return httpx.Response(406, json=error)

    address = "http://postgrest.test"
    http = httpx.Client(base_url=address, transport=httpx.MockTransport(answer))
    return SyncPostgrestClient(address, http_client=http)


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
