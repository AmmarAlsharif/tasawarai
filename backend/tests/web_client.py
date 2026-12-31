"""What the tests of the web API share."""

from uuid import UUID


def assert_error(response, status, code, message):
    """Check that the response is exactly this error, in the web API's error shape."""
    assert response.status_code == status
    body = response.json()
    UUID(body["error"].pop("request_id"))
    assert body == {"error": {"code": code, "message": message}}
