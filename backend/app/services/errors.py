class ServiceError(Exception):
    """A request the shared rules refuse, whoever is asking.

    ``code`` and ``message`` are safe to show. How to deliver them (an HTTP
    status, a tool error) is up to the caller.
    """

    code: str
    message: str

    def __init__(self) -> None:
        super().__init__(self.message)


class BrandNotFoundError(ServiceError):
    """The Brand doesn't exist or belongs to someone else; callers can't tell which."""

    code = "BRAND_NOT_FOUND"
    message = "Brand not found"


class DuplicateBrandNameError(ServiceError):
    code = "DUPLICATE_BRAND_NAME"
    message = "A brand with this name already exists"
