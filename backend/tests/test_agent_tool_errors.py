"""How a tool's refusal reaches the Agent, whatever the tool."""

from uuid import UUID

import pytest
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from app.agents import server as server_module
from app.agents.tooling import AgentToolError, agent_tool
from app.services.errors import (
    BrandNotFoundError,
    DuplicateBrandNameError,
    LogoRequiredError,
    NoActiveKeyError,
)

BRAND_ID = "11111111-1111-4111-8111-111111111111"
READ = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False)


class Done(BaseModel):
    ok: bool


@pytest.fixture
def agent_calling(monkeypatch, request):
    """Return a function giving an Agent connected to a server whose tools fail as told."""

    def _agent_calling(error, annotations=READ):
        def register(server):
            @agent_tool(server, annotations)
            def blocking(brand_id: UUID) -> Done:
                raise error

            @agent_tool(server, annotations)
            async def on_the_loop(brand_id: UUID) -> Done:
                raise error

        monkeypatch.setattr(server_module, "register_tools", register)
        return request.getfixturevalue("connect_agent")("alice")

    return _agent_calling


@pytest.mark.parametrize("tool", ["blocking", "on_the_loop"])
@pytest.mark.parametrize(
    "error, code, fix_url",
    [
        (BrandNotFoundError(), "BRAND_NOT_FOUND", None),
        (DuplicateBrandNameError(), "DUPLICATE_BRAND_NAME", None),
        (
            LogoRequiredError(),
            "LOGO_REQUIRED",
            f"https://app.example.com/{BRAND_ID}/settings",
        ),
        (
            NoActiveKeyError("openai"),
            "NO_ACTIVE_KEY",
            f"https://app.example.com/{BRAND_ID}/keys",
        ),
    ],
)
def test_a_shared_rules_refusal_links_to_the_page_that_fixes_it(
    agent_calling, tool, error, code, fix_url
):
    reported = agent_calling(error).call_error(tool, brand_id=BRAND_ID)

    assert reported.code == code
    assert reported.message == error.message
    assert reported.retryable is False
    assert reported.fix_url == fix_url


def test_a_tool_can_report_its_own_refusal(agent_calling):
    error = AgentToolError(
        "BUSY", "Try again in a minute.", retryable=True, fix_url="https://x.example/y"
    )

    reported = agent_calling(error).call_error("blocking", brand_id=BRAND_ID)

    assert vars(reported) == {
        "code": "BUSY",
        "message": "Try again in a minute.",
        "retryable": True,
        "fix_url": "https://x.example/y",
    }


@pytest.mark.parametrize("annotations, retryable", [(READ, True), (WRITE, False)])
def test_a_crash_is_logged_and_its_details_kept_from_the_agent(
    agent_calling, caplog, annotations, retryable
):
    agent = agent_calling(RuntimeError("secret detail"), annotations)

    reported = agent.call_error("blocking", brand_id=BRAND_ID)

    assert reported.code == "INTERNAL_ERROR"
    assert "secret detail" not in reported.message
    assert reported.retryable is retryable
    assert "secret detail" in caplog.text
