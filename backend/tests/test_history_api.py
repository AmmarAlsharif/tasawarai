"""What the web API does with a Brand's past Generations, observed over HTTP."""

import base64
import json
from uuid import UUID

import pytest
from storage3.exceptions import StorageApiError

from app.config import settings

UNKNOWN_ID = "00000000-0000-0000-0000-000000000001"
PUBLIC_URL = f"{settings.SUPABASE_URL}/storage/v1/object/public/brand-assets/"
NOT_FOUND = (404, "GENERATION_NOT_FOUND", "Generation not found")


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def brand(alice):
    return alice.post("/brands", json={"name": "Acme"}).json()


@pytest.fixture
def history_url(brand):
    return f"/brands/{brand['id']}/generations"


@pytest.fixture
def add_generation(supabase, brand):
    """Store a Generation directly, to get states and amounts the API can't quickly make."""

    def _add(status="succeeded", **overrides):
        row = supabase.insert_row(
            "generations",
            {
                "brand_id": brand["id"],
                "prompt": "A cup of coffee",
                "provider": "openai",
                "model": "gpt-image-2",
                "platform_preset": "instagram_post",
                "width": 1080,
                "height": 1080,
                "status": status,
                **overrides,
            },
        )
        if status == "succeeded":
            row["image_path"] = f"brands/{brand['id']}/generations/{row['id']}.png"
            row["completed_at"] = "2026-06-07T12:30:15+00:00"
            supabase.storage.files[row["image_path"]] = b"png"
        if status == "failed":
            row["error_code"] = "NETWORK"
            row["error_message"] = "Could not reach the provider."
            row["completed_at"] = "2026-06-07T12:30:15+00:00"
        return row

    return _add


def _list(user, history_url, **params):
    response = user.get(history_url, params=params)
    assert response.status_code == 200
    return response.json()


def _ids(rows):
    return [row["id"] for row in rows]


def _assert_error(response, status, code, message):
    assert response.status_code == status
    error = response.json()["error"]
    assert (error["code"], error["message"]) == (code, message)
    UUID(error["request_id"])


def test_empty_history(alice, history_url):
    assert _list(alice, history_url) == {
        "items": [],
        "next_cursor": None,
        "page_size": 24,
    }


def test_history_lists_finished_generations_newest_first(
    alice, history_url, add_generation
):
    failed = add_generation("failed", provider="gemini", model="gemini-3-pro-image")
    add_generation("pending")
    add_generation("processing")
    succeeded = add_generation("succeeded")

    items = _list(alice, history_url)["items"]

    common = {
        "prompt_excerpt": "A cup of coffee",
        "platform_preset": "instagram_post",
        "width": 1080,
        "height": 1080,
        "logo_mode": "none",
        "completed_at": "2026-06-07T12:30:15Z",
        "source": "web",
        "agent_name": None,
    }
    assert items == [
        {
            **common,
            "id": succeeded["id"],
            "provider": "openai",
            "model": "gpt-image-2",
            "status": "succeeded",
            "image_url": PUBLIC_URL + succeeded["image_path"],
            "error_message": None,
            "created_at": succeeded["created_at"].replace("+00:00", "Z"),
        },
        {
            **common,
            "id": failed["id"],
            "provider": "gemini",
            "model": "gemini-3-pro-image",
            "status": "failed",
            "image_url": None,
            "error_message": "Could not reach the provider.",
            "created_at": failed["created_at"].replace("+00:00", "Z"),
        },
    ]


def test_history_covers_only_the_requested_brand(alice, history_url, add_generation):
    other = alice.post("/brands", json={"name": "Other"}).json()
    add_generation(brand_id=other["id"])

    assert _list(alice, history_url)["items"] == []


@pytest.mark.parametrize(
    ("prompt", "excerpt"),
    [
        ("x" * 120, "x" * 120),
        ("x" * 121, "x" * 119 + "…"),
        ("x" * 117 + "    end", "x" * 117 + "…"),
    ],
    ids=["fits", "too long", "cut at spaces"],
)
def test_history_shortens_long_prompts(
    alice, history_url, add_generation, prompt, excerpt
):
    add_generation(prompt=prompt)

    [item] = _list(alice, history_url)["items"]
    assert item["prompt_excerpt"] == excerpt


