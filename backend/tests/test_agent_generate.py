"""An Agent making images, from the request to the finished Generation."""

import logging
import threading
import time

import pytest

from app.config import settings
from tests.agent_client import CODEX

# No test may reach a real Provider.
pytestmark = pytest.mark.usefixtures("providers")

ACCOUNT_PAGE = "https://app.example.com/account"
REQUEST = {
    "prompt": "A cup of coffee",
    "provider": "openai",
    "platform_preset": "instagram_post",
    "logo_mode": "none",
    "request_id": "coffee-1",
}


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def add_key(supabase):
    def _add_key(brand, provider="openai"):
        secret_id = f"{brand['id']}-{provider}"
        supabase.secrets[secret_id] = f"{provider}-secret-key"
        return supabase.insert_row(
            "provider_keys",
            {
                "brand_id": brand["id"],
                "provider": provider,
                "vault_secret_id": secret_id,
                "key_hint": "hint1234",
            },
        )

    return _add_key


@pytest.fixture
def brand(alice, add_key):
    """Alice's Brand, with an active Provider Key for each Provider."""
    brand = alice.post("/brands", json={"name": "Acme"}).json()
    add_key(brand, "openai")
    add_key(brand, "gemini")
    return brand


@pytest.fixture
def agent(connect_agent, alice):
    """Claude Code, connected and with Spending Permission."""
    agent = connect_agent("alice")
    agent.call("list_brands")
    _set_spending(alice, "Claude Code", True)
    return agent


def _connection_url(user, name):
    [connection] = [
        c
        for c in user.get("/agent-connections").json()["connections"]
        if c["name"] == name
    ]
    return f"/agent-connections/{connection['id']}"


def _set_spending(user, name, allowed):
    response = user.patch(_connection_url(user, name), json={"can_generate": allowed})
    assert response.status_code == 200


def _generate(agent, brand, **overrides):
    return agent.call("generate_image", brand_id=brand["id"], **{**REQUEST, **overrides})


def _refused(agent, brand, **overrides):
    return agent.call_error(
        "generate_image", brand_id=brand["id"], **{**REQUEST, **overrides}
    )


