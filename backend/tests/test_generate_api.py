"""What the web API does when asked for an image, observed over HTTP."""

import asyncio
import io
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from app.config import settings
from tests.web_client import assert_error

PUBLIC_URL = f"{settings.SUPABASE_URL}/storage/v1/object/public/brand-assets/"
COMPLETE_KIT = {
    "tagline": "Wake up well",
    "tone": "friendly",
    "audience": "Busy parents",
    "colors": ["#FF0000", "#00AA11"],
    "avoid_words": "cheap",
}
KIT_IN_PROMPT = (
    "=== BRAND IDENTITY ===\n"
    "Brand: Acme\n"
    'Tagline: "Wake up well"\n'
    "Visual style: Warm, welcoming, and inclusive. "
    "Soft edges, open compositions, and accessible imagery.\n"
    "Target audience: Busy parents — design should resonate with this demographic.\n"
    "Brand colors: #FF0000, #00AA11 — incorporate these as the dominant palette.\n"
    "AVOID the following in all visual and textual elements: cheap"
)
LOGO_REQUIRED = (
    400,
    "LOGO_REQUIRED",
    "This logo mode requires an uploaded brand logo. "
    "Please upload a logo on the Settings page.",
)
TIMEOUT = (
    502,
    "TIMEOUT",
    "The request took too long to complete. You may have been charged by the provider.",
)
CRASH_AFTER_THE_PROVIDER = (
    500,
    "INTERNAL_ERROR",
    "Something went wrong on our side. You may have been charged by the provider.",
)

# No test may reach a real Provider.
pytestmark = pytest.mark.usefixtures("providers")

both_providers = pytest.mark.parametrize("provider", ["openai", "gemini"])


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def brand(alice, supabase):
    """Alice's Brand, with an active Provider Key for each Provider."""
    brand = alice.post("/brands", json={"name": "Acme"}).json()
    for provider in ("openai", "gemini"):
        _add_key(supabase, brand, provider)
    return brand


@pytest.fixture
def logo(alice, brand):
    red_square = io.BytesIO()
    Image.new("RGB", (100, 100), "red").save(red_square, format="PNG")
    response = alice.post(
        f"/brands/{brand['id']}/logo",
        files={"file": ("logo.png", red_square.getvalue(), "image/png")},
    )
    assert response.status_code == 200


def _add_key(supabase, brand, provider, **overrides):
    supabase.secrets[f"{provider}-secret-id"] = f"{provider}-key"
    return supabase.insert_row(
        "provider_keys",
        {
            "brand_id": brand["id"],
            "provider": provider,
            "vault_secret_id": f"{provider}-secret-id",
            **overrides,
        },
    )


def _generate(user, brand, **overrides):
    body = {
        "prompt": "A cup of coffee",
        "provider": "openai",
        "platform_preset": "instagram_post",
        **overrides,
    }
    return user.post(f"/brands/{brand['id']}/generate", json=body)


def _history(user, brand):
    response = user.get(f"/brands/{brand['id']}/generations")
    assert response.status_code == 200
    return response.json()["items"]


def _stored_image(supabase, image_url):
    content = supabase.storage.files[image_url.removeprefix(PUBLIC_URL)]
    return Image.open(io.BytesIO(content))


def _has_logo_stamp(supabase, image_url):
    """Whether the bottom-right corner, white from the Provider, shows the red logo."""
    image = _stored_image(supabase, image_url).convert("RGB")
    red, green, blue = image.getpixel((image.width - 60, image.height - 60))
    return red > 200 and green < 150 and blue < 150


def _assert_failed_in_history(user, brand, code, message):
    [item] = _history(user, brand)
    detail = user.get(f"/brands/{brand['id']}/generations/{item['id']}").json()
    assert detail["status"] == "failed"
    assert (detail["error_code"], detail["error_message"]) == (code, message)
    assert detail["image_url"] is None
    assert detail["download_filename"] is None
    assert detail["completed_at"] is not None


