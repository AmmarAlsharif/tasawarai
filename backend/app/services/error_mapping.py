import httpx
from google.genai import errors as genai_errors

try:
    # google-genai uses this httpx fork when it is installed. Its exceptions
    # share httpx's names but not its classes.
    import httpx2
except ImportError:
    httpx2 = None

_HTTP_LIBS = [lib for lib in (httpx, httpx2) if lib is not None]
_TIMEOUT_ERRORS = tuple(lib.TimeoutException for lib in _HTTP_LIBS)
_NETWORK_ERRORS = tuple(
    error
    for lib in _HTTP_LIBS
    for error in (lib.ConnectError, lib.ReadError, lib.WriteError, lib.RemoteProtocolError)
)

ERROR_USER_MESSAGES: dict[str, str] = {
    "INVALID_KEY":           "Your provider key was rejected. Please check your keys.",
    "RATE_LIMITED":          "The provider is currently rate-limiting your account. Please try again in a moment.",
    "BILLING_REQUIRED":      "This model isn't available on your provider's free tier. Turn on billing for your API key's project, then try again.",
    "MODEL_UNAVAILABLE":     "The provider doesn't offer this image model to your account. It may have been retired.",
    "CONTENT_POLICY":        "The provider refused this prompt due to its content policy. Please try a different description.",
    "TIMEOUT":               "The request took too long to complete. You may have been charged by the provider.",
    "NETWORK":               "Could not reach the provider. Please check your connection and try again.",
    "EMPTY_RESPONSE":        "The provider returned no image. Please try again.",
    "PROVIDER_CLIENT_ERROR": "The provider rejected this request. Please try again or adjust your prompt.",
    "PROVIDER_SERVER_ERROR": "The provider service is temporarily unavailable. Please try again.",
}


def _code_for_status(status: int, body: str) -> str:
    body = body.lower()
    if status == 401:
        return "INVALID_KEY"
    if status == 403:
        if "api key" in body or "permission" in body or "credential" in body:
            return "INVALID_KEY"
        return "PROVIDER_CLIENT_ERROR"
    if status == 404:
        return "MODEL_UNAVAILABLE"
    if status == 429:
        # Google reports a model with no free tier as an exceeded "free_tier"
        # quota, which retrying never fixes.
        if "free_tier" in body or "freetier" in body:
            return "BILLING_REQUIRED"
        return "RATE_LIMITED"
    if status in (400, 422):
        # Google answers a bad key with 400, not 401.
        if "api_key_invalid" in body or "api key not valid" in body:
            return "INVALID_KEY"
        if "enable billing" in body:
            return "BILLING_REQUIRED"
        if "policy" in body or "safety" in body or "blocked" in body:
            return "CONTENT_POLICY"
        return "PROVIDER_CLIENT_ERROR"
    if 400 <= status < 500:
        return "PROVIDER_CLIENT_ERROR"
    return "PROVIDER_SERVER_ERROR"


def classify_provider_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, _TIMEOUT_ERRORS):
        code = "TIMEOUT"
    elif isinstance(exc, _NETWORK_ERRORS):
        code = "NETWORK"
    elif isinstance(exc, httpx.HTTPStatusError):
        code = _code_for_status(exc.response.status_code, exc.response.text)
    elif isinstance(exc, genai_errors.APIError):
        code = _code_for_status(exc.code or 500, str(exc.details))
    else:
        code = "PROVIDER_SERVER_ERROR"
    return (code, ERROR_USER_MESSAGES[code])
