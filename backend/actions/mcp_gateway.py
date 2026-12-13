"""WorkspaceGateway over MCP. The server runs as a child process and is never exposed."""

import asyncio
import sys

from mcp import Client, StdioServerParameters

from backend.settings import ROOT, get_settings


class GatewayError(Exception):
    pass


def stdio_parameters() -> StdioServerParameters:
    settings = get_settings()
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.google_workspace.server"],
        cwd=str(ROOT),
        env={
            "GOOGLE_CLIENT_ID": settings.google_client_id,
            "GOOGLE_CLIENT_SECRET": settings.google_client_secret.get_secret_value(),
            "GOOGLE_REFRESH_TOKEN": settings.google_refresh_token.get_secret_value(),
        },
    )


class McpGateway:
    def __init__(self, params=None):
        self._params = params or stdio_parameters()

    async def _call(self, name: str, arguments: dict) -> str:
        async with Client(self._params, read_timeout_seconds=60) as client:
            result = await client.call_tool(name, arguments)
        if result.is_error:
            raise GatewayError(f"{name} failed")
        return "".join(getattr(block, "text", "") for block in result.content)

    def append_doc(self, document_id: str, text: str) -> str:
        return asyncio.run(self._call("docs_append", {"document_id": document_id, "text": text}))

    def create_draft(self, to: str, subject: str, body: str) -> str:
        return asyncio.run(self._call("gmail_create_draft", {"to": to, "subject": subject, "body": body}))
