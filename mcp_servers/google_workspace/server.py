"""MCP server with exactly two tools. There is deliberately no way to send mail."""

import base64
import os
from collections.abc import Callable
from email.message import EmailMessage

from mcp.server.mcpserver import MCPServer

SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/gmail.compose",
]


def _service(name: str, version: str):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )
    return build(name, version, credentials=credentials, cache_discovery=False)


def build_server(
    docs: Callable = lambda: _service("docs", "v1"),
    gmail: Callable = lambda: _service("gmail", "v1"),
) -> MCPServer:
    server = MCPServer("google-workspace")

    @server.tool()
    def docs_append(document_id: str, text: str) -> str:
        """Append text to the end of a Google Doc."""
        request = {"insertText": {"endOfSegmentLocation": {}, "text": text}}
        docs().documents().batchUpdate(documentId=document_id, body={"requests": [request]}).execute()
        return document_id

    @server.tool()
    def gmail_create_draft(to: str, subject: str, body: str) -> str:
        """Create a Gmail draft. It is not sent."""
        message = EmailMessage()
        message["To"], message["Subject"] = to, subject
        message.set_content(body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        created = gmail().users().drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
        return created["id"]

    return server


if __name__ == "__main__":
    build_server().run("stdio")
