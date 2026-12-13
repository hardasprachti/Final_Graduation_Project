"""Outside services, as dependencies so tests and evals can replace them."""

from functools import lru_cache

from backend.actions.gateway import WorkspaceGateway
from backend.actions.mcp_gateway import McpGateway
from backend.llm.claude import ClaudeClient
from backend.llm.client import LLMClient
from backend.sources.index import Index


@lru_cache
def get_llm() -> LLMClient:
    return ClaudeClient()


def get_index() -> Index:
    return Index()


def get_gateway() -> WorkspaceGateway:
    return McpGateway()
