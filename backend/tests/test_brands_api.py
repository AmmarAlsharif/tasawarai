"""What the web API does with Brands, observed over HTTP."""

from uuid import UUID

import pytest

from app.config import settings

UNKNOWN_BRAND_ID = "99999999-9999-4999-8999-999999999999"
SOME_ID = "11111111-1111-4111-8111-111111111111"
NAME_LENGTH_MESSAGE = (
    "Value error, Brand name must be between 2 and 120 characters"
)


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def bob(sign_in):
    return sign_in("bob")


def _create(user, name):
    response = user.post("/brands", json={"name": name})
    assert response.status_code == 201
    return response.json()


def _assert_error(response, status, code, message):
    assert response.status_code == status
    body = response.json()
    UUID(body["error"].pop("request_id"))
    assert body == {"error": {"code": code, "message": message}}


def test_create_brand_returns_the_new_brand(alice):
    response = alice.post("/brands", json={"name": "  Acme Coffee  "})

    assert response.status_code == 201
    body = response.json()
    assert UUID(body.pop("id"))
    assert body.pop("created_at") == body.pop("updated_at")
    assert body == {
        "name": "Acme Coffee",
        "logo_url": None,
        "kit_status": "not_started",
    }


def test_create_brand_rejects_a_name_already_used_in_any_letter_case(alice):
    _create(alice, "Acme")

    response = alice.post("/brands", json={"name": "ACME"})

    _assert_error(
        response, 409, "DUPLICATE_BRAND_NAME", "A brand with this name already exists"
    )
    assert [b["name"] for b in alice.get("/brands").json()] == ["Acme"]


def test_two_users_can_use_the_same_brand_name(alice, bob):
    _create(alice, "Acme")
    _create(bob, "Acme")


@pytest.mark.parametrize("name", ["A", "x" * 121, "  A  ", ""])
def test_create_brand_rejects_a_name_of_invalid_length(alice, name):
    response = alice.post("/brands", json={"name": name})

    _assert_error(response, 400, "VALIDATION_ERROR", NAME_LENGTH_MESSAGE)


@pytest.mark.parametrize("name", ["Ab", "x" * 120])
def test_create_brand_accepts_the_shortest_and_longest_names(alice, name):
    assert _create(alice, name)["name"] == name


def test_create_brand_requires_a_name(alice):
    _assert_error(
        alice.post("/brands", json={}), 400, "VALIDATION_ERROR", "Field required"
    )


def test_list_brands_is_empty_for_a_new_user(alice):
    response = alice.get("/brands")

    assert response.status_code == 200
    assert response.json() == []


def test_list_brands_returns_only_own_brands_newest_first(alice, bob):
    first = _create(alice, "First")
    second = _create(alice, "Second")
    _create(bob, "Not Alice's")
    alice.put(f"/brands/{first['id']}/kit", json={"answers": {"tagline": "Hi"}})

    response = alice.get("/brands")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": second["id"],
            "name": "Second",
            "logo_url": None,
            "kit_status": "not_started",
            "created_at": second["created_at"],
        },
        {
            "id": first["id"],
            "name": "First",
            "logo_url": None,
            "kit_status": "in_progress",
            "created_at": first["created_at"],
        },
    ]


def test_get_brand_returns_the_brand_with_its_kit_status(alice):
    brand = _create(alice, "Acme")
    alice.put(f"/brands/{brand['id']}/kit", json={"answers": {"tagline": "Hi"}})

    response = alice.get(f"/brands/{brand['id']}")

    assert response.status_code == 200
    assert response.json() == {**brand, "kit_status": "in_progress"}


def test_brand_logo_url_changes_with_the_brand(alice, supabase, monkeypatch):
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://db.example.com")
    monkeypatch.setattr(settings, "STORAGE_BUCKET", "brand-assets")
    brand = _create(alice, "Acme")
    # Uploading a logo is outside these tests, so store its path directly.
    supabase.rows["brands"][0].update(
        logo_path=f"brands/{brand['id']}/logo.png",
        updated_at="2026-02-03T04:05:06+00:00",
    )

    expected = (
        "https://db.example.com/storage/v1/object/public/"
        f"brand-assets/brands/{brand['id']}/logo.png"
        "?v=2026-02-03T04%3A05%3A06%2B00%3A00"
    )
    assert alice.get(f"/brands/{brand['id']}").json()["logo_url"] == expected
    assert alice.get("/brands").json()[0]["logo_url"] == expected


