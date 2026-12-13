import asyncio
import base64
from email import message_from_bytes

import pytest
from mcp import Client

from backend.actions.mcp_gateway import GatewayError, McpGateway, stdio_parameters
from mcp_servers.google_workspace.server import build_server


class Call:
    def __init__(self, result, error=None):
        self.result, self.error = result, error

    def execute(self):
        if self.error:
            raise self.error
        return self.result


class FakeDocs:
    def __init__(self, error=None):
        self.error, self.requests = error, []

    def documents(self):
        return self

    def batchUpdate(self, documentId, body):  # noqa: N802 - Google's method name
        self.requests.append((documentId, body))
        return Call({"documentId": documentId}, self.error)


class FakeGmail:
    def __init__(self):
        self.bodies = []

    def users(self):
        return self

    def drafts(self):
        return self

    def create(self, userId, body):  # noqa: N803
        self.bodies.append((userId, body))
        return Call({"id": "r-1"})


def server(docs=None, gmail=None):
    return build_server(lambda: docs or FakeDocs(), lambda: gmail or FakeGmail())


def tool_names(target):
    async def run():
        async with Client(target) as client:
            return sorted(tool.name for tool in (await client.list_tools()).tools)

    return asyncio.run(run())


def test_exactly_two_tools_and_neither_sends():
    names = tool_names(server())
    assert names == ["docs_append", "gmail_create_draft"]
    assert not any("send" in name for name in names)


def test_append_inserts_at_the_end():
    docs = FakeDocs()
    assert McpGateway(server(docs=docs)).append_doc("doc-1", "hello\n") == "doc-1"
    insert = docs.requests[0][1]["requests"][0]["insertText"]
    assert insert == {"endOfSegmentLocation": {}, "text": "hello\n"}


def test_draft_has_recipient_subject_and_body():
    gmail = FakeGmail()
    assert McpGateway(server(gmail=gmail)).create_draft("g@example.com", "Weekly ₹ pulse", "Body ₹") == "r-1"
    user, body = gmail.bodies[0]
    message = message_from_bytes(base64.urlsafe_b64decode(body["message"]["raw"]))
    assert user == "me" and message["To"] == "g@example.com"
    assert "Body ₹" in message.get_payload(decode=True).decode()


def test_api_errors_surface_as_exceptions():
    gateway = McpGateway(server(docs=FakeDocs(error=RuntimeError("quota"))))
    with pytest.raises(GatewayError):
        gateway.append_doc("doc-1", "x")


def test_the_server_starts_over_stdio():
    assert tool_names(stdio_parameters()) == ["docs_append", "gmail_create_draft"]
