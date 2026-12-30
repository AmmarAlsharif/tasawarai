from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    SUPABASE_URL: str
    SUPABASE_SECRET_KEY: str
    CLERK_ISSUER: str
    CLERK_AUTHORIZED_PARTIES: str
    STORAGE_BUCKET: str = "brand-assets"
    ADMIN_EMAILS: str = ""
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    CORS_ORIGINS: str = "http://localhost:3001,http://127.0.0.1:3001,http://localhost,http://localhost:3000"
    # Agent access over MCP. MCP_PUBLIC_URL is the exact address Agents connect
    # to. Tokens are issued for it, so changing it makes every User reconnect.
    MCP_ENABLED: bool = False
    MCP_PUBLIC_URL: str = ""
    # Agent Limits: what all of one User's Agents together may do, across all Brands.
    AGENT_MAX_UNFINISHED_GENERATIONS: int = Field(default=3, ge=1)
    AGENT_MAX_DAILY_GENERATIONS: int = Field(default=50, ge=1)  # per rolling 24 hours

    @model_validator(mode="after")
    def _agents_have_an_address(self) -> "Settings":
        if self.MCP_ENABLED:
            parts = urlsplit(self.MCP_PUBLIC_URL)
            origin = f"{parts.scheme}://{parts.netloc}"
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or self.MCP_PUBLIC_URL != f"{origin}/mcp"
            ):
                raise ValueError(
                    "MCP_PUBLIC_URL must be the app's public address followed by /mcp, "
                    "such as https://app.example.com/mcp, when MCP_ENABLED is on"
                )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
