import time
from types import SimpleNamespace

import jwt
import jwt.api_jwt as jwt_api
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jwt import PyJWKClientConnectionError, PyJWKClientError

import app.core.auth as auth_mod
from app.config import settings
from app.core.auth import get_current_user

ISSUER = settings.CLERK_ISSUER
AZP = settings.CLERK_AUTHORIZED_PARTIES.split(",")[0].strip()
CLERK_SUB = "user_2abcTEST"
PROFILE_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
INSERTED_ID = "22222222-2222-2222-2222-222222222222"
OTHER_SUB = "user_other"
OTHER_ID = "11111111-1111-1111-1111-111111111111"
# Frozen verifier clock so leeway checks cannot drift with wall time.
FROZEN_NOW = 1_700_000_000
_MISSING = object()
_EXPIRED = object()


@pytest.fixture
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def patch_jwks(monkeypatch, private_key):
    class FakeSigningKey:
        key = private_key.public_key()

    monkeypatch.setattr(
        auth_mod._jwks_client,
        "get_signing_key_from_jwt",
        lambda _token: FakeSigningKey(),
    )
    return private_key


def make_token(private_key, algorithm="RS256", **overrides):
    now = int(time.time())
    payload = {
        "sub": CLERK_SUB,
        "email": "user@example.com",
        "iss": ISSUER,
        "azp": AZP,
        "iat": now,
        "nbf": now - 1,
        "exp": now + 3600,
    }
    for key, value in overrides.items():
        if value is _MISSING:
            payload.pop(key, None)
        else:
            payload[key] = value
    return jwt.encode(payload, private_key, algorithm=algorithm)


def _credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _call(token: str):
    return get_current_user(credentials=_credentials(token))


def _other_profile():
    return {"clerk_user_id": OTHER_SUB, "user_id": OTHER_ID}


def _hit_client():
    return FakeClient([{"clerk_user_id": CLERK_SUB, "user_id": PROFILE_ID}])


def _freeze_jwt_now(monkeypatch, when: int) -> None:
    real_datetime = jwt_api.datetime

    class _FrozenClock:
        @staticmethod
        def now(tz=None):
            return real_datetime.fromtimestamp(when, tz=tz)

    monkeypatch.setattr(jwt_api, "datetime", _FrozenClock)


class FakeQuery:
    def __init__(self, client, table):
        self._client = client
        self._table = table
        self._filters = []
        self._columns = ()
        self._op = "select"
        self._payload = None
        self._upsert_kwargs = {}

    def select(self, *columns, **_kwargs):
        self._op = "select"
        self._columns = columns
        return self

    def eq(self, column, value):
        self._filters.append((column, value))
        return self

    def upsert(self, payload, **kwargs):
        self._op = "upsert"
        self._payload = payload
        self._upsert_kwargs = kwargs
        self._client.upsert_calls.append((payload, kwargs))
        return self

    def execute(self):
        if self._table != "profiles":
            return SimpleNamespace(data=[])
        if self._op == "upsert":
            self._client.apply_upsert(self._payload, self._upsert_kwargs)
            return SimpleNamespace(data=[])
        matched = [
            row
            for row in self._client.rows
            if all(row.get(column) == value for column, value in self._filters)
        ]
        return SimpleNamespace(data=[self._project(row) for row in matched])

    def _project(self, row):
        names = []
        for column in self._columns:
            names.extend(part.strip() for part in str(column).split(",") if part.strip())
        if not names or "*" in names:
            return dict(row)
        return {name: row.get(name) for name in names}


class FakeClient:
    def __init__(self, profiles, *, race_row=None, inserted_user_id=PROFILE_ID):
        # Other user stays first so a lookup with no filter returns the wrong id.
        self.rows = [_other_profile(), *(dict(row) for row in profiles)]
        self.race_row = dict(race_row) if race_row is not None else None
        self.inserted_user_id = inserted_user_id
        self.upsert_calls = []

    def table(self, name):
        return FakeQuery(self, name)

    def apply_upsert(self, payload, kwargs):
        # A concurrent insert lands before this write, then loses or sticks
        # according to on_conflict / ignore_duplicates.
        if self.race_row is not None:
            self.rows.append(self.race_row)
            self.race_row = None

        conflict = kwargs.get("on_conflict")
        columns = (
            [part.strip() for part in str(conflict).split(",") if part.strip()]
            if conflict
            else []
        )
        existing = next(
            (
                row
                for row in self.rows
                if columns
                and all(row.get(column) == payload.get(column) for column in columns)
            ),
            None,
        )
        if existing is not None:
            if not kwargs.get("ignore_duplicates"):
                existing.update(payload)
            return

        inserted = dict(payload)
        if not inserted.get("user_id"):
            inserted["user_id"] = self.inserted_user_id
        self.rows.append(inserted)


def _patch_profile(monkeypatch, client: FakeClient):
    monkeypatch.setattr(auth_mod, "get_service_client", lambda: client)


def _assert_profile_upsert(client: FakeClient):
    [(payload, kwargs)] = client.upsert_calls
    assert payload == {"clerk_user_id": CLERK_SUB}
    assert kwargs["on_conflict"] == "clerk_user_id"
    assert kwargs["ignore_duplicates"] is True