@pytest.mark.parametrize(
    ("provider", "model", "request_id"),
    [
        ("openai", "gpt-image-2.6-flare", "req_openai_1"),
        ("gemini", "gemini-3-pro-image", "resp_gemini_1"),
    ],
)
def test_successful_generation(
    alice, brand, supabase, providers, provider, model, request_id
):
    response = _generate(
        alice, brand, provider=provider, platform_preset="instagram_story"
    )

    assert response.status_code == 200
    generation = response.json()
    completed_at = datetime.fromisoformat(generation["completed_at"])
    assert abs(datetime.now(timezone.utc) - completed_at) < timedelta(minutes=1)
    assert generation == {
        "id": generation["id"],
        "prompt": "A cup of coffee",
        "provider": provider,
        "model": model,
        "platform_preset": "instagram_story",
        "width": 1080,
        "height": 1920,
        "logo_mode": "none",
        "status": "succeeded",
        "image_url": (
            f"{PUBLIC_URL}brands/{brand['id']}/generations/{generation['id']}.png"
        ),
        "download_filename": f"acme-instagram_story-{completed_at:%Y%m%d-%H%M%S}.png",
        "error_code": None,
        "error_message": None,
        "created_at": generation["created_at"],
        "completed_at": generation["completed_at"],
    }

    image = _stored_image(supabase, generation["image_url"])
    assert (image.format, image.size) == ("PNG", (1080, 1920))

    [request] = providers.requests
    assert (request.provider, request.api_key) == (provider, f"{provider}-key")

    [item] = _history(alice, brand)
    assert (item["id"], item["status"]) == (generation["id"], "succeeded")
    detail = alice.get(f"/brands/{brand['id']}/generations/{generation['id']}").json()
    assert detail == {
        **generation,
        "provider_request_id": request_id,
        "source": "web",
        "agent_name": None,
    }


def test_openai_is_asked_for_the_nearest_size_it_supports(alice, brand, providers):
    _generate(alice, brand, platform_preset="instagram_story")

    [request] = providers.requests
    assert request.body["model"] == "gpt-image-2.6-flare"
    assert request.body["size"] == "1024x1536"
    assert request.body["n"] == 1


def test_gemini_is_asked_for_the_aspect_ratio(alice, brand, providers):
    _generate(alice, brand, provider="gemini", platform_preset="instagram_story")

    [request] = providers.requests
    image_config = request.body["generationConfig"]["imageConfig"]
    assert image_config["aspectRatio"] == "9:16"


def test_generating_records_when_the_key_was_used(alice, brand, supabase):
    _generate(alice, brand, provider="gemini")

    last_used = {k["provider"]: k["last_used_at"] for k in supabase.rows["provider_keys"]}
    assert last_used["gemini"] is not None
    assert last_used["openai"] is None


@pytest.mark.usefixtures("logo")
@pytest.mark.parametrize(
    ("logo_mode", "requested_in_prompt", "stamped"),
    [
        ("none", False, False),
        ("prompt", True, False),
        ("watermark", False, True),
        ("both", True, True),
    ],
)
def test_logo_modes(
    alice, brand, supabase, providers, logo_mode, requested_in_prompt, stamped
):
    response = _generate(alice, brand, logo_mode=logo_mode)

    assert response.status_code == 200
    assert response.json()["logo_mode"] == logo_mode
    [request] = providers.requests
    assert ("=== LOGO ===" in request.prompt) == requested_in_prompt
    assert _has_logo_stamp(supabase, response.json()["image_url"]) == stamped


@pytest.mark.parametrize("logo_mode", ["watermark", "both"])
def test_stamping_a_missing_logo_is_refused(alice, brand, providers, logo_mode):
    response = _generate(alice, brand, logo_mode=logo_mode)

    assert_error(response, *LOGO_REQUIRED)
    assert providers.requests == []
    assert _history(alice, brand) == []


def test_requesting_a_missing_logo_in_the_prompt_is_ignored(alice, brand, providers):
    response = _generate(alice, brand, logo_mode="prompt")

    assert response.status_code == 200
    [request] = providers.requests
    assert "=== LOGO ===" not in request.prompt


@both_providers
def test_no_active_key_is_refused(alice, supabase, providers, provider):
    brand = alice.post("/brands", json={"name": "Acme"}).json()
    other_provider = "gemini" if provider == "openai" else "openai"
    _add_key(supabase, brand, provider, is_active=False)
    _add_key(supabase, brand, other_provider)

    response = _generate(alice, brand, provider=provider)

    assert_error(
        response,
        400,
        "NO_ACTIVE_KEY",
        f"No active {provider} key for this brand. "
        "Add or activate a key on the Keys page.",
    )
    assert providers.requests == []
    assert supabase.rows["generations"] == []