def _finish(agent, brand, generation):
    """Check back, as an Agent does, until the Generation ends."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        current = agent.call(
            "get_generation", brand_id=brand["id"], generation_id=generation["id"]
        )
        if current["status"] in ("succeeded", "failed"):
            return current
        time.sleep(0.01)
    raise AssertionError("The Generation never finished")


def _listed(agent, brand):
    return agent.call("list_generations", brand_id=brand["id"])["generations"]


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_an_agent_starts_a_generation_and_follows_it_to_the_image(
    agent, brand, providers, provider
):
    let_it_answer = providers.hold()

    started = _generate(agent, brand, provider=provider)
    let_it_answer()
    finished = _finish(agent, brand, started)

    assert started["status"] in ("pending", "processing")
    assert started["image_url"] is None
    assert (finished["id"], finished["status"]) == (started["id"], "succeeded")
    assert finished["image_url"].endswith(f"/{started['id']}.png")
    assert len(providers.requests) == 1


def test_the_brand_kit_is_applied_as_in_the_web_app(alice, agent, brand, providers):
    saved = alice.put(
        f"/brands/{brand['id']}/kit",
        json={
            "answers": {
                "tone": "friendly",
                "audience": "Busy parents",
                "colors": ["#FF0000"],
            }
        },
    )
    assert saved.status_code == 200
    body = {name: value for name, value in REQUEST.items() if name != "request_id"}
    alice.post(f"/brands/{brand['id']}/generate", json=body)

    _finish(agent, brand, _generate(agent, brand))

    from_web, from_agent = providers.requests
    assert "Busy parents" in from_agent.prompt
    assert from_agent.body == from_web.body


def test_a_failure_is_reported_when_the_agent_checks_back(agent, brand, providers):
    providers.fail_with(500, {"error": {"message": "Down"}})

    finished = _finish(agent, brand, _generate(agent, brand))

    assert (finished["status"], finished["error_code"]) == (
        "failed",
        "PROVIDER_SERVER_ERROR",
    )
    assert len(providers.requests) == 1


# --- Refusals ---


def _assert_nothing_started(supabase, providers):
    assert supabase.rows["generations"] == []
    assert providers.requests == []


def test_without_spending_permission_it_is_refused(
    alice, agent, brand, supabase, providers
):
    _set_spending(alice, "Claude Code", False)

    refusal = _refused(agent, brand)

    assert (refusal.code, refusal.fix_url) == ("NO_SPENDING_PERMISSION", ACCOUNT_PAGE)
    _assert_nothing_started(supabase, providers)


def test_without_an_active_key_it_is_refused(alice, agent, supabase, providers):
    brand = alice.post("/brands", json={"name": "Keyless"}).json()

    refusal = _refused(agent, brand)

    assert refusal.code == "NO_ACTIVE_KEY"
    assert refusal.fix_url == f"https://app.example.com/{brand['id']}/keys"
    _assert_nothing_started(supabase, providers)


@pytest.mark.parametrize("logo_mode", ["watermark", "both"])
def test_stamping_a_missing_logo_is_refused(
    agent, brand, supabase, providers, logo_mode
):
    refusal = _refused(agent, brand, logo_mode=logo_mode)

    assert refusal.code == "LOGO_REQUIRED"
    assert refusal.fix_url == f"https://app.example.com/{brand['id']}/settings"
    _assert_nothing_started(supabase, providers)


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": "  ab  "},
        {"prompt": "x" * 4001},
        {"provider": "midjourney"},
        {"platform_preset": "myspace_post"},
        {"logo_mode": "huge"},
        {"request_id": "   "},
        {"request_id": "x" * 201},
    ],
    ids=lambda overrides: next(iter(overrides)),
)
def test_an_invalid_request_is_refused(agent, brand, supabase, providers, overrides):
    refusal = _refused(agent, brand, **overrides)

    assert refusal.code == "VALIDATION_ERROR"
    assert next(iter(overrides)) in refusal.message
    _assert_nothing_started(supabase, providers)


def test_another_users_brand_looks_nonexistent(sign_in, agent, supabase, providers):
    brand = sign_in("bob").post("/brands", json={"name": "Bobs"}).json()

    assert _refused(agent, brand).code == "BRAND_NOT_FOUND"
    _assert_nothing_started(supabase, providers)


def test_after_a_crash_the_agent_is_told_to_repeat_the_same_request(
    agent, brand, supabase, providers
):
    def crash():
        raise RuntimeError("database is down")

    supabase.before_agent_start = crash

    error = _refused(agent, brand)

    assert (error.code, error.retryable) == ("INTERNAL_ERROR", True)
    assert "same request_id" in error.message
    supabase.before_agent_start = lambda: None
    _finish(agent, brand, _generate(agent, brand))
    assert len(providers.requests) == 1


# --- What the User changes while a request is on its way ---


def test_spending_turned_off_at_the_same_moment_wins(
    alice, agent, brand, supabase, providers
):
    supabase.before_agent_start = lambda: _set_spending(alice, "Claude Code", False)

    refusal = _refused(agent, brand)

    assert (refusal.code, refusal.fix_url) == ("NO_SPENDING_PERMISSION", ACCOUNT_PAGE)
    _assert_nothing_started(supabase, providers)


def test_a_disconnect_at_the_same_moment_wins(alice, agent, brand, supabase, providers):
    url = _connection_url(alice, "Claude Code")
    supabase.before_agent_start = lambda: alice.post(f"{url}/disconnect")

    refusal = _refused(agent, brand)

    assert (refusal.code, refusal.fix_url) == ("AGENT_DISCONNECTED", ACCOUNT_PAGE)
    _assert_nothing_started(supabase, providers)


def test_a_brand_deleted_at_the_same_moment_is_not_found(
    agent, brand, supabase, providers
):
    supabase.before_agent_start = lambda: supabase.rows["brands"].clear()

    assert _refused(agent, brand).code == "BRAND_NOT_FOUND"
    _assert_nothing_started(supabase, providers)


@pytest.mark.parametrize("change", ["spending off", "disconnect"])
def test_work_under_way_finishes_after_the_user_stops_the_agent(
    alice, agent, brand, providers, change
):
    let_it_answer = providers.hold()
    _generate(agent, brand)

    if change == "disconnect":
        alice.post(_connection_url(alice, "Claude Code") + "/disconnect")
    else:
        _set_spending(alice, "Claude Code", False)
    let_it_answer()

    [item] = _wait_for_history(alice, brand)
    assert item["status"] == "succeeded"


def _wait_for_history(user, brand):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if items := user.get(f"/brands/{brand['id']}/generations").json()["items"]:
            return items
        time.sleep(0.01)
    raise AssertionError("Nothing appeared in History")


# --- Repeated requests ---


def test_repeating_a_request_returns_the_original_generation(agent, brand, providers):
    first = _generate(agent, brand)
    finished = _finish(agent, brand, first)

    assert _generate(agent, brand) == finished
    assert _generate(agent, brand, prompt=f"  {REQUEST['prompt']} ") == finished
    assert len(_listed(agent, brand)) == 1
    assert len(providers.requests) == 1


def test_a_repeat_works_even_when_a_new_request_would_be_refused(
    alice, agent, brand, supabase
):
    finished = _finish(agent, brand, _generate(agent, brand))
    _set_spending(alice, "Claude Code", False)
    supabase.rows["provider_keys"].clear()

    assert _generate(agent, brand) == finished


def test_a_repeat_reports_that_the_original_was_lost(
    agent, brand, supabase, providers
):
    providers.hold()
    _generate(agent, brand)
    supabase.pass_time(minutes=5)

    repeated = _generate(agent, brand)

    assert (repeated["status"], repeated["error_code"]) == ("failed", "LOST")
    assert len(providers.requests) == 1


def test_request_ids_are_shared_by_all_the_users_agents(
    alice, agent, brand, connect_agent, providers
):
    codex = connect_agent("alice", CODEX)
    codex.call("list_brands")
    _set_spending(alice, "Codex", True)
    started = _generate(agent, brand)

    assert _generate(codex, brand)["id"] == started["id"]
    assert len(_listed(agent, brand)) == 1


def test_another_user_can_use_the_same_request_id(
    sign_in, agent, brand, connect_agent, add_key
):
    bob = sign_in("bob")
    bobs_brand = bob.post("/brands", json={"name": "Bobs"}).json()
    add_key(bobs_brand)
    bobs_agent = connect_agent("bob")
    bobs_agent.call("list_brands")
    _set_spending(bob, "Claude Code", True)
    started = _generate(agent, brand)

    assert _generate(bobs_agent, bobs_brand)["id"] != started["id"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": "A cup of tea"},
        {"provider": "gemini"},
        {"platform_preset": "instagram_story"},
        {"logo_mode": "prompt"},
    ],
    ids=lambda overrides: next(iter(overrides)),
)
def test_reusing_a_request_id_with_different_details_is_refused(
    agent, brand, providers, overrides
):
    _finish(agent, brand, _generate(agent, brand))

    refusal = _refused(agent, brand, **overrides)

    assert refusal.code == "REQUEST_ID_REUSED"
    assert "request_id" in refusal.message
    assert len(providers.requests) == 1


def test_reusing_a_request_id_for_another_brand_is_refused(
    alice, agent, brand, add_key, providers
):
    other = alice.post("/brands", json={"name": "Other"}).json()
    add_key(other)
    _finish(agent, brand, _generate(agent, brand))

    assert _refused(agent, other).code == "REQUEST_ID_REUSED"
    assert len(providers.requests) == 1


@pytest.mark.parametrize("prompt", [REQUEST["prompt"], "A cup of tea"])
def test_a_repeat_that_arrives_at_the_same_moment_starts_nothing(
    agent, brand, supabase, providers, prompt
):
    """The second request looked for the first one just before it was stored."""
    first = []

    def other_request_goes_first():
        supabase.before_agent_start = lambda: None
        first.append(_generate(agent, brand))

    supabase.before_agent_start = other_request_goes_first

    if prompt == REQUEST["prompt"]:
        assert _generate(agent, brand)["id"] == first[0]["id"]
    else:
        assert _refused(agent, brand, prompt=prompt).code == "REQUEST_ID_REUSED"
    _finish(agent, brand, first[0])
    assert len(providers.requests) == 1


# --- Agent Limits ---


@pytest.fixture
def codex(connect_agent, alice, agent):
    """Alice's other Agent, also with Spending Permission."""
    codex = connect_agent("alice", CODEX)
    codex.call("list_brands")
    _set_spending(alice, "Codex", True)
    return codex


