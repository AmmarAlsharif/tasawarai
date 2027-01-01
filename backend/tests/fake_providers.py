"""OpenAI and Gemini, faked at the network so the real client libraries still run."""

import asyncio
import base64
import io
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from PIL import Image

try:
    # google-genai sends through this httpx fork when it is installed.
    import httpx2
except ImportError:
    httpx2 = None

OPENAI_URL = "https://api.openai.com/v1/images/generations"
# The API version in the path depends on the google-genai release.
GEMINI_URL = re.compile(
    r"https://generativelanguage\.googleapis\.com/v1(beta)?/models/"
    r"gemini-3-pro-image:generateContent"
)


@dataclass
class ProviderRequest:
    """One request a Provider received."""

    provider: str
    api_key: str
    body: dict

    @property
    def prompt(self) -> str:
        if self.provider == "openai":
            return self.body["prompt"]
        return self.body["contents"][0]["parts"][0]["text"]


@dataclass
class FakeProviders:
    """Returns a plain white image unless told to fail.

    Requests to any other address raise, so nothing sent with httpx can reach the internet.
    """

    requests: list[ProviderRequest] = field(default_factory=list)
    _error: tuple[int, dict] | None = None
    _empty: bool = False
    _network_failure: str | None = None
    _delay: float = 0
    _meanwhile: Callable[[], object] = lambda: None
    _may_answer: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self._may_answer.set()

    def fail_with(self, status: int, body: dict) -> None:
        self._error = (status, body)

    def return_no_image(self) -> None:
        self._empty = True

    def fail_to_connect(self) -> None:
        self._network_failure = "ConnectError"

    def stop_sending(self) -> None:
        """Time out the way the HTTP library does when no data arrives."""
        self._network_failure = "ReadTimeout"

    def take(self, seconds: float) -> None:
        self._delay = seconds

    def meanwhile(self, action: Callable[[], object]) -> None:
        """Do this after a Provider is asked and before it answers."""
        self._meanwhile = action

    def hold(self) -> Callable[[], None]:
        """Keep every request waiting until the returned function is called."""
        self._may_answer.clear()
        return self._may_answer.set

    def install(self, monkeypatch) -> None:
        for lib in filter(None, (httpx, httpx2)):
            monkeypatch.setattr(
                lib.HTTPTransport, "handle_request", self._sync_handler(lib)
            )
            monkeypatch.setattr(
                lib.AsyncHTTPTransport, "handle_async_request", self._async_handler(lib)
            )

    def _sync_handler(self, lib):
        def handle_request(_transport, request):
            request.read()
            self._record(request)
            self._meanwhile()
            time.sleep(self._delay)
            self._may_answer.wait(timeout=10)
            return self._respond(lib, request)

        return handle_request

    def _async_handler(self, lib):
        async def handle_async_request(_transport, request):
            await request.aread()
            self._record(request)
            self._meanwhile()
            await asyncio.sleep(self._delay)
            while not self._may_answer.is_set():
                await asyncio.sleep(0.01)
            return self._respond(lib, request)

        return handle_async_request

    def _record(self, request) -> None:
        url = str(request.url)
        if url == OPENAI_URL:
            provider = "openai"
            api_key = request.headers["authorization"].removeprefix("Bearer ")
        elif GEMINI_URL.fullmatch(url):
            provider = "gemini"
            api_key = request.headers["x-goog-api-key"]
        else:
            raise AssertionError(f"Unexpected outside request: {request.method} {url}")
        self.requests.append(
            ProviderRequest(provider, api_key, json.loads(request.content))
        )

    def _respond(self, lib, request):
        if self._network_failure:
            raise getattr(lib, self._network_failure)("faked", request=request)
        if self._error:
            status, body = self._error
            return lib.Response(status, json=body, request=request)
        if self.requests[-1].provider == "openai":
            return self._openai_response(lib, request)
        return self._gemini_response(lib, request)

    def _openai_response(self, lib, request):
        data = [] if self._empty else [{"b64_json": _white_image(1024, 1024)}]
        return lib.Response(
            200,
            json={"created": 1767225600, "data": data},
            headers={"x-request-id": "req_openai_1"},
            request=request,
        )

    def _gemini_response(self, lib, request):
        candidate = {"finishReason": "NO_IMAGE"}
        if not self._empty:
            image = {"mimeType": "image/png", "data": _white_image(1024, 1024)}
            candidate = {
                "content": {"role": "model", "parts": [{"inlineData": image}]},
                "finishReason": "STOP",
            }
        return lib.Response(
            200,
            json={"candidates": [candidate], "responseId": "resp_gemini_1"},
            request=request,
        )


def _white_image(width: int, height: int) -> str:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()
