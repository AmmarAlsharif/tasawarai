"""Database functions, run for real on a temporary Postgres in Docker.

Applies every migration to an empty database. Never touches a Supabase project.
"""

import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.core import supabase as supabase_module
from app.services.kits import update_kit
from app.services.presets import PLATFORM_PRESETS
from tests.rest_on_postgres import rest_client

MIGRATIONS = Path(__file__).parents[2] / "supabase" / "migrations"

# What Supabase provides, as far as the migrations need it.
SUPABASE_STUBS = """
CREATE ROLE anon;
CREATE ROLE authenticated;
CREATE ROLE service_role BYPASSRLS;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id UUID PRIMARY KEY, email TEXT, raw_user_meta_data JSONB);
CREATE FUNCTION auth.uid() RETURNS UUID LANGUAGE sql AS 'SELECT NULL::UUID';
CREATE SCHEMA storage;
CREATE TABLE storage.buckets (
  id TEXT PRIMARY KEY, name TEXT, public BOOL,
  file_size_limit BIGINT, allowed_mime_types TEXT[]
);
CREATE TABLE storage.objects (bucket_id TEXT, name TEXT);
CREATE FUNCTION storage.foldername(TEXT) RETURNS TEXT[]
  LANGUAGE sql AS $$ SELECT string_to_array($1, '/') $$;
CREATE SCHEMA vault;
CREATE TABLE vault.secrets (id UUID, secret TEXT, name TEXT);
CREATE VIEW vault.decrypted_secrets AS
  SELECT id, secret AS decrypted_secret FROM vault.secrets;
CREATE FUNCTION vault.create_secret(TEXT, TEXT) RETURNS UUID
  LANGUAGE sql AS 'SELECT gen_random_uuid()';
"""

ALICE = "00000000-0000-0000-0000-00000000000a"
BOB = "00000000-0000-0000-0000-00000000000b"