@pytest.fixture
def other_brand(alice, add_key):
    other = alice.post("/brands", json={"name": "Other"}).json()
    add_key(other)
    return other


def test_a_fourth_unfinished_generation_is_refused_until_one_finishes(
    agent, codex, brand, other_brand, providers
):
    let_them_answer = providers.hold()
    first = _generate(agent, brand, request_id="1")
    _generate(codex, brand, request_id="2")
    _generate(agent, other_brand, request_id="3")

    refusal = _refused(codex, other_brand, request_id="4")

    assert (refusal.code, refusal.retryable) == ("UNFINISHED_LIMIT_REACHED", True)
    assert "at most 3 unfinished Generations" in refusal.message
    let_them_answer()
    _finish(agent, brand, first)
    assert _generate(codex, other_brand, request_id="4")["id"]


def test_the_daily_limit_counts_failures_and_says_when_it_ends(
    monkeypatch, agent, codex, brand, other_brand, supabase, providers
):
    monkeypatch.setattr(settings, "AGENT_MAX_DAILY_GENERATIONS", 2)
    first = _finish(agent, brand, _generate(agent, brand, request_id="1"))
    supabase.pass_time(hours=23)
    providers.fail_with(500, {"error": {"message": "Down"}})
    second = _generate(codex, other_brand, request_id="2")
    assert _finish(codex, other_brand, second)["status"] == "failed"

    refusal = _refused(codex, brand, request_id="3")

    assert (refusal.code, refusal.retryable) == ("DAILY_LIMIT_REACHED", True)
    assert "at most 2 Generations per 24 hours" in refusal.message
    assert first["created_at"].startswith("2026-01-01T")
    first_time = first["created_at"].removeprefix("2026-01-01T").removesuffix("Z")
    assert f"2026-01-02 {first_time} UTC" in refusal.message
    supabase.pass_time(hours=1)
    assert _generate(codex, brand, request_id="3")["id"]


