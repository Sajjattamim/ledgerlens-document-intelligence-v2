"""Closed wire contracts. IDs, locale, and proposal payloads are data, never executable instructions."""

from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Language = Literal["en", "bn", "es", "fr"]
Topic = Literal["queue", "review", "document", "lookup", "correction", "retry", "help", "unsupported"]
LANGUAGES = get_args(Language)
TOPICS = get_args(Topic)
Id = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$", max_length=36)]
Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Chat(Input):
    message: Message | None = None
    topic: Topic | None = None
    language: Literal["auto", "en", "bn", "es", "fr"] = "auto"
    document_id: Id | None = None
    use_azure: bool = False

    @field_validator("message")
    @classmethod
    def valid_text(cls, value):
        if value is not None:
            # Reject lone surrogates and embedded NUL before either SQL dialect or the model sees them.
            value.encode("utf-8")
            if any(ord(ch) < 32 and ch not in "\t\r\n" for ch in value):
                raise ValueError("Enter text, not control characters.")
        return value

    @model_validator(mode="after")
    def check_input(self):
        if not self.message and not self.topic:
            raise ValueError("Enter a message or select a local shortcut.")
        if self.use_azure and (self.topic is not None or not self.message):
            raise ValueError("Cloud interpretation is only available for a typed message.")
        return self


class QueueSummary(BaseModel):
    total: int
    queued: int
    processing: int
    completed: int
    failed: int
    needs_review: int


class Source(BaseModel):
    document_id: Id
    filename: str


class RecordChoice(BaseModel):
    id: Id
    number: str | None
    version: int
    page: int


class DocumentView(BaseModel):
    id: Id
    filename: str
    status: Literal["queued", "processing", "completed", "failed"]
    attempts: int
    invoice_count: int
    records: list[RecordChoice]


class Answer(BaseModel):
    mode: Literal["local", "azure"] = "local"
    model_status: str = "not_requested"
    inference_verified: bool = False
    actual_model: str | None = None
    language: Language
    topic: Topic
    reply: str
    summary: QueueSummary | None = None
    sources: list[Source] = Field(default_factory=list)
    document: DocumentView | None = None
    # Chat is read-only. Only the separate prepare endpoint can mint a proposal.
    proposal: None = None


class AssistantStatus(BaseModel):
    azure_configured: bool
    azure_active: bool
    inference_verified: Literal[False] = False
    configured_model: str | None
    model_status: str
    languages: tuple[str, ...] = LANGUAGES
