"""How Agents see a Generation: as the web app does, plus what to do if it failed."""

from uuid import UUID

from app.agents.links import brand_fix_url
from app.models.generation import GenerationResponse, GenerationStatusEnum

# Failures that can go away by themselves. The others last until something is changed.
_PASSING_FAILURES = {
    "RATE_LIMITED",
    "TIMEOUT",
    "NETWORK",
    "EMPTY_RESPONSE",
    "PROVIDER_SERVER_ERROR",
    "LOST",
    "INTERNAL_ERROR",
}


class AgentGenerationResponse(GenerationResponse):
    # Both are null unless the Generation failed.
    retryable: bool | None = None
    fix_url: str | None = None


def for_agent(generation: GenerationResponse, brand_id: UUID) -> AgentGenerationResponse:
    shown = AgentGenerationResponse(**generation.model_dump())
    if generation.status is GenerationStatusEnum.failed:
        shown.retryable = generation.error_code in _PASSING_FAILURES
        shown.fix_url = brand_fix_url(generation.error_code, brand_id)
    return shown