def test_missing_logo_is_reported_before_missing_key(alice):
    brand = alice.post("/brands", json={"name": "Acme"}).json()

    assert_error(_generate(alice, brand, logo_mode="both"), *LOGO_REQUIRED)


def test_key_missing_from_the_vault_fails_the_generation(
    alice, brand, supabase, providers
):
    supabase.secrets.clear()

    response = _generate(alice, brand)

    message = "Your provider key was rejected. Please check your keys."
    assert_error(response, 502, "INVALID_KEY", message)
    assert providers.requests == []
    _assert_failed_in_history(alice, brand, "INVALID_KEY", message)


@pytest.mark.parametrize(
    "overrides",
    [
        {"prompt": "  hi  "},
        {"prompt": "x" * 4001},
        {"provider": "midjourney"},
        {"platform_preset": "billboard"},
        {"logo_mode": "hologram"},
    ],
    ids=["short prompt", "long prompt", "provider", "preset", "logo mode"],
)
def test_invalid_request_is_refused(alice, brand, supabase, providers, overrides):
    response = _generate(alice, brand, **overrides)

    assert_error(response, 400, "VALIDATION_ERROR", "Invalid request payload")
    assert providers.requests == []
    assert supabase.rows["generations"] == []


@both_providers
def test_complete_brand_kit_is_applied(alice, brand, providers, provider):
    alice.put(f"/brands/{brand['id']}/kit", json={"answers": COMPLETE_KIT})

    _generate(alice, brand, provider=provider)

    [request] = providers.requests
    assert KIT_IN_PROMPT in request.prompt
    assert request.prompt.endswith("=== IMAGE REQUEST ===\nA cup of coffee")


def test_incomplete_brand_kit_is_not_applied(alice, brand, providers):
    incomplete = {**COMPLETE_KIT, "audience": None}
    alice.put(f"/brands/{brand['id']}/kit", json={"answers": incomplete})

    response = _generate(alice, brand)

    assert response.status_code == 200
    [request] = providers.requests
    assert "=== BRAND IDENTITY ===" not in request.prompt
    assert "Wake up well" not in request.prompt


@both_providers
def test_provider_error_fails_the_generation(alice, brand, supabase, providers, provider):
    providers.fail_with(429, {"error": {"code": 429, "message": "Slow down"}})

    response = _generate(alice, brand, provider=provider)

    message = (
        "The provider is currently rate-limiting your account. "
        "Please try again in a moment."
    )
    assert_error(response, 502, "RATE_LIMITED", message)
    _assert_failed_in_history(alice, brand, "RATE_LIMITED", message)
    assert supabase.storage.files == {}


@both_providers
def test_provider_returning_no_image_fails_the_generation(
    alice, brand, providers, provider
):
    providers.return_no_image()

    response = _generate(alice, brand, provider=provider)

    message = "The provider returned no image. Please try again."
    assert_error(response, 502, "EMPTY_RESPONSE", message)
    _assert_failed_in_history(alice, brand, "EMPTY_RESPONSE", message)


@both_providers
def test_unreachable_provider_fails_the_generation(alice, brand, providers, provider):
    providers.fail_to_connect()

    response = _generate(alice, brand, provider=provider)

    message = "Could not reach the provider. Please check your connection and try again."
    assert_error(response, 502, "NETWORK", message)
    _assert_failed_in_history(alice, brand, "NETWORK", message)


@both_providers
def test_silent_provider_times_out(alice, brand, providers, provider):
    providers.stop_sending()

    response = _generate(alice, brand, provider=provider)

    assert_error(response, *TIMEOUT)
    _assert_failed_in_history(alice, brand, *TIMEOUT[1:])


@both_providers
def test_slow_provider_is_given_up_on_after_two_minutes(
    alice, brand, providers, monkeypatch, provider
):
    real_wait_for = asyncio.wait_for
    timeouts = []

    def wait_for_a_moment(awaitable, timeout):
        timeouts.append(timeout)
        return real_wait_for(awaitable, 0.05)

    monkeypatch.setattr(asyncio, "wait_for", wait_for_a_moment)
    providers.take(seconds=0.5)

    response = _generate(alice, brand, provider=provider)

    assert timeouts == [120]
    assert_error(response, *TIMEOUT)
    _assert_failed_in_history(alice, brand, *TIMEOUT[1:])