def test_a_generation_the_user_deletes_stops_counting(
    monkeypatch, alice, agent, brand
):
    monkeypatch.setattr(settings, "AGENT_MAX_DAILY_GENERATIONS", 1)
    first = _finish(agent, brand, _generate(agent, brand, request_id="1"))
    assert _refused(agent, brand, request_id="2").code == "DAILY_LIMIT_REACHED"

    alice.delete(f"/brands/{brand['id']}/generations/{first['id']}")

    assert _generate(agent, brand, request_id="2")["id"] != first["id"]


def test_lost_generations_do_not_block_new_ones(agent, brand, supabase, providers):
    providers.hold()
    for request_id in ("1", "2", "3"):
        _generate(agent, brand, request_id=request_id)
    supabase.pass_time(minutes=5)

    assert _generate(agent, brand, request_id="4")["status"] == "pending"


@pytest.mark.parametrize(
    "limit", ["AGENT_MAX_UNFINISHED_GENERATIONS", "AGENT_MAX_DAILY_GENERATIONS"]
)
def test_a_repeat_works_even_when_a_limit_is_reached(
    monkeypatch, agent, brand, providers, limit
):
    monkeypatch.setattr(settings, limit, 1)
    providers.hold()
    started = _generate(agent, brand)
    assert _refused(agent, brand, request_id="another").retryable

    assert _generate(agent, brand)["id"] == started["id"]


