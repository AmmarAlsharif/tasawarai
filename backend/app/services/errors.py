class ServiceError(Exception):
    """A request the shared rules refuse, whoever is asking.

    ``code`` and ``message`` are safe to show. How to deliver them (an HTTP
    status, a tool error) is up to the caller. ``retryable`` says whether the same
    request can succeed later without anyone fixing something.
    """

    code: str
    message: str
    retryable: bool = False

    def __init__(self) -> None:
        super().__init__(self.message)


class AgentAccessOffError(ServiceError):
    """The operator hasn't turned on Agent access (MCP_ENABLED)."""

    code = "AGENT_ACCESS_OFF"
    message = "Connecting agents is not available"


class AgentConnectionNotFoundError(ServiceError):
    """It doesn't exist or belongs to someone else; callers can't tell which."""

    code = "AGENT_CONNECTION_NOT_FOUND"
    message = "Agent not found"


class AgentDisconnectedError(ServiceError):
    """The User disconnected this Agent, and only they can allow it again."""

    code = "AGENT_DISCONNECTED"
    message = "This agent is disconnected. Allow it again first."


class BrandKitBusyError(ServiceError):
    """Others kept saving the Brand Kit while it was being updated."""

    code = "BRAND_KIT_BUSY"
    message = "This Brand Kit is being changed by someone else, so nothing was saved. Try again."
    retryable = True


class BrandNotFoundError(ServiceError):
    """The Brand doesn't exist or belongs to someone else; callers can't tell which."""

    code = "BRAND_NOT_FOUND"
    message = "Brand not found"


class DuplicateBrandNameError(ServiceError):
    code = "DUPLICATE_BRAND_NAME"
    message = "A brand with this name already exists"


class LogoRequiredError(ServiceError):
    code = "LOGO_REQUIRED"
    message = (
        "This logo mode requires an uploaded brand logo. "
        "Please upload a logo on the Settings page."
    )


class LogoUnreadableError(ServiceError):
    """The logo's file exists but isn't an image we can open."""

    code = "LOGO_UNREADABLE"
    message = (
        "This brand's logo file can't be read. "
        "Please upload the logo again on the Settings page."
    )


class NoActiveKeyError(ServiceError):
    code = "NO_ACTIVE_KEY"

    def __init__(self, provider: str) -> None:
        self.message = (
            f"No active {provider} key for this brand. "
            "Add or activate a key on the Keys page."
        )
        super().__init__()


class ProviderFailedError(ServiceError):
    """The Provider refused, failed or took too long. ``code`` says which."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__()


class GenerationCrashedError(ServiceError):
    """Something on our side broke while running a Generation."""

    code = "INTERNAL_ERROR"
    message = "Something went wrong. Please try again."

    def __init__(self, provider_was_asked: bool = False) -> None:
        if provider_was_asked:
            self.message = (
                "Something went wrong on our side. "
                "You may have been charged by the provider."
            )
        super().__init__()


class GenerationNotFoundError(ServiceError):
    code = "GENERATION_NOT_FOUND"
    message = "Generation not found"


class InvalidHistoryQueryError(ServiceError):
    code = "VALIDATION_ERROR"

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__()