def test_failure_before_the_provider_is_asked_hides_the_details(
    alice, brand, supabase, providers, monkeypatch
):
    run_function = supabase.rpc

    def break_vault(function, params):
        if function == "read_vault_secret":
            raise RuntimeError("secret detail")
        return run_function(function, params)

    monkeypatch.setattr(supabase, "rpc", break_vault)

    response = _generate(alice, brand)

    assert_error(
        response, 500, "INTERNAL_ERROR", "Something went wrong. Please try again."
    )
    _assert_failed_in_history(alice, brand, "INTERNAL_ERROR", "Internal error")
    assert providers.requests == []


@pytest.mark.usefixtures("logo")
@pytest.mark.parametrize("logo_mode", ["watermark", "both"])
def test_a_logo_whose_file_is_gone_fails_before_the_provider_is_asked(
    alice, brand, supabase, providers, logo_mode
):
    supabase.storage.files.clear()

    response = _generate(alice, brand, logo_mode=logo_mode)

    assert_error(response, *LOGO_REQUIRED)
    _assert_failed_in_history(alice, brand, *LOGO_REQUIRED[1:])
    assert providers.requests == []


@pytest.mark.usefixtures("logo")
@pytest.mark.parametrize("kept", [0, 60], ids=["not an image", "cut short"])
def test_a_logo_that_cannot_be_read_fails_before_the_provider_is_asked(
    alice, brand, supabase, providers, kept
):
    [path] = supabase.storage.files
    supabase.storage.files[path] = supabase.storage.files[path][:kept] or b"nonsense"

    response = _generate(alice, brand, logo_mode="watermark")

    unreadable = (
        "LOGO_UNREADABLE",
        "This brand's logo file can't be read. "
        "Please upload the logo again on the Settings page.",
    )
    assert_error(response, 400, *unreadable)
    _assert_failed_in_history(alice, brand, *unreadable)
    assert providers.requests == []


@pytest.mark.usefixtures("logo")
def test_a_logo_deleted_while_the_provider_works_is_still_stamped(
    alice, brand, supabase, providers
):
    providers.meanwhile(lambda: alice.delete(f"/brands/{brand['id']}/logo"))

    response = _generate(alice, brand, logo_mode="watermark")

    assert response.status_code == 200
    assert _has_logo_stamp(supabase, response.json()["image_url"])


@pytest.fixture
def lose(alice, brand, supabase):
    """Return a function that lets 5 minutes pass and opens History."""

    def _lose():
        supabase.pass_time(minutes=5)
        [item] = _history(alice, brand)
        assert item["status"] == "failed"

    return _lose


def _assert_lost(user, brand):
    [item] = _history(user, brand)
    detail = user.get(f"/brands/{brand['id']}/generations/{item['id']}").json()
    assert (detail["status"], detail["error_code"]) == ("failed", "LOST")
    assert "You may have been charged" in detail["error_message"]
    assert detail["image_url"] is None


@both_providers
def test_success_after_being_marked_failed_changes_nothing(
    alice, brand, supabase, providers, lose, provider
):
    providers.meanwhile(lose)

    response = _generate(alice, brand, provider=provider)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LOST"
    assert "You may have been charged" in response.json()["error"]["message"]
    _assert_lost(alice, brand)
    assert supabase.storage.files == {}


def test_failure_after_being_marked_failed_changes_nothing(
    alice, brand, providers, lose
):
    providers.meanwhile(lose)
    providers.fail_with(500, {"error": {"message": "Down"}})

    assert _generate(alice, brand).status_code == 502

    _assert_lost(alice, brand)


def _delete_generation(alice, brand, supabase):
    [row] = supabase.rows["generations"]
    url = f"/brands/{brand['id']}/generations/{row['id']}"
    assert alice.delete(url).status_code == 204


def _delete_brand(alice, brand, _supabase):
    response = alice.request(
        "DELETE", f"/brands/{brand['id']}", json={"confirm_name": brand["name"]}
    )
    assert response.status_code == 204


both_deletions = pytest.mark.parametrize("delete", [_delete_generation, _delete_brand])