def test_history_filters(alice, history_url, add_generation):
    openai_ok = add_generation("succeeded", provider="openai")
    gemini_ok = add_generation("succeeded", provider="gemini")
    gemini_failed = add_generation("failed", provider="gemini")

    def listed(**params):
        return _ids(_list(alice, history_url, **params)["items"])

    assert listed(provider="gemini") == _ids([gemini_failed, gemini_ok])
    assert listed(status="succeeded") == _ids([gemini_ok, openai_ok])
    assert listed(provider="gemini", status="failed") == _ids([gemini_failed])


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"provider": "midjourney"}, "Invalid provider filter: midjourney"),
        ({"status": "pending"}, "Invalid status filter: pending"),
    ],
)
def test_unknown_filters_are_refused(alice, history_url, params, message):
    response = alice.get(history_url, params=params)

    _assert_error(response, 400, "VALIDATION_ERROR", message)


def test_history_pages_through_every_generation(alice, history_url, add_generation):
    # All at the same moment, so that only the id separates one page from the next.
    same_time = "2026-06-07T12:30:00+00:00"
    rows = [add_generation(created_at=same_time) for _ in range(25)]

    first = _list(alice, history_url)
    second = _list(alice, history_url, cursor=first["next_cursor"])

    assert (len(first["items"]), len(second["items"])) == (24, 1)
    assert second["next_cursor"] is None
    listed = _ids(first["items"] + second["items"])
    assert listed == sorted(_ids(rows), reverse=True)


def test_full_last_page_has_no_next_page(alice, history_url, add_generation):
    for _ in range(24):
        add_generation()

    page = _list(alice, history_url)

    assert len(page["items"]) == 24
    assert page["next_cursor"] is None


def _cursor(payload: bytes) -> str:
    return base64.urlsafe_b64encode(payload).decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "not-valid-base64!!!",
        _cursor(b"\xff\xfe"),
        _cursor(b"not json"),
        _cursor(json.dumps(["2026-06-07T12:30:00Z", UNKNOWN_ID]).encode()),
        _cursor(json.dumps({"wrong": 1}).encode()),
        _cursor(json.dumps({"c": 1, "i": UNKNOWN_ID}).encode()),
        _cursor(json.dumps({"c": "2026-06-07T12:30:00Z", "i": 1}).encode()),
        _cursor(json.dumps({"c": "not-a-date", "i": UNKNOWN_ID}).encode()),
        _cursor(json.dumps({"c": "2026-06-07T12:30:00Z", "i": "not-a-uuid"}).encode()),
    ],
    ids=[
        "not base64",
        "not text",
        "not json",
        "not an object",
        "missing keys",
        "date not text",
        "id not text",
        "invalid date",
        "invalid id",
    ],
)
def test_malformed_cursor_is_refused(alice, history_url, cursor):
    response = alice.get(history_url, params={"cursor": cursor})

    _assert_error(response, 400, "VALIDATION_ERROR", "Invalid cursor")


def test_detail_of_a_successful_generation(alice, history_url, add_generation):
    row = add_generation(provider_request_id="req_abc")

    response = alice.get(f"{history_url}/{row['id']}")

    assert response.status_code == 200
    assert response.json() == {
        "id": row["id"],
        "prompt": "A cup of coffee",
        "provider": "openai",
        "model": "gpt-image-2",
        "platform_preset": "instagram_post",
        "width": 1080,
        "height": 1080,
        "logo_mode": "none",
        "status": "succeeded",
        "provider_request_id": "req_abc",
        "image_url": PUBLIC_URL + row["image_path"],
        "download_filename": "acme-instagram_post-20260607-123015.png",
        "error_code": None,
        "error_message": None,
        "created_at": row["created_at"].replace("+00:00", "Z"),
        "completed_at": "2026-06-07T12:30:15Z",
        "source": "web",
        "agent_name": None,
    }


def test_detail_of_a_failed_generation(alice, history_url, add_generation):
    row = add_generation("failed")

    detail = alice.get(f"{history_url}/{row['id']}").json()

    assert detail["status"] == "failed"
    assert detail["error_code"] == "NETWORK"
    assert detail["error_message"] == "Could not reach the provider."
    assert detail["image_url"] is None
    assert detail["download_filename"] is None


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_unfinished_generation_has_no_detail(alice, history_url, add_generation, status):
    row = add_generation(status)

    _assert_error(alice.get(f"{history_url}/{row['id']}"), *NOT_FOUND)


