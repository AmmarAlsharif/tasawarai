from typing import Any, Literal
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.agents.context import current_connection
from app.agents.tooling import AgentToolError, agent_tool
from app.models.brand import BrandName, BrandResponse
from app.models.kit import KitAnswers, KitResponse
from app.services import brands, kits


class BrandWithKit(BaseModel):
    brand: BrandResponse
    brand_kit: KitResponse


KitAnswerName = Literal["tagline", "tone", "audience", "colors", "avoid_words"]


class KitChanges(KitAnswers):
    """New answers for a Brand Kit. Those left out, or null, stay as they are."""

    # Some Agents fill in every optional field with null or an empty value, so neither
    # may clear an answer.

    model_config = ConfigDict(extra="forbid")

    colors: list[str] | None = None

    @model_validator(mode="before")
    @classmethod
    def _ignore_nulls(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        return {name: value for name, value in data.items() if value is not None}

    @field_validator("*", mode="before")
    @classmethod
    def _refuse_empty(cls, value: Any) -> Any:
        if value == [] or (isinstance(value, str) and not value.strip()):
            raise ValueError("Can't be empty. To clear an answer, name it in `clear`")
        return value


class KitUpdate(BaseModel):
    previous_answers: KitAnswers
    brand_kit: KitResponse


def register(server: MCPServer) -> None:
    @agent_tool(server, ToolAnnotations(read_only_hint=True))
    def get_brand(brand_id: UUID) -> BrandWithKit:
        """Read a Brand and its Brand Kit: how the Brand looks and speaks.

        The Brand Kit's status is "complete" once it has a tone, an audience and at
        least one color.
        """
        user_id = current_connection().user_id
        return BrandWithKit(
            brand=brands.get_brand(brand_id, user_id),
            brand_kit=kits.get_kit(brand_id, user_id),
        )

    @agent_tool(server, ToolAnnotations(read_only_hint=False, destructive_hint=False))
    def create_brand(name: BrandName) -> BrandResponse:
        """Create a Brand for the user, with an empty Brand Kit.

        The name must have 2 to 120 characters and differ from the user's other Brands,
        ignoring upper and lower case.
        """
        return brands.create_brand(current_connection().user_id, name)

    @agent_tool(server, ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def rename_brand(brand_id: UUID, name: BrandName) -> BrandResponse:
        """Rename a Brand. The rules for the name are the same as in create_brand."""
        return brands.rename_brand(brand_id, current_connection().user_id, name)

    @agent_tool(server, ToolAnnotations(read_only_hint=False, idempotent_hint=True))
    def update_brand_kit(
        brand_id: UUID,
        changes: KitChanges | None = None,
        clear: list[KitAnswerName] | None = None,
    ) -> KitUpdate:
        """Change some answers in a Brand Kit and leave the others as they are.

        Put new answers in `changes`: tagline (up to 160 characters), tone, audience
        (2 to 500 characters), colors (1 to 3, like "#1A2B3C", replacing the current
        ones) and avoid_words (up to 500 characters). To empty an answer, name it in
        `clear`; do that only when the user wants it gone.

        Returns the answers from before the change as well as the new Brand Kit. To undo
        a change, send the previous answers back, and `clear` those that were empty.
        """
        new_answers = changes.model_dump(exclude_unset=True) if changes else {}
        cleared = {name: [] if name == "colors" else None for name in clear or []}
        if both := new_answers.keys() & cleared.keys():
            raise AgentToolError(
                "VALIDATION_ERROR",
                f"In both `changes` and `clear`: {', '.join(sorted(both))}",
            )
        if not new_answers and not cleared:
            raise AgentToolError(
                "VALIDATION_ERROR",
                "Nothing to change. Put new answers in `changes`, or name the answers "
                "to empty in `clear`.",
            )
        before, after = kits.update_kit(
            brand_id, current_connection().user_id, {**new_answers, **cleared}
        )
        return KitUpdate(previous_answers=before.answers, brand_kit=after)
