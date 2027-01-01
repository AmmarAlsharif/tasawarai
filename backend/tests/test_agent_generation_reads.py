"""An Agent finding out what a Brand can generate and looking at its Generations."""

import base64
import io
import json

import pytest
from PIL import Image

from app.config import settings

UNKNOWN_ID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def brand(alice):
    return alice.post("/brands", json={"name": "Acme"}).json()


@pytest.fixture
def agent(connect_agent):
    return connect_agent("alice")


# --- list_generation_options ---


@pytest.fixture
def allow_spending(supabase, agent):
    agent.call("list_brands")  # connects the Agent
    [connection] = supabase.rows["agent_connections"]
    connection["can_generate"] = True


@pytest.fixture
def add_key(supabase, brand):
    def _add_key(provider, **overrides):
        supabase.secrets[f"{provider}-secret-id"] = f"{provider}-secret-key"
        supabase.insert_row(
            "provider_keys",
            {
                "brand_id": brand["id"],
                "provider": provider,
                "vault_secret_id": f"{provider}-secret-id",
                "key_hint": "hint1234",
                **overrides,
            },
        )

    return _add_key


@pytest.fixture
def logo(supabase, brand):
    [row] = supabase.rows["brands"]
    row["logo_path"] = f"brands/{brand['id']}/logo.png"


def _options(agent, brand):
    return agent.call("list_generation_options", brand_id=brand["id"])


def _available(options):
    return [option["id"] for option in options if option["available"]]


def test_a_new_brand_reports_everything_blocking_it_and_where_to_fix_it(agent, brand):
    options = _options(agent, brand)

    assert options["ready_to_generate"] is False
    assert _available(options["providers"]) == []
    assert _available(options["logo_modes"]) == ["none", "prompt"]
    page = "https://app.example.com"
    assert [(b["code"], b["fix_url"]) for b in options["blocks"]] == [
        ("NO_SPENDING_PERMISSION", f"{page}/account"),
        ("NO_ACTIVE_KEY", f"{page}/{brand['id']}/keys"),
        ("NO_ACTIVE_KEY", f"{page}/{brand['id']}/keys"),
        ("LOGO_REQUIRED", f"{page}/{brand['id']}/settings"),
    ]
    assert "openai" in options["blocks"][1]["message"]
    assert "gemini" in options["blocks"][2]["message"]


def test_nothing_blocks_a_brand_that_is_ready(
    agent, brand, allow_spending, add_key, logo
):
    add_key("openai")
    add_key("gemini")

    options = _options(agent, brand)

    assert options["ready_to_generate"] is True
    assert options["blocks"] == []
    assert _available(options["providers"]) == ["openai", "gemini"]
    assert _available(options["logo_modes"]) == ["none", "prompt", "watermark", "both"]


def test_one_active_key_is_enough_to_generate(agent, brand, allow_spending, add_key):
    add_key("openai", is_active=False)
    add_key("gemini")

    options = _options(agent, brand)

    assert options["ready_to_generate"] is True
    assert _available(options["providers"]) == ["gemini"]


def test_a_key_does_not_help_without_spending_permission(agent, brand, add_key):
    add_key("openai")

    options = _options(agent, brand)

    assert options["ready_to_generate"] is False
    assert _available(options["providers"]) == ["openai"]


def test_options_never_show_a_key_or_its_hint(agent, brand, add_key):
    add_key("openai", label="my label")

    result = agent.call_result("list_generation_options", brand_id=brand["id"])
    shown = json.dumps(result)

    assert not result.get("isError")
    for secret in ("hint1234", "openai-secret", "my label"):
        assert secret not in shown


def test_options_describe_the_platform_presets(agent, brand):
    presets = _options(agent, brand)["platform_presets"]

    assert len(presets) == 13
    assert {
        "id": "instagram_story",
        "name": "Instagram Story",
        "width": 1080,
        "height": 1920,
    } in presets


@pytest.mark.parametrize(
    "answers, status, used",
    [
        (None, "not_started", False),
        ({"tagline": "Wake up well"}, "in_progress", False),
        (
            {"tone": "friendly", "audience": "Parents", "colors": ["#FF0000"]},
            "complete",
            True,
        ),
    ],
)
def test_options_say_whether_the_brand_kit_is_used(
    alice, agent, brand, answers, status, used
):
    if answers:
        url = f"/brands/{brand['id']}/kit"
        assert alice.put(url, json={"answers": answers}).status_code == 200

    kit = _options(agent, brand)["brand_kit"]

    assert (kit["status"], kit["used"]) == (status, used)
    assert ("incomplete" in (kit["note"] or "")) is not used


# --- list_generations ---


