from typing import Any, Literal

from pydantic import BaseModel


class ModelInfo(BaseModel):
    id: str
    provider: str
    provider_display_name: str | None = None
    provider_logo_slug: str | None = None
    display_name: str
    icon: str | None = None
    category: str = "general"
    tasks: list[str] = ["text-generation"]
    tier: str = "standard"
    lifecycle_status: Literal["active", "deprecated"] = "active"
    deprecation_note: str | None = None
    context_window: int | None = None
    input_price_per_1m: float | None = None
    output_price_per_1m: float | None = None
    is_recommended: bool = False
    description: str | None = None
    descriptions: dict[str, str] | None = None
    rank: int = 999


class ListModelsResponse(BaseModel):
    models: list[ModelInfo]


# ==================== SSE STREAM EVENTS ====================


class ThinkingEvent(BaseModel):
    type: Literal["thinking"] = "thinking"
    delta: str


class TextEvent(BaseModel):
    type: Literal["text"] = "text"
    delta: str


class ToolCallEvent(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    id: str | None = None
    name: str
    args: dict[str, Any] = {}


class ToolResultEvent(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    id: str | None = None
    name: str
    result: dict[str, Any] = {}


class HookEvent(BaseModel):
    type: Literal["hook"] = "hook"
    event: Literal["pre_tool_use", "post_tool_use"]
    action: Literal["allow", "block", "confirm", "log"]
    hook_name: str
    tool_name: str
    tool_call_id: str | None = None
    message: str | None = None


class ToolConfirmationEvent(BaseModel):
    type: Literal["tool_confirmation"] = "tool_confirmation"
    confirmation_id: str
    tool_call_id: str | None = None
    tool_name: str
    args: dict[str, Any] = {}
    hook_name: str
    message: str
    timeout_seconds: float = 120.0


class ClientToolRequestEvent(BaseModel):
    type: Literal["client_tool_request"] = "client_tool_request"
    invocation_id: str
    tool_name: str
    command_id: str
    args: dict[str, Any] = {}
    timeout_seconds: float = 30.0


class AttachmentEvent(BaseModel):
    type: Literal["attachment"] = "attachment"
    id: str
    filename: str
    mime_type: str
    is_generated: bool = False
    external_uri: str | None = None
    insert_offset: int | None = None
    cost: float | None = None
    currency: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    model: str | None = None


class ImageProgressEvent(BaseModel):
    type: Literal["image_progress"] = "image_progress"
    step: int
    total_steps: int
    progress: float
    model: str
    status: str | None = None
    preview_base64: str | None = None
    mime_type: str = "image/jpeg"


class SourceItem(BaseModel):
    kind: Literal["web", "attachment", "document"]
    title: str
    url: str | None = None
    attachment_id: str | None = None
    document_id: str | None = None
    chunk_index: int | None = None
    score: float | None = None
    mime_type: str | None = None
    queries: list[str] = []


class SourcesEvent(BaseModel):
    type: Literal["sources"] = "sources"
    items: list[SourceItem] = []


class StreamUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    cost: float = 0.0
    currency: str = "USD"


class DoneEvent(BaseModel):
    type: Literal["done"] = "done"
    conversation_id: str | None = None
    user_message_id: str | None = None
    assistant_message_id: str | None = None
    model: str
    usage: StreamUsage


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    message: str


type StreamEvent = (
    ThinkingEvent
    | TextEvent
    | ToolCallEvent
    | ToolResultEvent
    | HookEvent
    | ToolConfirmationEvent
    | ClientToolRequestEvent
    | ImageProgressEvent
    | AttachmentEvent
    | SourcesEvent
    | DoneEvent
    | ErrorEvent
)