class Postgres:
    def __init__(self, container: str):
        self._container = container

    def run(self, sql: str) -> list[list[str]]:
        """Run the SQL in its own session and return the rows it printed, as text."""
        result = subprocess.run(
            [
                "docker", "exec", "-i", self._container,
                "psql", "-h", "127.0.0.1", "-U", "postgres",
                "-qAt", "-F", "\t", "-v", "ON_ERROR_STOP=1",
            ],
            input=sql, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        return [line.split("\t") for line in result.stdout.splitlines()]

    def is_ready(self) -> bool:
        # Over TCP, because the image's first-time setup listens on the socket only.
        return subprocess.run(
            [
                "docker", "exec", self._container,
                "pg_isready", "-h", "127.0.0.1", "-U", "postgres",
            ],
            capture_output=True,
        ).returncode == 0


def _docker_is_running() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


@pytest.fixture(scope="module")
def migrated_postgres():
    if not _docker_is_running():
        pytest.skip("Docker isn't running, so the database tests can't run")
    container = subprocess.run(
        [
            "docker", "run", "--rm", "-d", "--network", "none",
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "postgres:17-alpine",
        ],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    try:
        postgres = Postgres(container)
        deadline = time.monotonic() + 60
        while not postgres.is_ready():
            assert time.monotonic() < deadline, "Postgres didn't start"
            time.sleep(0.2)
        postgres.run(SUPABASE_STUBS)
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            postgres.run(migration.read_text())
        yield postgres
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)


@pytest.fixture
def postgres(migrated_postgres):
    """A migrated database holding only Alice and Bob, with a Brand each."""
    migrated_postgres.run(
        f"""
        TRUNCATE profiles CASCADE;
        INSERT INTO profiles (user_id, clerk_user_id)
          VALUES ('{ALICE}', 'user_alice'), ('{BOB}', 'user_bob');
        INSERT INTO brands (id, owner_user_id, name)
          VALUES ('{ALICE}', '{ALICE}', 'Acme'), ('{BOB}', '{BOB}', 'Bobs');
        """
    )
    return migrated_postgres


def _add_generation(postgres, prompt, status, age, brand_id=ALICE):
    postgres.run(
        f"""
        INSERT INTO generations
          (brand_id, prompt, provider, model, platform_preset, width, height,
           status, created_at)
        VALUES
          ('{brand_id}', '{prompt}', 'openai', 'gpt-image-2', 'instagram_post',
           1080, 1080, '{status}', now() - interval '{age}');
        """
    )


def test_only_the_users_lost_generations_are_marked_failed(postgres):
    _add_generation(postgres, "lost pending", "pending", "5 minutes")
    _add_generation(postgres, "lost processing", "processing", "3 days")
    _add_generation(postgres, "recent", "processing", "4 minutes 30 seconds")
    _add_generation(postgres, "of bob", "processing", "3 days", brand_id=BOB)

    postgres.run(f"SET ROLE service_role; SELECT fail_lost_generations('{ALICE}');")

    rows = postgres.run(
        "SELECT prompt, status, error_code, error_message, "
        "completed_at > now() - interval '1 minute' FROM generations ORDER BY prompt"
    )
    lost = [
        "failed",
        "LOST",
        "This generation was interrupted before it finished. "
        "You may have been charged by the provider.",
        "t",
    ]
    assert rows == [
        ["lost pending", *lost],
        ["lost processing", *lost],
        ["of bob", "processing", "", "", ""],
        ["recent", "processing", "", "", ""],
    ]


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize(
    "function",
    [
        "fail_lost_generations(uuid)",
        "start_agent_generation(jsonb)",
        "agent_limit_reached(text,timestamptz,timestamptz)",
    ],
)
def test_only_the_backend_may_run_the_generation_functions(postgres, role, function):
    [[allowed]] = postgres.run(
        f"SELECT has_function_privilege('{role}', '{function}', 'EXECUTE')"
    )
    assert allowed == "f"


def test_every_platform_preset_the_app_offers_can_be_stored(postgres):
    [[stored]] = postgres.run("SELECT enum_range(NULL::platform_preset_t)")

    assert set(PLATFORM_PRESETS) - set(stored.strip("{}").split(",")) == set()


# --- Updating a Brand Kit only if it is unchanged ---


@pytest.fixture
def before_kit_write(postgres, monkeypatch):
    """Runs the Brand Kit code on Postgres. Put a function in the list to run it once,
    just before the next write."""
    actions = []
    client = rest_client(postgres, lambda: actions.pop()() if actions else None)
    monkeypatch.setattr(supabase_module, "create_client", lambda *_a, **_kw: client)
    supabase_module.get_service_client.cache_clear()
    yield actions
    supabase_module.get_service_client.cache_clear()


def _update_kit(**changes):
    _before, after = update_kit(UUID(ALICE), ALICE, changes)
    return after.answers


def test_an_unchanged_kit_is_updated_whatever_its_time_looks_like(
    postgres, before_kit_write
):
    """The time is compared exactly, after a trip through JSON, Python and a URL."""
    for time_saved in ("00:00:00", "00:00:00.1", "00:00:00.123450", "00:00:00.000001"):
        postgres.run(
            f"""
            DELETE FROM brand_kits;
            INSERT INTO brand_kits (brand_id, avoid_words, updated_at)
              VALUES ('{ALICE}', 'cheap', '2026-01-01 {time_saved}+00');
            """
        )

        answers = _update_kit(tagline="Rise")

        assert (answers.avoid_words, answers.tagline) == ("cheap", "Rise")


@pytest.mark.parametrize("already_started", [True, False])
def test_a_kit_saved_since_it_was_read_is_not_overwritten(
    postgres, before_kit_write, already_started
):
    if already_started:
        _update_kit(avoid_words="cheap")
    before_kit_write.append(
        lambda: postgres.run(
            f"""
            INSERT INTO brand_kits (brand_id, tone) VALUES ('{ALICE}', 'formal')
              ON CONFLICT (brand_id) DO UPDATE SET tone = 'formal';
            """
        )
    )

    answers = _update_kit(tagline="Rise")

    assert (answers.tone, answers.tagline) == ("formal", "Rise")
    assert postgres.run("SELECT tone, tagline FROM brand_kits") == [["formal", "Rise"]]


def test_a_kit_being_saved_at_the_same_moment_is_not_overwritten(
    postgres, before_kit_write
):
    """The update arrives while the other one isn't committed yet, so it has to wait."""
    _update_kit(avoid_words="cheap")
    with ThreadPoolExecutor(1) as pool:

        def start_saving():
            pool.submit(
                postgres.run,
                "BEGIN; UPDATE brand_kits SET tone = 'formal'; "
                "SELECT pg_sleep(2); COMMIT;",
            )
            _wait_until_sleeping(postgres)

        before_kit_write.append(start_saving)
        answers = _update_kit(tagline="Rise")

    assert (answers.tone, answers.tagline) == ("formal", "Rise")


# --- Starting a Generation for an Agent ---


@pytest.fixture
def agents(postgres):
    """An Agent Connection with Spending Permission for each of Alice and Bob."""
    postgres.run(
        f"""
        INSERT INTO agent_connections (id, user_id, client_id, name, can_generate)
        VALUES ('{ALICE}', '{ALICE}', 'claude', 'Claude Code', true),
               ('{BOB}', '{BOB}', 'claude', 'Claude Code', true);
        """
    )


def _start_generation(postgres, user_id=ALICE, **overrides):
    """Call the function in its own session, as the backend's role."""
    request = {
        "id": str(uuid4()),
        "brand_id": user_id,
        "prompt": "A cup of coffee",
        "provider": "openai",
        "model": "gpt-image-2",
        "platform_preset": "instagram_reel_cover",
        "width": 1080,
        "height": 1920,
        "logo_mode": "none",
        "agent_user_id": user_id,
        "agent_connection_id": user_id,
        "agent_request_id": "coffee-1",
        "max_unfinished": 3,
        "max_daily": 50,
        **overrides,
    }
    return _run_start_function(postgres, request)


def _run_start_function(postgres, request):
    [[result]] = postgres.run(
        "SET ROLE service_role; "
        f"SELECT start_agent_generation($request${json.dumps(request)}$request$::jsonb);"
    )
    return json.loads(result)


def _count_generations(postgres):
    [[count]] = postgres.run("SELECT count(*) FROM generations")
    return int(count)


def test_a_started_generation_records_where_it_came_from(postgres, agents):
    _add_generation(postgres, "from the web app", "pending", "1 minute")

    started = _start_generation(postgres)

    assert started["outcome"] == "created"
    assert started["generation"]["status"] == "pending"
    assert postgres.run(
        "SELECT source, agent_user_id, agent_connection_id, agent_request_id "
        "FROM generations ORDER BY created_at"
    ) == [["web", "", "", ""], ["agent", ALICE, ALICE, "coffee-1"]]


def test_simultaneous_requests_with_one_identifier_create_one_generation(
    postgres, agents
):
    with ThreadPoolExecutor(20) as pool:
        results = list(pool.map(lambda _: _start_generation(postgres), range(20)))

    outcomes = [result["outcome"] for result in results]
    assert sorted(outcomes) == ["created"] + ["existing"] * 19
    assert len({result["generation"]["id"] for result in results}) == 1
    assert _count_generations(postgres) == 1


def test_different_identifiers_and_users_do_not_collide(postgres, agents):
    started = [
        _start_generation(postgres),
        _start_generation(postgres, agent_request_id="coffee-2"),
        _start_generation(postgres, user_id=BOB),
    ]

    assert [result["outcome"] for result in started] == ["created"] * 3


@pytest.mark.parametrize(
    ("change", "outcome"),
    [
        ("can_generate = false", "no_spending_permission"),
        ("can_generate = false, disconnected_at = now()", "disconnected"),
    ],
)
def test_a_change_being_saved_at_the_same_moment_is_respected(
    postgres, agents, change, outcome
):
    """The request arrives while the User's change isn't committed yet."""
    with ThreadPoolExecutor(1) as pool:
        saving = pool.submit(
            postgres.run,
            f"BEGIN; UPDATE agent_connections SET {change} WHERE id = '{ALICE}'; "
            "SELECT pg_sleep(2); COMMIT;",
        )
        _wait_until_sleeping(postgres)
        result = _start_generation(postgres)
        saving.result()

    assert result == {"outcome": outcome}
    assert _count_generations(postgres) == 0


def _wait_until_sleeping(postgres):
    deadline = time.monotonic() + 10
    while postgres.run(
        "SELECT count(*) FROM pg_stat_activity WHERE wait_event = 'PgSleep'"
    ) == [["0"]]:
        assert time.monotonic() < deadline


def test_a_repeat_is_found_even_without_spending_permission(postgres, agents):
    started = _start_generation(postgres)
    postgres.run("UPDATE agent_connections SET can_generate = false")

    repeated = _start_generation(postgres)

    assert repeated == {"outcome": "existing", "generation": started["generation"]}


@pytest.mark.parametrize(
    ("overrides", "outcome"),
    [
        ({"brand_id": BOB}, "brand_not_found"),
        ({"agent_connection_id": BOB}, "disconnected"),
    ],
    ids=["brand", "connection"],
)
def test_what_belongs_to_another_user_cannot_be_used(
    postgres, agents, overrides, outcome
):
    assert _start_generation(postgres, **overrides) == {"outcome": outcome}
    assert _count_generations(postgres) == 0


# --- Agent Limits ---

ALICES_OTHER = "00000000-0000-0000-0000-0000000000a2"


@pytest.fixture
def two_agents_and_brands(postgres, agents):
    """Alice also has a second Agent, with Spending Permission, and a second Brand."""
    postgres.run(
        f"""
        INSERT INTO agent_connections (id, user_id, client_id, name, can_generate)
          VALUES ('{ALICES_OTHER}', '{ALICE}', 'codex', 'Codex', true);
        INSERT INTO brands (id, owner_user_id, name)
          VALUES ('{ALICES_OTHER}', '{ALICE}', 'Other');
        """
    )


def _start_at_once(postgres, count):
    """Different requests at the same moment, from both of Alice's Agents and Brands."""
    mix = list(product([ALICE, ALICES_OTHER], repeat=2))

    def start(number):
        connection_id, brand_id = mix[number % len(mix)]
        return _start_generation(
            postgres,
            agent_connection_id=connection_id,
            brand_id=brand_id,
            agent_request_id=f"at-once-{number}",
        )

    with ThreadPoolExecutor(count) as pool:
        return [result["outcome"] for result in pool.map(start, range(count))]


def _add_agent_generations(postgres, count, status, age, user_id=ALICE):
    """Generations an Agent of the User started earlier, one second apart."""
    ended = {
        "failed": "'PROVIDER_SERVER_ERROR', now()",
        "processing": "NULL, NULL",
    }[status]
    postgres.run(
        f"""
        INSERT INTO generations
          (brand_id, prompt, provider, model, platform_preset, width, height, status,
           error_code, completed_at, created_at,
           source, agent_user_id, agent_connection_id, agent_request_id)
        SELECT '{user_id}', 'Earlier', 'openai', 'gpt-image-2', 'instagram_post',
          1080, 1080, '{status}', {ended},
          now() - interval '{age}' + n * interval '1 second',
          'agent', '{user_id}', '{user_id}', gen_random_uuid()
        FROM generate_series(0, {count} - 1) n;
        """
    )


def test_simultaneous_requests_cannot_pass_the_unfinished_limit(
    postgres, two_agents_and_brands
):
    outcomes = _start_at_once(postgres, 20)

    assert sorted(outcomes) == ["created"] * 3 + ["unfinished_limit"] * 17
    assert _count_generations(postgres) == 3


def test_simultaneous_requests_cannot_pass_the_daily_limit(
    postgres, two_agents_and_brands
):
    """Failed Generations fill all but two of the 50 places."""
    _add_agent_generations(postgres, 48, "failed", age="23 hours")

    outcomes = _start_at_once(postgres, 20)

    assert sorted(outcomes) == ["created"] * 2 + ["daily_limit"] * 18
    assert _count_generations(postgres) == 50


def test_a_daily_refusal_ends_when_the_oldest_is_a_day_old(postgres, agents):
    _add_agent_generations(postgres, 50, "failed", age="23 hours")

    refused = _start_generation(postgres)

    assert refused["outcome"] == "daily_limit"
    assert 3590 <= refused["retry_in_seconds"] <= 3600
    [[on_time]] = postgres.run(
        f"SELECT '{refused['retry_at']}'::timestamptz - min(created_at) "
        "BETWEEN '24 hours' AND '24 hours 1 second' FROM generations"
    )
    assert on_time == "t"


def test_generations_over_a_day_old_do_not_count(postgres, agents):
    _add_agent_generations(postgres, 50, "failed", age="24 hours 1 minute")

    assert _start_generation(postgres)["outcome"] == "created"


def test_an_unfinished_refusal_ends_when_the_oldest_would_be_lost(postgres, agents):
    _add_agent_generations(postgres, 3, "processing", age="4 minutes")

    refused = _start_generation(postgres)

    assert refused["outcome"] == "unfinished_limit"
    assert 50 <= refused["retry_in_seconds"] <= 60


def test_lost_generations_are_failed_before_the_limits_are_checked(postgres, agents):
    _add_agent_generations(postgres, 3, "processing", age="6 minutes")

    assert _start_generation(postgres)["outcome"] == "created"
    assert postgres.run(
        "SELECT error_code, count(*) FROM generations GROUP BY 1 ORDER BY 1"
    ) == [["LOST", "3"], ["", "1"]]


def test_a_repeat_is_found_even_when_the_limits_are_reached(postgres, agents):
    started = _start_generation(postgres)

    repeated = _start_generation(postgres, max_unfinished=1, max_daily=1)

    assert repeated == {"outcome": "existing", "generation": started["generation"]}


def test_web_generations_and_other_users_do_not_count(postgres, agents):
    _add_generation(postgres, "from the web app", "processing", "1 minute")
    _add_agent_generations(postgres, 1, "processing", age="1 minute", user_id=BOB)

    started = _start_generation(postgres, max_unfinished=1, max_daily=1)

    assert started["outcome"] == "created"


def test_a_request_without_limits_is_an_error(postgres, agents):
    with pytest.raises(AssertionError, match="max_daily are required"):
        _start_generation(postgres, max_daily=None)


def test_simultaneous_repeats_ask_the_provider_once(
    postgres, monkeypatch, supabase, providers, sign_in, connect_agent
):
    """The whole tool, with only its atomic step run on Postgres."""
    alice = sign_in("alice")
    brand = alice.post("/brands", json={"name": "Acme"}).json()
    supabase.secrets["secret-id"] = "openai-secret-key"
    supabase.insert_row(
        "provider_keys",
        {"brand_id": brand["id"], "provider": "openai", "vault_secret_id": "secret-id"},
    )
    agent = connect_agent("alice")
    agent.call("list_brands")
    [connection] = supabase.rows["agent_connections"]
    connection["can_generate"] = True
    user_id = connection["user_id"]
    postgres.run(
        f"""
        INSERT INTO profiles (user_id, clerk_user_id) VALUES ('{user_id}', 'user_1');
        INSERT INTO brands (id, owner_user_id, name)
          VALUES ('{brand["id"]}', '{user_id}', 'Acme');
        INSERT INTO agent_connections (id, user_id, client_id, name, can_generate)
          VALUES ('{connection["id"]}', '{user_id}', 'claude', 'Claude Code', true);
        """
    )

    requests = 8
    all_arrived = threading.Barrier(requests, timeout=30)
    run_on_fake = supabase.rpc

    def run_start_on_postgres(function, params):
        if function != "start_agent_generation":
            return run_on_fake(function, params)
        all_arrived.wait()
        result = _run_start_function(postgres, params["p_request"])
        if result["outcome"] == "created":
            supabase.rows["generations"].append(dict(result["generation"]))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=result))

    monkeypatch.setattr(supabase, "rpc", run_start_on_postgres)

    def generate(_):
        return agent.call(
            "generate_image",
            brand_id=brand["id"],
            prompt="A cup of coffee",
            provider="openai",
            platform_preset="instagram_post",
            request_id="coffee-1",
        )

    with ThreadPoolExecutor(requests) as pool:
        [generation_id] = {started["id"] for started in pool.map(generate, range(requests))}

    deadline = time.monotonic() + 10
    while (
        agent.call("get_generation", brand_id=brand["id"], generation_id=generation_id)[
            "status"
        ]
        != "succeeded"
    ):
        assert time.monotonic() < deadline, "The Generation never succeeded"
        time.sleep(0.01)
    assert _count_generations(postgres) == 1
    assert len(providers.requests) == 1
