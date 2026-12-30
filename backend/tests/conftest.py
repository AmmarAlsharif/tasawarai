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
from app.services import agent_connections  # noqa: E402
from tests.agent_client import AGENT_NAMES, CLAUDE_CODE, AgentClient  # noqa: E402
from tests.fake_providers import FakeProviders  # noqa: E402
from tests.fakes import FakeSupabase  # noqa: E402

PUBLIC_MCP_URL = "https://app.example.com/mcp"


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
def clerk_token(monkeypatch, clerk_private_key):
    """Return a function signing a token as Clerk would, whose key the app then trusts."""
    monkeypatch.setattr(
        auth_module._jwks_client,
        "get_signing_key_from_jwt",
        lambda _token: SimpleNamespace(key=clerk_private_key.public_key()),
    )

    def _sign(claims: dict, typ: str) -> str:
        now = int(time.time())
        claims = {
            "iss": settings.CLERK_ISSUER,
            "iat": now,
            "nbf": now - 1,
            "exp": now + 3600,
            **claims,
        }
        return jwt.encode(
            {name: value for name, value in claims.items() if value is not None},
            clerk_private_key,
            algorithm="RS256",
            headers={"typ": typ},
        )

    return _sign


@pytest.fixture
def web_token(clerk_token):
    """Return a function giving the named User's web session token."""

    def _web_token(name: str) -> str:
        return clerk_token(
            {
                "sub": f"user_{name}",
                "email": f"{name}@example.com",
                "azp": settings.CLERK_AUTHORIZED_PARTIES.split(",")[0].strip(),
            },
            typ="JWT",
        )

    return _web_token


@pytest.fixture
def sign_in(supabase, web_token):
    """Return a function giving a test client signed in as the named User."""

    def _sign_in(name: str) -> TestClient:
        return TestClient(app, headers={"Authorization": f"Bearer {web_token(name)}"})

    return _sign_in


@pytest.fixture
def agent_token(clerk_token):
    """Return a function giving the named User's token for an Agent.

    Extra claims replace the usual ones, and None leaves a claim out.
    """

    def _agent_token(name: str, client_id=CLAUDE_CODE, typ="at+jwt", **claims) -> str:
        return clerk_token(
            {
                "sub": f"user_{name}",
                "client_id": client_id,
                "aud": PUBLIC_MCP_URL,
                "scope": "profile",
                **claims,
            },
            typ=typ,
        )

    return _agent_token


@pytest.fixture
def mcp_http(monkeypatch, supabase):
    """The running backend with Agent access turned on."""
    monkeypatch.setattr(settings, "MCP_ENABLED", True)
    monkeypatch.setattr(settings, "MCP_PUBLIC_URL", PUBLIC_MCP_URL)
    monkeypatch.setattr(
        agent_connections, "fetch_agent_name", lambda client_id: AGENT_NAMES[client_id]
    )
    with TestClient(app) as http:
        yield http


@pytest.fixture
def connect_agent(mcp_http, agent_token):
    """Return a function giving an Agent that the named User has signed in to."""

    def _connect_agent(name: str, client_id=CLAUDE_CODE) -> AgentClient:
        return AgentClient(mcp_http, agent_token(name, client_id))

    return _connect_agent


@pytest.fixture
def providers(monkeypatch):
    """OpenAI and Gemini, faked so that no test makes a paid call."""
    fake = FakeProviders()
    fake.install(monkeypatch)
    return fake
