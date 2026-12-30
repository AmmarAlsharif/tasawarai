"""An Agent, as the backend sees one: HTTP requests to /mcp with a bearer token."""

import json
from types import SimpleNamespace

CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
CODEX = "https://chatgpt.com/oauth/codex/client.json"
AGENT_NAMES = {CLAUDE_CODE: "Claude Code", CODEX: "Codex"}


class AgentClient:
    def __init__(self, http, token=None):
        self._http = http
        self._token = token

    def request(self, method, params=None, headers=None):
        """Send one JSON-RPC message and return the raw HTTP response."""
        all_headers = {"Accept": "application/json, text/event-stream", **(headers or {})}
        if self._token is not None:
            all_headers["Authorization"] = f"Bearer {self._token}"
        return self._http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers=all_headers,
            follow_redirects=False,
        )

    def call(self, tool, **arguments):
        """Call a tool that must succeed, and return its data."""
        result = self.call_result(tool, **arguments)
        assert not result.get("isError"), result
        return result["structuredContent"]

    def call_error(self, tool, **arguments):
        """Call a tool that must be refused, and return the error it reports."""
        result = self.call_result(tool, **arguments)
        assert result["isError"], result
        return SimpleNamespace(**json.loads(result["content"][0]["text"])["error"])

    def call_result(self, tool, **arguments):
        response = self.request("tools/call", {"name": tool, "arguments": arguments})
        assert response.status_code == 200, response.text
        return response.json()["result"]