@both_deletions
@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
def test_outcome_after_a_deletion_leaves_nothing_behind(
    alice, brand, supabase, providers, delete, fails
):
    providers.meanwhile(lambda: delete(alice, brand, supabase))
    if fails:
        providers.fail_with(500, {"error": {"message": "Down"}})

    response = _generate(alice, brand)

    assert response.status_code == (502 if fails else 404)
    assert supabase.rows["generations"] == []
    assert supabase.storage.files == {}


@both_deletions
def test_deletion_between_storing_the_image_and_the_outcome_leaves_nothing_behind(
    alice, brand, supabase, delete
):
    supabase.storage.after_upload = lambda: delete(alice, brand, supabase)

    response = _generate(alice, brand)

    assert_error(response, 404, "GENERATION_NOT_FOUND", "Generation not found")
    assert supabase.rows["generations"] == []
    assert supabase.storage.files == {}


@both_deletions
def test_success_during_a_deletion_leaves_nothing_behind(
    alice, brand, supabase, providers, delete
):
    def finish():
        [row] = supabase.rows["generations"]
        path = f"brands/{brand['id']}/generations/{row['id']}.png"
        supabase.storage.files[path] = b"png"
        row.update(status="succeeded", image_path=path)

    supabase.before_delete = finish
    providers.meanwhile(lambda: delete(alice, brand, supabase))
    providers.fail_with(500, {"error": {"message": "Down"}})

    _generate(alice, brand)

    assert supabase.rows["generations"] == []
    assert supabase.storage.files == {}


def test_deleting_a_brand_with_very_many_generations_leaves_no_image(
    alice, brand, supabase
):
    for number in range(2100):
        failed = number % 2 == 0
        row = supabase.insert_row(
            "generations",
            {"brand_id": brand["id"], "status": "failed" if failed else "succeeded"},
        )
        path = f"brands/{brand['id']}/generations/{row['id']}.png"
        supabase.storage.files[path] = b"png"
        row["image_path"] = None if failed else path

    _delete_brand(alice, brand, supabase)

    assert supabase.storage.files == {}


def test_upload_that_breaks_after_storing_the_image_leaves_no_image(
    alice, brand, supabase
):
    def break_connection():
        raise ConnectionError

    supabase.storage.after_upload = break_connection

    assert_error(_generate(alice, brand), *CRASH_AFTER_THE_PROVIDER)

    _assert_failed_in_history(alice, brand, *CRASH_AFTER_THE_PROVIDER[1:])
    assert supabase.storage.files == {}


@pytest.fixture
def break_storing_the_outcome(supabase, monkeypatch):
    """Neither a success nor a failure can be stored, but Generations can be read."""
    update_row = supabase.update_row

    def update_unless_ending(table, row, values):
        if values.get("status") in ("succeeded", "failed") and (
            values.get("error_code") != "LOST"
        ):
            raise RuntimeError("database is down")
        return update_row(table, row, values)

    monkeypatch.setattr(supabase, "update_row", update_unless_ending)


@pytest.mark.usefixtures("break_storing_the_outcome")
def test_an_outcome_that_cannot_be_stored_leaves_no_image(alice, brand, supabase):
    with pytest.raises(RuntimeError):  # the test client's view of a plain 500
        _generate(alice, brand)

    assert supabase.storage.files == {}


@both_deletions
@pytest.mark.usefixtures("break_storing_the_outcome")
def test_deleting_a_failed_generation_removes_an_image_left_behind(
    alice, brand, supabase, lose, delete
):
    """As when the backend stops between storing the image and storing the outcome."""
    supabase.storage.after_upload = lambda: setattr(
        supabase.storage, "remove_error", ConnectionError()
    )
    with pytest.raises(RuntimeError):
        _generate(alice, brand)
    supabase.storage.remove_error = None
    assert len(supabase.storage.files) == 1
    lose()

    delete(alice, brand, supabase)

    assert supabase.storage.files == {}


@both_providers
def test_provider_is_asked_only_once_when_it_is_unavailable(
    alice, brand, providers, provider
):
    providers.fail_with(503, {"error": {"code": 503, "message": "Overloaded"}})

    assert _generate(alice, brand, provider=provider).status_code == 502

    assert len(providers.requests) == 1
