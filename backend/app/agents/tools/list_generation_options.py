from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from app.agents.context import current_connection
from app.agents.tooling import (
    AgentToolError,
    SpendingNotAllowedError,
    agent_tool,
    as_tool_error,
)
from app.models.generation import LogoModeEnum, PlatformPresetEnum, ProviderEnum
from app.services import generations
from app.services.kit_summary import KitStatusEnum
from app.services.presets import PLATFORM_PRESETS

_LOGO_MODE_DESCRIPTIONS = {
    LogoModeEnum.none: "The logo isn't used.",
    LogoModeEnum.prompt: (
        "The Provider is asked to draw the logo. Has no effect if the Brand has no logo."
    ),
    LogoModeEnum.watermark: "The logo is stamped on the finished image.",
    LogoModeEnum.both: "The logo is requested in the prompt and stamped on afterwards.",
}


class ProviderOption(BaseModel):
    id: ProviderEnum
    # Whether the Brand has an active Provider Key for it.
    available: bool


class PlatformPresetOption(BaseModel):
    id: PlatformPresetEnum
    name: str
    width: int
    height: int


class LogoModeOption(BaseModel):
    id: LogoModeEnum
    description: str
    available: bool


class BrandKitUse(BaseModel):
    status: KitStatusEnum
    used: bool
    note: str | None


class Block(BaseModel):
    code: str
    message: str
    fix_url: str | None


class GenerationOptionList(BaseModel):
    ready_to_generate: bool
    providers: list[ProviderOption]
    platform_presets: list[PlatformPresetOption]
    logo_modes: list[LogoModeOption]
    brand_kit: BrandKitUse
    blocks: list[Block]


def register(server: MCPServer) -> None:
    @agent_tool(server, ToolAnnotations(read_only_hint=True))
    def list_generation_options(brand_id: UUID) -> GenerationOptionList:
        """Show what a Brand can generate now, and what is blocking the rest.

        ready_to_generate is true once you may generate images and at least one Provider is
        available. Each entry in blocks rules something out and links to the page where
        the user can fix it. brand_kit says whether the Brand Kit is applied to images.
        """
        connection = current_connection()
        options = generations.get_generation_options(brand_id, connection.user_id)

        blocks: list[AgentToolError] = []
        if not connection.can_generate:
            blocks.append(SpendingNotAllowedError())
        blocks += [as_tool_error(refusal, brand_id) for refusal in options.refusals]

        return GenerationOptionList(
            ready_to_generate=connection.can_generate and bool(options.providers),
            providers=[
                ProviderOption(id=provider, available=provider in options.providers)
                for provider in ProviderEnum
            ],
            platform_presets=[
                PlatformPresetOption(id=preset, name=name, width=width, height=height)
                for preset, (width, height, name) in PLATFORM_PRESETS.items()
            ],
            logo_modes=[
                LogoModeOption(
                    id=mode,
                    description=_LOGO_MODE_DESCRIPTIONS[mode],
                    available=mode in options.logo_modes,
                )
                for mode in LogoModeEnum
            ],
            brand_kit=_brand_kit_use(options.kit_status),
            blocks=[
                Block(code=b.code, message=b.message, fix_url=b.fix_url) for b in blocks
            ],
        )


def _brand_kit_use(status: KitStatusEnum) -> BrandKitUse:
    used = status is KitStatusEnum.complete
    note = None
    if not used:
        note = (
            "The Brand Kit isn't used in images because it is incomplete. "
            "It needs at least a tone, an audience and one color (see update_brand_kit)."
        )
    return BrandKitUse(status=status, used=used, note=note)
