from typing import Protocol


class WorkspaceGateway(Protocol):
    def append_doc(self, document_id: str, text: str) -> str: ...

    def create_draft(self, to: str, subject: str, body: str) -> str: ...


class RecordingGateway:
    """Stands in for Google in tests and evals."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def append_doc(self, document_id: str, text: str) -> str:
        self.calls.append(("append_doc", document_id, text))
        return f"doc:{len(self.calls)}"

    def create_draft(self, to: str, subject: str, body: str) -> str:
        self.calls.append(("create_draft", to, subject, body))
        return f"draft:{len(self.calls)}"
