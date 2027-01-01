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

# The Provider was asked, or may have been, and didn't clearly refuse. By code because
# error_message is written for people, and older Generations keep their old text.
_MAYBE_CHARGED_FAILURES = _PASSING_FAILURES - {"RATE_LIMITED"}


class AgentGenerationResponse(GenerationResponse):
    # All three are null unless the Generation failed.
    retryable: bool | None = None
    may_have_been_charged: bool | None = None
    fix_url: str | None = None


def for_agent(generation: GenerationResponse, brand_id: UUID) -> AgentGenerationResponse:
    shown = AgentGenerationResponse(**generation.model_dump())
    if generation.status is GenerationStatusEnum.failed:
        shown.retryable = generation.error_code in _PASSING_FAILURES
        shown.may_have_been_charged = generation.error_code in _MAYBE_CHARGED_FAILURES
        shown.fix_url = brand_fix_url(generation.error_code, brand_id)
    return shown