@pytest.mark.parametrize("status", ["pending", "processing"])
@pytest.mark.parametrize("read_first", ["list", "detail"])
def test_generation_unfinished_after_five_minutes_becomes_failed(
    alice, history_url, supabase, add_generation, status, read_first
):
    row = add_generation(status)
    detail_url = f"{history_url}/{row['id']}"
    supabase.pass_time(minutes=5)

    if read_first == "list":
        items = _list(alice, history_url)["items"]
        detail = alice.get(detail_url).json()
    else:
        detail = alice.get(detail_url).json()
        items = _list(alice, history_url, status="failed")["items"]

    assert [(i["id"], i["status"]) for i in items] == [(row["id"], "failed")]
    assert "You may have been charged" in items[0]["error_message"]
    assert detail["status"] == "failed"
    assert detail["error_code"] == "LOST"
    assert detail["error_message"] == items[0]["error_message"]
    assert detail["completed_at"] is not None
    assert detail["image_url"] is None


def test_generation_unfinished_for_less_than_five_minutes_is_left_alone(
    alice, history_url, supabase, add_generation
):
    row = add_generation("processing")
    supabase.pass_time(minutes=4, seconds=50)

    assert _list(alice, history_url)["items"] == []
    _assert_error(alice.get(f"{history_url}/{row['id']}"), *NOT_FOUND)
    assert row["status"] == "processing"


def test_successful_generation_without_a_completion_time_has_no_filename(
    alice, history_url, add_generation
):
    row = add_generation()
    row["completed_at"] = None

    detail = alice.get(f"{history_url}/{row['id']}").json()

    assert detail["image_url"] is not None
    assert detail["download_filename"] is None


def test_successful_generation_without_an_image_path_has_no_image_url(
    alice, history_url, add_generation
):
    row = add_generation()
    row["image_path"] = None

    detail = alice.get(f"{history_url}/{row['id']}").json()

    assert detail["image_url"] is None


def test_generation_of_another_brand_looks_nonexistent(
    alice, history_url, supabase, add_generation
):
    other = alice.post("/brands", json={"name": "Other"}).json()
    row = add_generation(brand_id=other["id"])

    for generation_id in (row["id"], UNKNOWN_ID):
        url = f"{history_url}/{generation_id}"
        _assert_error(alice.get(url), *NOT_FOUND)
        _assert_error(alice.delete(url), *NOT_FOUND)
    assert supabase.rows["generations"] == [row]


def test_deleting_a_generation_removes_its_image(
    alice, history_url, supabase, add_generation
):
    row = add_generation()
    kept = add_generation()

    response = alice.delete(f"{history_url}/{row['id']}")

    assert response.status_code == 204
    assert _ids(_list(alice, history_url)["items"]) == [kept["id"]]
    assert list(supabase.storage.files) == [kept["image_path"]]


def test_deleting_a_failed_generation(alice, history_url, supabase, add_generation):
    row = add_generation("failed")
    supabase.storage.remove_error = StorageApiError("Unavailable", "InternalError", 500)

    assert alice.delete(f"{history_url}/{row['id']}").status_code == 204
    assert _list(alice, history_url)["items"] == []


def test_deleting_a_generation_whose_image_is_already_gone(
    alice, history_url, supabase, add_generation
):
    row = add_generation()
    supabase.storage.remove_error = StorageApiError("Object not found", "not_found", 404)

    assert alice.delete(f"{history_url}/{row['id']}").status_code == 204
    assert _list(alice, history_url)["items"] == []


def test_generation_is_kept_when_its_image_cannot_be_deleted(
    alice, history_url, supabase, add_generation
):
    row = add_generation()
    supabase.storage.remove_error = StorageApiError("Unavailable", "InternalError", 500)

    response = alice.delete(f"{history_url}/{row['id']}")

    _assert_error(
        response,
        502,
        "STORAGE_DELETE_FAILED",
        "Failed to delete stored image. Please try again.",
    )
    assert _ids(_list(alice, history_url)["items"]) == [row["id"]]
