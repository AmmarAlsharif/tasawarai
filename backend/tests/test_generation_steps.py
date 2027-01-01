"""The Generation steps, each called on its own and outside a web request."""

from uuid import UUID

import pytest

from app.models.generation import GenerateRequest
from app.services.errors import ProviderFailedError
from app.services.generations import (
    check_generation,
    create_generation,
    run_generation,
)

REQUEST = GenerateRequest(
    prompt="A cup of coffee", provider="openai", platform_preset="instagram_post"
)


@pytest.fixture
def alice(sign_in):
    return sign_in("alice")


@pytest.fixture
def brand(alice, supabase):
    brand = alice.post("/brands", json={"name": "Acme"}).json()
    supabase.secrets["secret-id"] = "openai-key"
    supabase.insert_row(
        "provider_keys",
        {"brand_id": brand["id"], "provider": "openai", "vault_secret_id": "secret-id"},
    )
    return brand


@pytest.fixture
def alice_id(brand, supabase):
    [row] = supabase.rows["brands"]
    return row["owner_user_id"]


def _statuses(supabase):
    return [row["status"] for row in supabase.rows["generations"]]


@pytest.mark.asyncio
async def test_each_step_does_only_its_own_part(
    alice, alice_id, brand, supabase, providers
):
    checked = check_generation(UUID(brand["id"]), alice_id, REQUEST)
    assert _statuses(supabase) == []

    generation_id = create_generation(checked)
    assert _statuses(supabase) == ["pending"]
    assert providers.requests == []

    generation = await run_generation(checked, generation_id)
    assert len(providers.requests) == 1
    assert (generation.id, generation.status) == (str(generation_id), "succeeded")
    [item] = alice.get(f"/brands/{brand['id']}/generations").json()["items"]
    assert (item["id"], item["status"]) == (str(generation_id), "succeeded")


@pytest.mark.asyncio
async def test_running_reports_a_provider_failure(alice_id, brand, supabase, providers):
    providers.fail_with(500, {"error": {"message": "Down"}})
    checked = check_generation(UUID(brand["id"]), alice_id, REQUEST)
    generation_id = create_generation(checked)

    with pytest.raises(ProviderFailedError) as failure:
        await run_generation(checked, generation_id)

    assert failure.value.code == "PROVIDER_SERVER_ERROR"
    assert _statuses(supabase) == ["failed"]


@pytest.mark.asyncio
async def test_generation_marked_failed_before_it_ran_never_reaches_the_provider(
    alice, alice_id, brand, supabase, providers
):
    checked = check_generation(UUID(brand["id"]), alice_id, REQUEST)
    generation_id = create_generation(checked)
    supabase.pass_time(minutes=5)
    alice.get(f"/brands/{brand['id']}/generations")

    with pytest.raises(ProviderFailedError) as failure:
        await run_generation(checked, generation_id)

    assert failure.value.code == "LOST"
    assert providers.requests == []
    assert _statuses(supabase) == ["failed"]
