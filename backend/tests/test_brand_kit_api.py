"""What the web API does with Brand Kits, observed over HTTP."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

EMPTY_ANSWERS = {
    "tagline": None,
    "tone": None,
    "audience": None,
    "colors": [],
    "avoid_words": None,
}
COMPLETE_ANSWERS = {
    "tagline": "Wake up well",
    "tone": "friendly",
    "audience": "Busy parents",
    "colors": ["#FF0000", "#00AA11"],
    "avoid_words": "cheap",
}


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def brand(alice):
    return alice.post("/brands", json={"name": "Acme"}).json()


@pytest.fixture
def kit_url(brand):
    return f"/brands/{brand['id']}/kit"


def _save(user, kit_url, answers):
    response = user.put(kit_url, json={"answers": answers})
    assert response.status_code == 200
    return response.json()


def test_unstarted_kit_is_returned_empty(alice, brand, kit_url):
    response = alice.get(kit_url)

    assert response.status_code == 200
    assert response.json() == {
        "brand_id": brand["id"],
        "brand_name": "Acme",
        "answers": EMPTY_ANSWERS,
        "summary": None,
        "status": "not_started",
        "completed_at": None,
        "updated_at": None,
    }


def test_saving_a_complete_kit(alice, brand, kit_url):
    saved = _save(alice, kit_url, COMPLETE_ANSWERS)

    completed_at = datetime.fromisoformat(saved["completed_at"])
    assert abs(datetime.now(timezone.utc) - completed_at) < timedelta(minutes=1)
    assert saved["updated_at"] is not None
    assert saved == {
        "brand_id": brand["id"],
        "brand_name": "Acme",
        "answers": COMPLETE_ANSWERS,
        "summary": (
            "Brand: Acme\n"
            "Tagline: Wake up well\n"
            "Tone: friendly\n"
            "Audience: Busy parents\n"
            "Colors: #FF0000, #00AA11\n"
            "Avoid: cheap"
        ),
        "status": "complete",
        "completed_at": saved["completed_at"],
        "updated_at": saved["updated_at"],
    }
    assert alice.get(kit_url).json() == saved


def test_saving_some_answers_leaves_the_kit_in_progress(alice, kit_url):
    saved = _save(alice, kit_url, {"tagline": "Wake up well"})

    assert saved["answers"] == {**EMPTY_ANSWERS, "tagline": "Wake up well"}
    assert saved["status"] == "in_progress"
    assert saved["completed_at"] is None


def test_saving_replaces_every_answer(alice, kit_url):
    _save(alice, kit_url, COMPLETE_ANSWERS)

    saved = _save(alice, kit_url, {"tone": "formal"})

    assert saved["answers"] == {**EMPTY_ANSWERS, "tone": "formal"}
    assert saved["status"] == "in_progress"
    assert saved["completed_at"] is None


def test_clearing_every_answer_returns_the_kit_to_not_started(alice, kit_url):
    _save(alice, kit_url, COMPLETE_ANSWERS)

    saved = _save(alice, kit_url, {})

    assert saved["answers"] == EMPTY_ANSWERS
    assert saved["status"] == "not_started"
    assert saved["summary"] is None
    assert saved["completed_at"] is None


def test_editing_a_complete_kit_keeps_when_it_was_completed(alice, kit_url):
    first = _save(alice, kit_url, COMPLETE_ANSWERS)

    second = _save(alice, kit_url, {**COMPLETE_ANSWERS, "tagline": "New"})

    assert second["completed_at"] == first["completed_at"]
    assert second["updated_at"] > first["updated_at"]


def test_completing_a_kit_again_records_a_new_time(alice, kit_url):
    first = _save(alice, kit_url, COMPLETE_ANSWERS)
    _save(alice, kit_url, {"tone": "formal"})

    again = _save(alice, kit_url, COMPLETE_ANSWERS)

    assert again["completed_at"] > first["completed_at"]


def test_answers_are_tidied_before_saving(alice, kit_url):
    saved = _save(
        alice,
        kit_url,
        {
            "tagline": "  Wake up well  ",
            "audience": "   ",
            "colors": ["#ff00aa"],
            "avoid_words": "  cheap ",
        },
    )

    assert saved["answers"] == {
        "tagline": "Wake up well",
        "tone": None,
        "audience": None,
        "colors": ["#FF00AA"],
        "avoid_words": "cheap",
    }


@pytest.mark.parametrize(
    "invalid",
    [
        {"tagline": "x" * 161},
        {"tone": "sarcastic"},
        {"audience": "x"},
        {"audience": "x" * 501},
        {"colors": ["red"]},
        {"colors": ["#000000", "#111111", "#222222", "#333333"]},
        {"avoid_words": "x" * 501},
    ],
    ids=lambda answers: next(iter(answers)),
)
def test_invalid_answers_are_rejected_and_not_saved(alice, kit_url, invalid):
    before = _save(alice, kit_url, COMPLETE_ANSWERS)

    response = alice.put(kit_url, json={"answers": {**COMPLETE_ANSWERS, **invalid}})

    assert response.status_code == 400
    error = response.json()["error"]
    UUID(error.pop("request_id"))
    assert error == {"code": "VALIDATION_ERROR", "message": "Invalid request payload"}
    assert alice.get(kit_url).json() == before


def test_answers_are_required(alice, kit_url):
    response = alice.put(kit_url, json={})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
