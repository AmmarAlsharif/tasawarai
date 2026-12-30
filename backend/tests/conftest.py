import os
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

# Set required env vars before importing the app
os.environ.setdefault("SUPABASE_URL", "http://127.0.0.1:54321")
os.environ.setdefault("SUPABASE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("CLERK_ISSUER", "https://clerk.example.com")
os.environ.setdefault(
    "CLERK_AUTHORIZED_PARTIES",
    "http://localhost:3000,http://localhost:3001",
)

from app.config import settings  # noqa: E402
from app.core import auth as auth_module  # noqa: E402
from app.core import supabase as supabase_module  # noqa: E402
from app.main import app  # noqa: E402
from tests.fake_providers import FakeProviders  # noqa: E402
from tests.fakes import FakeSupabase  # noqa: E402


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def supabase(monkeypatch):
    """An empty in-memory Supabase, used by the whole app for this test."""
    fake = FakeSupabase()
    monkeypatch.setattr(supabase_module, "create_client", lambda *_a, **_kw: fake)
    supabase_module.get_service_client.cache_clear()
    yield fake
    supabase_module.get_service_client.cache_clear()


@pytest.fixture(scope="session")
def clerk_private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def sign_in(monkeypatch, supabase, clerk_private_key):
    """Return a function giving a test client signed in as the named User."""
    monkeypatch.setattr(
        auth_module._jwks_client,
        "get_signing_key_from_jwt",
        lambda _token: SimpleNamespace(key=clerk_private_key.public_key()),
    )

    def _sign_in(name: str) -> TestClient:
        now = int(time.time())
        token = jwt.encode(
            {
                "sub": f"user_{name}",
                "email": f"{name}@example.com",
                "iss": settings.CLERK_ISSUER,
                "azp": settings.CLERK_AUTHORIZED_PARTIES.split(",")[0].strip(),
                "iat": now,
                "nbf": now - 1,
                "exp": now + 3600,
            },
            clerk_private_key,
            algorithm="RS256",
        )
        return TestClient(app, headers={"Authorization": f"Bearer {token}"})

    return _sign_in


@pytest.fixture
def providers(monkeypatch):
    """OpenAI and Gemini, faked so that no test makes a paid call."""
    fake = FakeProviders()
    fake.install(monkeypatch)
    return fake