def test_rename_brand_returns_and_saves_the_new_name(alice):
    brand = _create(alice, "Acme")
    alice.put(f"/brands/{brand['id']}/kit", json={"answers": {"tagline": "Hi"}})

    response = alice.patch(f"/brands/{brand['id']}", json={"name": "  Apex  "})

    assert response.status_code == 200
    renamed = response.json()
    assert renamed["updated_at"] > brand["updated_at"]
    assert renamed == {
        **brand,
        "name": "Apex",
        "kit_status": "in_progress",
        "updated_at": renamed["updated_at"],
    }
    assert alice.get(f"/brands/{brand['id']}").json() == renamed


def test_rename_brand_to_its_current_name_changes_nothing(alice):
    brand = _create(alice, "Acme")

    response = alice.patch(f"/brands/{brand['id']}", json={"name": " Acme "})

    assert response.status_code == 200
    assert response.json() == brand


def test_rename_brand_can_change_only_the_letter_case(alice):
    brand = _create(alice, "Acme")

    response = alice.patch(f"/brands/{brand['id']}", json={"name": "ACME"})

    assert response.status_code == 200
    assert response.json()["name"] == "ACME"


def test_rename_brand_rejects_a_name_used_by_another_own_brand(alice):
    _create(alice, "Acme")
    brand = _create(alice, "Apex")

    response = alice.patch(f"/brands/{brand['id']}", json={"name": "acme"})

    _assert_error(
        response, 409, "DUPLICATE_BRAND_NAME", "A brand with this name already exists"
    )
    assert alice.get(f"/brands/{brand['id']}").json() == brand


@pytest.mark.parametrize("name", ["A", "x" * 121])
def test_rename_brand_rejects_a_name_of_invalid_length(alice, name):
    brand = _create(alice, "Acme")

    response = alice.patch(f"/brands/{brand['id']}", json={"name": name})

    _assert_error(response, 400, "VALIDATION_ERROR", NAME_LENGTH_MESSAGE)
    assert alice.get(f"/brands/{brand['id']}").json() == brand


def test_malformed_brand_id_is_a_validation_error(alice):
    _assert_error(
        alice.get("/brands/not-a-uuid"),
        400,
        "VALIDATION_ERROR",
        "Invalid request payload",
    )


# Every web endpoint that acts on one Brand, with a request that is otherwise valid.
BRAND_ENDPOINTS = [
    ("GET", "", {}),
    ("PATCH", "", {"json": {"name": "Stolen"}}),
    ("DELETE", "", {"json": {"confirm_name": "Acme"}}),
    ("POST", "/logo", {"files": {"file": ("logo.png", b"png", "image/png")}}),
    ("DELETE", "/logo", {}),
    ("GET", "/kit", {}),
    ("PUT", "/kit", {"json": {"answers": {"tagline": "Stolen"}}}),
    ("GET", "/keys", {}),
    ("POST", "/keys", {"json": {"provider": "openai", "key": "sk-test-key-1234"}}),
    ("POST", f"/keys/{SOME_ID}/validate", {}),
    ("PATCH", f"/keys/{SOME_ID}/activate", {}),
    ("DELETE", f"/keys/{SOME_ID}", {}),
    (
        "POST",
        "/generate",
        {
            "json": {
                "prompt": "A cup of coffee",
                "provider": "openai",
                "platform_preset": "instagram_post",
                "logo_mode": "none",
            }
        },
    ),
    ("GET", "/generations", {}),
    ("GET", f"/generations/{SOME_ID}", {}),
    ("DELETE", f"/generations/{SOME_ID}", {}),
]


@pytest.mark.parametrize(
    ("method", "path", "request_body"),
    BRAND_ENDPOINTS,
    ids=[f"{method} {path or '/'}" for method, path, _ in BRAND_ENDPOINTS],
)
def test_someone_elses_brand_looks_nonexistent(alice, bob, method, path, request_body):
    brand = _create(alice, "Acme")

    for brand_id in (brand["id"], UNKNOWN_BRAND_ID):
        response = bob.request(method, f"/brands/{brand_id}{path}", **request_body)
        _assert_error(response, 404, "BRAND_NOT_FOUND", "Brand not found")

    assert alice.get(f"/brands/{brand['id']}").json() == brand