def test_valid_token_returns_internal_uuid(monkeypatch, patch_jwks, private_key):
    client = _hit_client()
    _patch_profile(monkeypatch, client)
    user = _call(make_token(private_key))
    assert user.id == PROFILE_ID
    assert user.email == "user@example.com"
    assert client.upsert_calls == []


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"email": _MISSING}, id="missing-email"),
        pytest.param({"iss": "https://other-issuer.example.com"}, id="wrong-issuer"),
        pytest.param(_EXPIRED, id="expired"),
        pytest.param({"azp": _MISSING}, id="azp-missing"),
        pytest.param({"azp": "https://evil.example"}, id="azp-not-allowed"),
        pytest.param({"exp": _MISSING}, id="missing-exp"),
        pytest.param({"nbf": _MISSING}, id="missing-nbf"),
        pytest.param({"iat": _MISSING}, id="missing-iat"),
        pytest.param({"iss": _MISSING}, id="missing-iss"),
        pytest.param({"sub": _MISSING}, id="missing-sub"),
        pytest.param({"sub": ""}, id="empty-sub"),
        pytest.param({"sub": "  "}, id="whitespace-sub"),
        pytest.param({"email": ""}, id="empty-email"),
        pytest.param({"email": "  "}, id="whitespace-email"),
    ],
)
def test_invalid_claim_returns_401(monkeypatch, patch_jwks, private_key, overrides):
    _patch_profile(monkeypatch, _hit_client())
    if overrides is _EXPIRED:
        overrides = {"exp": int(time.time()) - 60}
    with pytest.raises(HTTPException) as exc:
        _call(make_token(private_key, **overrides))
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_es256_token_returns_401(monkeypatch):
    es_key = ec.generate_private_key(ec.SECP256R1())

    class FakeSigningKey:
        key = es_key.public_key()

    monkeypatch.setattr(
        auth_mod._jwks_client,
        "get_signing_key_from_jwt",
        lambda _token: FakeSigningKey(),
    )
    _patch_profile(monkeypatch, _hit_client())
    with pytest.raises(HTTPException) as exc:
        _call(make_token(es_key, algorithm="ES256"))
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_jwks_unreachable_returns_5xx_not_401(monkeypatch, private_key):
    def boom(_token):
        raise PyJWKClientConnectionError("unable to fetch JWKS")

    monkeypatch.setattr(
        auth_mod._jwks_client,
        "get_signing_key_from_jwt",
        boom,
    )
    with pytest.raises(HTTPException) as exc:
        _call(make_token(private_key))
    assert exc.value.status_code >= 500
    assert exc.value.status_code != 401
    assert exc.value.detail["error"]["code"] != "INVALID_TOKEN"


def test_profile_miss_upserts_then_selects(monkeypatch, patch_jwks, private_key):
    client = FakeClient([])
    _patch_profile(monkeypatch, client)
    user = _call(make_token(private_key))
    assert user.id == PROFILE_ID
    _assert_profile_upsert(client)


def test_profile_duplicate_winner_reselects_existing_row(
    monkeypatch, patch_jwks, private_key
):
    client = FakeClient(
        [],
        race_row={"clerk_user_id": CLERK_SUB, "user_id": PROFILE_ID},
        inserted_user_id=INSERTED_ID,
    )
    _patch_profile(monkeypatch, client)
    user = _call(make_token(private_key))
    assert user.id == PROFILE_ID
    _assert_profile_upsert(client)


def test_malformed_token_returns_401_not_500():
    # No JWKS patch: a malformed bearer must fail before any network/JWKS work.
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="garbage")
    with pytest.raises(HTTPException) as exc:
        get_current_user(creds)
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_unknown_kid_returns_401_not_503(monkeypatch, private_key):
    def raise_lookup(_token):
        raise PyJWKClientError('Unable to find a signing key that matches: "kid"')

    monkeypatch.setattr(
        auth_mod._jwks_client, "get_signing_key_from_jwt", raise_lookup
    )
    with pytest.raises(HTTPException) as exc:
        _call(make_token(private_key))
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_token_signed_with_different_rsa_key_returns_401(
    monkeypatch, patch_jwks
):
    _patch_profile(monkeypatch, _hit_client())
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(HTTPException) as exc:
        _call(make_token(other_key))
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_missing_credentials_returns_401():
    with pytest.raises(HTTPException) as exc:
        get_current_user(credentials=None)
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "AUTHENTICATION_REQUIRED"


@pytest.mark.parametrize(
    ("offsets", "accepted"),
    [
        pytest.param({"exp": -4}, True, id="exp-inside-leeway"),
        pytest.param({"exp": -5}, False, id="exp-at-leeway-boundary"),
        pytest.param({"nbf": 5}, True, id="nbf-inside-leeway"),
        pytest.param({"nbf": 6}, False, id="nbf-outside-leeway"),
    ],
)
def test_five_second_leeway_bounds_exp_and_nbf(
    monkeypatch, patch_jwks, private_key, offsets, accepted
):
    # exp <= now - leeway is expired, so a token exactly 5 seconds old is rejected.
    # nbf > now + leeway is not yet valid, so 5 seconds early is still accepted.
    _freeze_jwt_now(monkeypatch, FROZEN_NOW)
    _patch_profile(monkeypatch, _hit_client())
    claims = {"iat": FROZEN_NOW, "nbf": FROZEN_NOW, "exp": FROZEN_NOW + 3600}
    for claim, offset in offsets.items():
        claims[claim] = FROZEN_NOW + offset
    token = make_token(private_key, **claims)
    if accepted:
        assert _call(token).id == PROFILE_ID
        return
    with pytest.raises(HTTPException) as exc:
        _call(token)
    assert exc.value.status_code == 401
    assert exc.value.detail["error"]["code"] == "INVALID_TOKEN"


def test_second_authorized_party_returns_user(monkeypatch, patch_jwks, private_key):
    monkeypatch.setattr(
        "app.core.auth.settings.CLERK_AUTHORIZED_PARTIES",
        "https://first.example, https://second.example",
    )
    _patch_profile(monkeypatch, _hit_client())
    user = _call(make_token(private_key, azp="https://second.example"))
    assert user.id == PROFILE_ID
    assert user.email == "user@example.com"
