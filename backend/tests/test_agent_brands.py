"""What an Agent can do with Brands and Brand Kits, observed over /mcp."""

import pytest

UNKNOWN_BRAND_ID = "99999999-9999-4999-8999-999999999999"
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
    """Alice in the web app."""
    return sign_in("alice")


@pytest.fixture
def agent(connect_agent):
    """Alice's Agent."""
    return connect_agent("alice")


@pytest.fixture
def brand(alice):
    return alice.post("/brands", json={"name": "Acme"}).json()


@pytest.fixture
def complete_kit(alice, brand):
    response = alice.put(
        f"/brands/{brand['id']}/kit", json={"answers": COMPLETE_ANSWERS}
    )
    assert response.status_code == 200
    return response.json()


# --- Reading ---


def test_get_brand_returns_the_brand_and_its_complete_kit(
    alice, agent, brand, complete_kit
):
    read = agent.call("get_brand", brand_id=brand["id"])

    assert read == {
        "brand": alice.get(f"/brands/{brand['id']}").json(),
        "brand_kit": complete_kit,
    }
    assert read["brand_kit"]["status"] == "complete"


def test_get_brand_returns_an_empty_kit_when_none_was_started(agent, brand):
    read = agent.call("get_brand", brand_id=brand["id"])

    assert read["brand_kit"]["status"] == "not_started"
    assert read["brand_kit"]["answers"] == EMPTY_ANSWERS


# --- Creating and renaming ---


def test_create_brand_adds_it_to_the_users_brands(alice, agent):
    created = agent.call("create_brand", name="  Acme Coffee  ")

    assert created["name"] == "Acme Coffee"
    assert created["kit_status"] == "not_started"
    assert alice.get(f"/brands/{created['id']}").json() == created


def test_rename_brand_changes_its_name(alice, agent, brand):
    renamed = agent.call("rename_brand", brand_id=brand["id"], name="  Acme Tea ")

    assert renamed["name"] == "Acme Tea"
    assert alice.get(f"/brands/{brand['id']}").json() == renamed


def test_a_name_already_used_in_any_letter_case_is_refused(alice, agent, brand):
    other = agent.call("create_brand", name="Other")

    for error in (
        agent.call_error("create_brand", name="ACME"),
        agent.call_error("rename_brand", brand_id=other["id"], name="ACME"),
    ):
        assert error.code == "DUPLICATE_BRAND_NAME"
        assert error.retryable is False
    assert [b["name"] for b in alice.get("/brands").json()] == ["Other", "Acme"]


@pytest.mark.parametrize("name", ["A", "  A  ", "x" * 121])
def test_a_name_of_invalid_length_is_refused(alice, agent, brand, name):
    for error in (
        agent.call_error("create_brand", name=name),
        agent.call_error("rename_brand", brand_id=brand["id"], name=name),
    ):
        assert vars(error) == {
            "code": "VALIDATION_ERROR",
            "message": "name: Brand name must be between 2 and 120 characters",
            "retryable": False,
            "fix_url": None,
        }
    assert [b["name"] for b in alice.get("/brands").json()] == ["Acme"]


# --- Editing the Brand Kit ---


def test_update_brand_kit_changes_only_the_answers_sent(
    alice, agent, brand, complete_kit
):
    updated = agent.call(
        "update_brand_kit",
        brand_id=brand["id"],
        changes={"tagline": " Rise ", "colors": ["#abcdef"], "tone": None},
    )

    kit = updated["brand_kit"]
    assert updated["previous_answers"] == COMPLETE_ANSWERS
    assert kit["answers"] == {
        **COMPLETE_ANSWERS,
        "tagline": "Rise",
        "colors": ["#ABCDEF"],
    }
    assert kit["status"] == "complete"
    assert kit["completed_at"] == complete_kit["completed_at"]
    assert kit["summary"] == (
        "Brand: Acme\n"
        "Tagline: Rise\n"
        "Tone: friendly\n"
        "Audience: Busy parents\n"
        "Colors: #ABCDEF\n"
        "Avoid: cheap"
    )
    assert alice.get(f"/brands/{brand['id']}/kit").json() == kit


def test_update_brand_kit_starts_and_completes_a_kit(agent, brand):
    started = agent.call(
        "update_brand_kit", brand_id=brand["id"], changes={"tone": "formal"}
    )
    completed = agent.call(
        "update_brand_kit",
        brand_id=brand["id"],
        changes={"audience": "Chefs", "colors": ["#000000"]},
    )

    assert started["previous_answers"] == EMPTY_ANSWERS
    assert started["brand_kit"]["status"] == "in_progress"
    assert completed["previous_answers"] == {**EMPTY_ANSWERS, "tone": "formal"}
    assert completed["brand_kit"]["status"] == "complete"
    assert completed["brand_kit"]["completed_at"] is not None