def test_the_web_app_is_neither_limited_nor_counted(
    monkeypatch, alice, agent, brand
):
    monkeypatch.setattr(settings, "AGENT_MAX_DAILY_GENERATIONS", 1)
    body = {name: value for name, value in REQUEST.items() if name != "request_id"}

    def generate_in_web_app():
        return alice.post(f"/brands/{brand['id']}/generate", json=body).status_code

    assert generate_in_web_app() == 200
    _finish(agent, brand, _generate(agent, brand, request_id="1"))
    assert _refused(agent, brand, request_id="2").code == "DAILY_LIMIT_REACHED"
    assert generate_in_web_app() == 200


# --- Staying responsive and keeping keys out of sight ---


def test_other_requests_are_answered_while_an_image_is_being_stored(
    agent, brand, supabase
):
    storing, answered = threading.Event(), threading.Event()
    answered_in_time = []

    def store_slowly():
        storing.set()
        answered_in_time.append(answered.wait(5))

    supabase.storage.after_upload = store_slowly
    started = _generate(agent, brand)
    assert storing.wait(5)

    agent.call("list_brands")
    answered.set()

    assert _finish(agent, brand, started)["status"] == "succeeded"
    assert answered_in_time == [True]


def test_a_run_that_cannot_store_its_outcome_is_only_logged(
    agent, brand, supabase, providers, caplog
):
    """The Provider's error, which repeats the key, must not come along in the log."""
    echo = {"error": {"message": "Bad key gemini-secret-key", "code": 400}}
    providers.fail_with(400, echo)
    update_row = supabase.update_row

    def update_row_unless_failing(table, row, values):
        if values.get("error_code") not in (None, "LOST"):
            raise RuntimeError("database is down")
        return update_row(table, row, values)

    supabase.update_row = update_row_unless_failing
    started = _generate(agent, brand, provider="gemini")
    deadline = time.monotonic() + 5
    while "background run broke" not in caplog.text and time.monotonic() < deadline:
        time.sleep(0.01)

    assert "database is down" in caplog.text
    assert "never retrieved" not in caplog.text
    assert "gemini-secret-key" not in caplog.text
    supabase.pass_time(minutes=5)
    assert _finish(agent, brand, started)["error_code"] == "LOST"


@pytest.mark.parametrize("provider", ["openai", "gemini"])
@pytest.mark.parametrize("works", [True, False])
def test_provider_keys_never_reach_the_agent_records_or_logs(
    agent, brand, supabase, providers, caplog, provider, works
):
    caplog.set_level(logging.DEBUG)
    key = f"{provider}-secret-key"
    if not works:
        providers.fail_with(401, {"error": {"message": f"Bad key {key}", "code": 401}})

    started = agent.call_result(
        "generate_image", brand_id=brand["id"], **{**REQUEST, "provider": provider}
    )
    finished = _finish(agent, brand, started["structuredContent"])

    assert finished["status"] == ("succeeded" if works else "failed")
    assert providers.requests[0].api_key == key
    seen = f"{started} {finished} {supabase.rows} {caplog.text}"
    assert "generate start" in seen
    assert key not in seen
    assert "hint1234" not in f"{started} {finished}"


# --- History ---


def _history_item_and_detail(user, brand):
    [item] = _wait_for_history(user, brand)
    detail = user.get(f"/brands/{brand['id']}/generations/{item['id']}").json()
    return item, detail


def test_history_names_the_agent_that_started_a_generation(alice, agent, brand):
    _generate(agent, brand)

    for shown in _history_item_and_detail(alice, brand):
        assert (shown["source"], shown["agent_name"]) == ("agent", "Claude Code")


def test_history_shows_an_agents_generation_after_its_connection_is_gone(
    alice, agent, brand, supabase
):
    _finish(agent, brand, _generate(agent, brand))
    supabase.rows["agent_connections"].clear()
    supabase.rows["generations"][0]["agent_connection_id"] = None  # ON DELETE SET NULL

    for shown in _history_item_and_detail(alice, brand):
        assert (shown["source"], shown["agent_name"]) == ("agent", None)


def test_history_shows_web_generations_as_web(alice, brand):
    body = {name: value for name, value in REQUEST.items() if name != "request_id"}
    alice.post(f"/brands/{brand['id']}/generate", json=body)

    for shown in _history_item_and_detail(alice, brand):
        assert (shown["source"], shown["agent_name"]) == ("web", None)