@pytest.fixture
def add_generation(supabase, brand):
    """Store a Generation directly, to get states and amounts the API can't quickly make."""

    def _add(status, **overrides):
        return supabase.insert_row(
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

    return _add


@pytest.fixture
def finished(alice, brand, add_key, providers):
    """A YouTube banner that Alice made in the web app."""
    add_key("openai")
    response = alice.post(
        f"/brands/{brand['id']}/generate",
        json={
            "prompt": "A cup of coffee",
            "provider": "openai",
            "platform_preset": "youtube_banner",
        },
    )
    assert response.status_code == 200
    return response.json()


def _add_failed(add_generation):
    return add_generation(
        "failed",
        error_code="NETWORK",
        error_message="Could not reach the provider.",
        completed_at="2026-06-07T12:30:15+00:00",
    )


def test_an_agent_lists_unfinished_and_finished_generations_newest_first(
    agent, brand, finished, add_generation
):
    failed = _add_failed(add_generation)
    pending = add_generation("pending")
    processing = add_generation("processing")

    page = agent.call("list_generations", brand_id=brand["id"])

    assert [(g["id"], g["status"]) for g in page["generations"]] == [
        (processing["id"], "processing"),
        (pending["id"], "pending"),
        (failed["id"], "failed"),
        (finished["id"], "succeeded"),
    ]
    assert page["generations"][2]["error_message"] == "Could not reach the provider."
    assert page["generations"][3]["image_url"] == finished["image_url"]
    assert page["next_cursor"] is None


def test_an_agent_pages_through_every_generation_once(agent, brand, add_generation):
    added = [add_generation("pending")["id"] for _ in range(25)]

    first = agent.call("list_generations", brand_id=brand["id"])
    second = agent.call(
        "list_generations", brand_id=brand["id"], cursor=first["next_cursor"]
    )

    listed = [g["id"] for g in first["generations"] + second["generations"]]
    assert listed == added[::-1]
    assert len(first["generations"]) == 24
    assert second["next_cursor"] is None


def test_long_prompts_are_shortened_in_the_list_only(agent, brand, add_generation):
    prompt = "coffee " * 500
    row = add_generation("pending", prompt=prompt)

    [listed] = agent.call("list_generations", brand_id=brand["id"])["generations"]
    generation, _ = _get(agent, brand, row["id"])

    assert len(listed["prompt_excerpt"]) <= 120
    assert generation["prompt"] == prompt


def test_an_agent_is_told_when_its_cursor_is_invalid(agent, brand):
    error = agent.call_error("list_generations", brand_id=brand["id"], cursor="nope")

    assert (error.code, error.message) == ("VALIDATION_ERROR", "Invalid cursor")


# --- get_generation ---


def _get(agent, brand, generation_id):
    result = agent.call_result(
        "get_generation", brand_id=brand["id"], generation_id=generation_id
    )
    assert not result.get("isError"), result
    images = [part for part in result["content"] if part["type"] == "image"]
    # Some Agents read only the content, so it has to carry the data too.
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"], images


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_an_unfinished_generation_is_returned_without_an_image(
    agent, brand, add_generation, status
):
    generation, images = _get(agent, brand, add_generation(status)["id"])

    assert generation["status"] == status
    assert generation["image_url"] is None
    assert images == []


def test_a_failed_generation_says_why(agent, brand, add_generation):
    generation, images = _get(agent, brand, _add_failed(add_generation)["id"])

    assert generation["status"] == "failed"
    assert generation["error_code"] == "NETWORK"
    assert generation["error_message"] == "Could not reach the provider."
    assert images == []


@pytest.mark.parametrize(
    "code, retryable, page",
    [
        ("INVALID_KEY", False, "keys"),
        ("LOGO_REQUIRED", False, "settings"),
        ("LOGO_UNREADABLE", False, "settings"),
        ("CONTENT_POLICY", False, None),
        ("BILLING_REQUIRED", False, None),
        ("MODEL_UNAVAILABLE", False, None),
        ("PROVIDER_CLIENT_ERROR", False, None),
        ("RATE_LIMITED", True, None),
        ("TIMEOUT", True, None),
        ("NETWORK", True, None),
        ("EMPTY_RESPONSE", True, None),
        ("PROVIDER_SERVER_ERROR", True, None),
        ("LOST", True, None),
        ("INTERNAL_ERROR", True, None),
    ],
)
def test_a_failed_generation_says_whether_to_retry_and_where_to_fix_it(
    agent, brand, add_generation, code, retryable, page
):
    row = add_generation("failed", error_code=code, error_message="It failed.")

    generation, _ = _get(agent, brand, row["id"])

    fix_url = f"https://app.example.com/{brand['id']}/{page}" if page else None
    assert (generation["retryable"], generation["fix_url"]) == (retryable, fix_url)


@pytest.mark.parametrize(
    "code, may_have_been_charged",
    [
        ("TIMEOUT", True),
        ("NETWORK", True),
        ("EMPTY_RESPONSE", True),
        ("PROVIDER_SERVER_ERROR", True),
        ("LOST", True),
        ("INTERNAL_ERROR", True),
        # The Provider clearly refused, or was never asked.
        ("RATE_LIMITED", False),
        ("INVALID_KEY", False),
        ("CONTENT_POLICY", False),
        ("LOGO_REQUIRED", False),
    ],
)
def test_a_failed_generation_says_whether_it_may_have_been_charged(
    agent, brand, add_generation, code, may_have_been_charged
):
    """Whatever its message says: older ones were stored without a warning."""
    row = add_generation("failed", error_code=code, error_message="Please try again.")

    generation, _ = _get(agent, brand, row["id"])

    assert generation["may_have_been_charged"] is may_have_been_charged


@pytest.mark.parametrize("status", ["pending", "succeeded"])
def test_a_generation_that_did_not_fail_has_nothing_to_say_about_failing(
    agent, brand, add_generation, status
):
    generation, _ = _get(agent, brand, add_generation(status)["id"])

    assert (generation["retryable"], generation["fix_url"]) == (None, None)
    assert generation["may_have_been_charged"] is None


def test_a_finished_generation_has_a_small_preview_and_the_public_link(
    agent, brand, finished
):
    generation, [image] = _get(agent, brand, finished["id"])

    assert generation["status"] == "succeeded"
    assert generation["prompt"] == "A cup of coffee"
    assert generation["image_url"] == (
        f"{settings.SUPABASE_URL}/storage/v1/object/public/brand-assets/"
        f"brands/{brand['id']}/generations/{finished['id']}.png"
    )
    assert image["mimeType"] == "image/jpeg"
    preview = Image.open(io.BytesIO(base64.b64decode(image["data"])))
    assert (preview.format, preview.size) == ("JPEG", (512, 288))


def test_a_transparent_image_is_previewed_on_white(agent, brand, finished, supabase):
    transparent = io.BytesIO()
    Image.new("RGBA", (100, 100), (0, 0, 0, 0)).save(transparent, format="PNG")
    [path] = supabase.storage.files
    supabase.storage.files[path] = transparent.getvalue()

    _, [image] = _get(agent, brand, finished["id"])

    preview = Image.open(io.BytesIO(base64.b64decode(image["data"])))
    assert preview.getpixel((50, 50)) == (255, 255, 255)


def test_a_finished_generation_is_still_returned_when_its_preview_cannot_be_made(
    agent, brand, finished, supabase
):
    supabase.storage.files.clear()

    generation, images = _get(agent, brand, finished["id"])

    assert generation["image_url"] == finished["image_url"]
    assert images == []


def test_an_image_far_bigger_than_any_platform_preset_is_not_previewed(
    agent, brand, finished, supabase
):
    huge = io.BytesIO()
    Image.new("1", (6000, 6000)).save(huge, format="PNG")
    [path] = supabase.storage.files
    supabase.storage.files[path] = huge.getvalue()

    generation, images = _get(agent, brand, finished["id"])

    assert generation["status"] == "succeeded"
    assert images == []


def test_a_lost_generation_is_reported_as_failed_with_a_warning(
    agent, brand, supabase, add_generation
):
    listed, fetched = add_generation("processing"), add_generation("pending")
    supabase.pass_time(minutes=6)

    generation, _ = _get(agent, brand, fetched["id"])
    page = agent.call("list_generations", brand_id=brand["id"])

    in_list = next(g for g in page["generations"] if g["id"] == listed["id"])
    for lost in (generation, in_list):
        assert lost["status"] == "failed"
        assert "You may have been charged" in lost["error_message"]


def test_a_generation_of_another_brand_looks_nonexistent(
    alice, sign_in, agent, brand, add_generation
):
    other = alice.post("/brands", json={"name": "Other"}).json()
    bobs = sign_in("bob").post("/brands", json={"name": "Bobs"}).json()

    errors = [
        agent.call_error(
            "get_generation", brand_id=brand["id"], generation_id=generation_id
        )
        for generation_id in (
            UNKNOWN_ID,
            add_generation("pending", brand_id=other["id"])["id"],
            add_generation("pending", brand_id=bobs["id"])["id"],
        )
    ]

    assert [error.code for error in errors] == ["GENERATION_NOT_FOUND"] * 3
    assert errors[0] == errors[1] == errors[2]


# --- Every tool ---


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("list_generation_options", {}),
        ("list_generations", {}),
        ("get_generation", {"generation_id": UNKNOWN_ID}),
    ],
)
def test_another_users_brand_looks_nonexistent(sign_in, agent, tool, arguments):
    bobs = sign_in("bob").post("/brands", json={"name": "Bobs"}).json()

    theirs = agent.call_error(tool, brand_id=bobs["id"], **arguments)
    missing = agent.call_error(tool, brand_id=UNKNOWN_ID, **arguments)

    assert theirs == missing
    assert theirs.code == "BRAND_NOT_FOUND"


def test_the_tools_are_marked_read_only(agent):
    tools = agent.request("tools/list").json()["result"]["tools"]
    read_only = {t["name"] for t in tools if t["annotations"]["readOnlyHint"]}

    assert {"list_generation_options", "list_generations", "get_generation"} <= read_only