def test_update_brand_kit_clears_the_answers_named(alice, agent, brand, complete_kit):
    updated = agent.call(
        "update_brand_kit", brand_id=brand["id"], clear=["colors", "tagline"]
    )

    kit = updated["brand_kit"]
    assert updated["previous_answers"] == COMPLETE_ANSWERS
    assert kit["answers"] == {**COMPLETE_ANSWERS, "colors": [], "tagline": None}
    assert kit["status"] == "in_progress"
    assert kit["completed_at"] is None
    assert alice.get(f"/brands/{brand['id']}/kit").json() == kit


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({}, "Nothing to change"),
        ({"changes": {"tone": None}}, "Nothing to change"),
        ({"changes": {"tagline": "  "}}, "changes.tagline: "),
        ({"changes": {"colors": []}}, "changes.colors: "),
        ({"changes": {"tagline": "New"}, "clear": ["tagline"]}, "tagline"),
        ({"changes": {"slogan": "New"}}, "changes.slogan: "),
        ({"changes": {"tagline": "New", "tone": "sarcastic"}}, "changes.tone: "),
        ({"changes": {"audience": "x"}}, "Audience must be at least 2 characters"),
        ({"clear": ["logo"]}, "clear.0: "),
    ],
)
def test_an_unusable_brand_kit_change_is_explained_and_not_saved(
    alice, agent, brand, complete_kit, arguments, message
):
    error = agent.call_error("update_brand_kit", brand_id=brand["id"], **arguments)

    assert error.code == "VALIDATION_ERROR"
    assert message in error.message
    assert error.retryable is False
    assert alice.get(f"/brands/{brand['id']}/kit").json() == complete_kit


@pytest.mark.parametrize("already_started", [True, False])
def test_an_answer_saved_at_the_same_moment_is_kept(
    alice, agent, brand, supabase, already_started
):
    kit_url = f"/brands/{brand['id']}/kit"
    if already_started:
        alice.put(kit_url, json={"answers": {"avoid_words": "cheap"}})

    def save_from_the_web_app():
        supabase.before_kit_write = lambda: None
        alice.put(kit_url, json={"answers": {"tone": "formal"}})

    supabase.before_kit_write = save_from_the_web_app

    updated = agent.call(
        "update_brand_kit", brand_id=brand["id"], changes={"tagline": "Rise"}
    )

    both = {**EMPTY_ANSWERS, "tone": "formal", "tagline": "Rise"}
    assert updated["previous_answers"] == {**EMPTY_ANSWERS, "tone": "formal"}
    assert updated["brand_kit"]["answers"] == both
    assert alice.get(kit_url).json()["answers"] == both


def test_an_update_that_keeps_being_overtaken_can_be_tried_again(
    alice, agent, brand, supabase
):
    kit_url = f"/brands/{brand['id']}/kit"
    alice.put(kit_url, json={"answers": {"tone": "formal"}})

    def save_from_the_web_app():
        supabase.before_kit_write = lambda: None
        alice.put(kit_url, json={"answers": {"tone": "formal"}})
        supabase.before_kit_write = save_from_the_web_app

    supabase.before_kit_write = save_from_the_web_app

    error = agent.call_error(
        "update_brand_kit", brand_id=brand["id"], changes={"tagline": "Rise"}
    )

    assert (error.code, error.retryable) == ("BRAND_KIT_BUSY", True)
    assert "nothing was saved" in error.message
    supabase.before_kit_write = lambda: None
    assert alice.get(kit_url).json()["answers"]["tagline"] is None


# --- Which Brand ---

ON_A_BRAND = {
    "get_brand": {},
    "rename_brand": {"name": "Mine now"},
    "update_brand_kit": {"changes": {"tagline": "Mine now"}},
}


@pytest.mark.parametrize("tool", ON_A_BRAND)
def test_someone_elses_brand_looks_like_one_that_does_not_exist(
    alice, connect_agent, brand, complete_kit, tool
):
    bobs_agent = connect_agent("bob")

    not_his = bobs_agent.call_error(tool, brand_id=brand["id"], **ON_A_BRAND[tool])
    unknown = bobs_agent.call_error(tool, brand_id=UNKNOWN_BRAND_ID, **ON_A_BRAND[tool])

    assert not_his == unknown
    assert not_his.code == "BRAND_NOT_FOUND"
    assert not_his.retryable is False
    assert alice.get(f"/brands/{brand['id']}").json()["name"] == "Acme"
    assert alice.get(f"/brands/{brand['id']}/kit").json() == complete_kit


@pytest.mark.parametrize("tool", ON_A_BRAND)
def test_the_brand_must_be_named(agent, brand, tool):
    error = agent.call_error(tool, **ON_A_BRAND[tool])

    assert error.code == "VALIDATION_ERROR"
    assert error.message == "brand_id: Field required"
