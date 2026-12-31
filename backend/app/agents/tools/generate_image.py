from datetime import timezone
from typing import Annotated
from uuid import UUID

from anyio import from_thread
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import StringConstraints

from app.agents.context import current_connection
from app.agents.generation_result import AgentGenerationResponse, for_agent
from app.agents.links import account_url
from app.agents.tooling import AgentToolError, SpendingNotAllowedError, agent_tool
from app.config import settings
from app.models.agent_connection import AgentConnection
from app.models.generation import (
    GenerateRequest,
    GenerationPrompt,
    LogoModeEnum,
    PlatformPresetEnum,
    ProviderEnum,
)
from app.services import generations
from app.services.brands import get_owned_brand
from app.services.errors import BrandNotFoundError

RequestId = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


def register(server: MCPServer) -> None:
    @agent_tool(
        server,
        ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    def generate_image(
        brand_id: UUID,
        prompt: GenerationPrompt,
        provider: ProviderEnum,
        platform_preset: PlatformPresetEnum,
        request_id: RequestId,
        logo_mode: LogoModeEnum = LogoModeEnum.none,
    ) -> AgentGenerationResponse:
        """Start making an image for a Brand. This costs the user money.

        Returns at once, before the image is ready: pass the id to get_generation until
        the status is succeeded or failed. list_generation_options shows what the Brand
        can use. A complete Brand Kit is added to your prompt by itself.

        Choose a new request_id (up to 200 characters, such as a UUID) for every image
        you want. If you can't tell whether a call went through, repeat it with the same
        request_id and details: you get the original Generation and nothing is charged
        twice. That holds only while the original exists: once the user deletes it, its
        request_id starts a new Generation, which is charged.

        All the user's agents together may have only a few unfinished Generations at
        once, and start a limited number per 24 hours, failed ones included. A refusal
        says when to try again.
        """
        connection = current_connection()
        request = GenerateRequest(
            prompt=prompt,
            provider=provider,
            platform_preset=platform_preset,
            logo_mode=logo_mode,
        )
        brand = get_owned_brand(brand_id, connection.user_id)
        # Before anything can be refused: a repeat gets its Generation even if a new
        # request couldn't start now.
        row = generations.find_agent_generation(connection.user_id, request_id)
        if row is None:
            row = _start(brand_id, connection, request, request_id)
        if not generations.is_same_request(row, brand_id, request):
            raise AgentToolError(
                "REQUEST_ID_REUSED",
                "This request_id was already used with different details. Use a new "
                "one for a new image, or repeat the original details to get that "
                "Generation.",
            )
        return for_agent(generations.build_response(row, brand["name"]), brand_id)


def _start(
    brand_id: UUID, connection: AgentConnection, request: GenerateRequest, request_id: str
) -> dict:
    """Create the Generation and set it going, or refuse.

    Returns the row that has this request identifier, which another request may have
    created at the same moment.
    """
    if not connection.can_generate:
        raise SpendingNotAllowedError
    checked = generations.check_generation(brand_id, connection.user_id, request)
    start = generations.create_agent_generation(checked, connection, request_id)
    match start.outcome:
        case "created":
            # Handed over from this worker thread, which runs to its end even if the
            # Agent hangs up. Only if the database's answer above got lost is there a
            # Generation that never runs. It ends as lost (see ADR 0002).
            from_thread.run_sync(
                generations.run_in_background, checked, UUID(start.row["id"])
            )
            return start.row
        case "existing":
            return start.row
        case "no_spending_permission":
            raise SpendingNotAllowedError
        case "disconnected":
            raise AgentToolError(
                "AGENT_DISCONNECTED",
                "The user disconnected this agent. Only they can allow it again, on "
                "the Account page.",
                fix_url=account_url(),
            )
        case "brand_not_found":
            raise BrandNotFoundError
        case "daily_limit":
            raise AgentToolError(
                "DAILY_LIMIT_REACHED",
                "The user's agents may start at most "
                f"{settings.AGENT_MAX_DAILY_GENERATIONS} Generations per 24 hours, "
                f"failed ones included. Try again {_describe_wait(start)}.",
                retryable=True,
            )
        case "unfinished_limit":
            raise AgentToolError(
                "UNFINISHED_LIMIT_REACHED",
                "The user's agents may have at most "
                f"{settings.AGENT_MAX_UNFINISHED_GENERATIONS} unfinished Generations "
                "at once. Try again when one of them finishes, at the latest "
                f"{_describe_wait(start)}.",
                retryable=True,
            )
        case outcome:
            raise RuntimeError(f"Unknown outcome: {outcome}")


def _describe_wait(start: generations.AgentGenerationStart) -> str:
    """When to try again, also as a duration for Agents that don't know the time."""
    retry_at = start.retry_at.astimezone(timezone.utc)
    return f"in {start.retry_in_seconds} seconds ({retry_at:%Y-%m-%d %H:%M:%S} UTC)"
