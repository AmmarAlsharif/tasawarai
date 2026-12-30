"""Database functions, run for real on a temporary Postgres in Docker.

Applies every migration to an empty database. Never touches a Supabase project.
"""

import subprocess
import time
from pathlib import Path

import pytest

from app.services.presets import PLATFORM_PRESETS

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
def test_only_the_backend_may_mark_generations_failed(postgres, role):
    [[allowed]] = postgres.run(
        f"SELECT has_function_privilege('{role}', "
        "'fail_lost_generations(uuid)', 'EXECUTE')"
    )
    assert allowed == "f"


def test_every_platform_preset_the_app_offers_can_be_stored(postgres):
    [[stored]] = postgres.run("SELECT enum_range(NULL::platform_preset_t)")

    assert set(PLATFORM_PRESETS) - set(stored.strip("{}").split(",")) == set()
