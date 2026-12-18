"""OpenAI-compatible `/v1/*` API exposed by Ratatosk with virtual API cards, quotas, and cost telemetry."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import struct
import time
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ratatosk.core.api_keys import (
    AuthenticatedApiPrincipal,
    OpenAIAPIError,
    authenticate_openai_request,
)
from ratatosk.db.models import Attachment
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import DestPaths, FileStorageManager
from ratatosk.providers import provider as global_provider
from ratatosk.providers.local_fallback import LOCAL_EMBEDDING_MODEL_ID
from ratatosk.providers.openai_bridge import (
    RatatoskEnrichmentOptions,
    build_ratatosk_enrichment_prompt,
    resolve_model_for_task,
    resolve_openai_model,
    run_openai_audio_speech,
    run_openai_audio_transcription,
    run_openai_chat_completion,
    run_openai_image_generation,
    stream_openai_chat_completion,
)

router = APIRouter(prefix="/v1", tags=["OpenAI-Compatible API"])


# ==================== SCHEMAS ====================


class RatatoskOptionsSchema(BaseModel):
    use_rag: bool = False
    use_rules: bool = False
    use_persona: bool = False
    use_skills: bool = False
    use_system_prompt: bool = False
    enable_web_search: bool = False
    rag_top_k: int = Field(default=5, ge=1, le=15)


class OpenAIChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(..., min_length=1)
    messages: list[dict[str, Any]] = Field(..., min_length=1)
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    max_completion_tokens: int | None = None
    stop: str | list[str] | None = None
    seed: int | None = None
    presence_penalty: float | None = None
    frequency_penalty: float | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None
    response_format: dict[str, Any] | None = None
    reasoning_effort: str | None = None
    stream: bool = False
    stream_options: dict[str, Any] | None = None
    ratatosk: RatatoskOptionsSchema | None = None


class OpenAICompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(..., min_length=1)
    prompt: str | list[str]
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    stop: str | list[str] | None = None
    seed: int | None = None
    stream: bool = False
    stream_options: dict[str, Any] | None = None


class OpenAIResponsesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(..., min_length=1)
    input: str | list[dict[str, Any]]
    instructions: str | None = None
    temperature: float | None = None
    top_p: float | None = None
    max_output_tokens: int | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None
    text: dict[str, Any] | None = None
    stream: bool = False
    ratatosk: RatatoskOptionsSchema | None = None


class OpenAIEmbeddingsRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str | None = None
    input: str | list[str]
    dimensions: int | None = Field(default=None, ge=32, le=4096)
    encoding_format: Literal["float", "base64"] = "float"


class OpenAIImageGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt: str = Field(..., min_length=1)
    model: str | None = None
    n: int = Field(default=1, ge=1, le=4)
    size: str | None = "1024x1024"
    aspect_ratio: str | None = None
    quality: str | None = None
    response_format: Literal["b64_json", "url"] = "b64_json"


class OpenAIAudioSpeechRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str | None = None
    input: str = Field(..., min_length=1)
    voice: str = "alloy"
    response_format: str = "wav"
    speed: float = Field(default=1.0, ge=0.25, le=4.0)


# ==================== HELPERS ====================


def _extract_ratatosk_opts(
    body_opts: RatatoskOptionsSchema | None, request: Request
) -> RatatoskEnrichmentOptions:
    def _hdr_bool(name: str) -> bool:
        return (request.headers.get(name) or "").strip().lower() in ("1", "true", "yes")

    return RatatoskEnrichmentOptions(
        use_rag=(body_opts.use_rag if body_opts else False) or _hdr_bool("x-ratatosk-use-rag"),
        use_rules=(body_opts.use_rules if body_opts else False) or _hdr_bool("x-ratatosk-use-rules"),
        use_persona=(body_opts.use_persona if body_opts else False) or _hdr_bool("x-ratatosk-use-persona"),
        use_skills=(body_opts.use_skills if body_opts else False) or _hdr_bool("x-ratatosk-use-skills"),
        use_system_prompt=(body_opts.use_system_prompt if body_opts else False) or _hdr_bool("x-ratatosk-use-system-prompt"),
        enable_web_search=(body_opts.enable_web_search if body_opts else False) or _hdr_bool("x-ratatosk-web-search"),
        rag_top_k=body_opts.rag_top_k if body_opts else 5,
    )


def _model_to_openai_card(m_dict: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": m_dict["id"],
        "object": "model",
        "created": 1700000000,
        "owned_by": m_dict.get("provider") or "ratatosk",
        "ratatosk": {
            "display_name": m_dict.get("display_name") or m_dict["id"],
            "tasks": m_dict.get("tasks") or ["text-generation"],
            "context_window": m_dict.get("context_window"),
            "input_price_per_1m": m_dict.get("input_price_per_1m"),
            "output_price_per_1m": m_dict.get("output_price_per_1m"),
        },
    }


def _file_owner_prefix(principal: AuthenticatedApiPrincipal) -> str:
    if principal.user_id:
        return f"openai_file:user_{principal.user_id}:"
    return f"openai_file:key_{principal.api_key_id}:"


def _attachment_to_openai_file(att: Attachment) -> dict[str, Any]:
    purpose = (att.source or "openai_file:assistants").rsplit(":", 1)[-1]
    return {
        "id": f"file-{att.id}",
        "object": "file",
        "bytes": int(att.file_size or 0),
        "created_at": int(att.created_at.timestamp()) if att.created_at else int(time.time()),
        "filename": att.description or f"file-{att.id[:8]}",
        "purpose": purpose,
        "status": "processed",
    }


def _parse_openai_file_id(file_id: str) -> str:
    return file_id.removeprefix("file-").strip()


# ==================== MODELS ====================


async def _collect_allowed_models(
    principal: AuthenticatedApiPrincipal,
) -> list[dict[str, Any]]:
    models = await global_provider.list_models(force_update=False)
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in models:
        if not principal.is_model_allowed(m.id, m.provider):
            continue
        seen.add(m.id)
        cards.append(
            _model_to_openai_card(
                {
                    "id": m.id,
                    "provider": m.provider,
                    "display_name": m.display_name,
                    "tasks": m.tasks,
                    "context_window": m.context_window,
                    "input_price_per_1m": m.input_price_per_1m,
                    "output_price_per_1m": m.output_price_per_1m,
                }
            )
        )
    if (
        LOCAL_EMBEDDING_MODEL_ID not in seen
        and principal.is_model_allowed(LOCAL_EMBEDDING_MODEL_ID, "ratatosk")
    ):
        cards.append(
            _model_to_openai_card(
                {
                    "id": LOCAL_EMBEDDING_MODEL_ID,
                    "provider": "ratatosk",
                    "display_name": "Ratatosk Built-in Local Embedder (offline)",
                    "tasks": ["embeddings"],
                    "input_price_per_1m": 0.0,
                    "output_price_per_1m": 0.0,
                }
            )
        )
    return cards


@router.get("/models")
async def list_openai_models(
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> dict[str, Any]:
    """OpenAI-compatible `GET /v1/models` filtered by access policy and virtual API card rules."""
    return {"object": "list", "data": await _collect_allowed_models(principal)}


@router.get("/models/{model_id:path}")
async def get_openai_model(
    model_id: str,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> dict[str, Any]:
    """OpenAI-compatible `GET /v1/models/{model_id}`."""
    cards = await _collect_allowed_models(principal)
    needle = model_id.strip()
    for card in cards:
        if card["id"] == needle:
            return card
    raise OpenAIAPIError(
        404,
        f"The model '{needle}' does not exist or is not permitted for this API key.",
        error_type="invalid_request_error",
        code="model_not_found",
        param="model",
    )


# ==================== CHAT COMPLETIONS ====================


@router.post("/chat/completions")
async def create_chat_completion(
    body: OpenAIChatCompletionRequest,
    request: Request,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
):
    """OpenAI-compatible `POST /v1/chat/completions` (streaming & non-streaming across all providers)."""
    sub_p, clean_model, canonical_id = await resolve_openai_model(body.model, principal)
    opts = _extract_ratatosk_opts(body.ratatosk, request)
    enrichment = await build_ratatosk_enrichment_prompt(principal, body.messages, opts)
    await principal.check_and_reserve_request_slot()

    params = body.model_dump(exclude={"model", "messages", "stream", "stream_options", "ratatosk"})
    include_usage = bool((body.stream_options or {}).get("include_usage", False))

    if body.stream:
        gen = stream_openai_chat_completion(
            principal=principal,
            subprovider=sub_p,
            clean_model=clean_model,
            canonical_model=canonical_id,
            messages=body.messages,
            params=params,
            enrichment_prompt=enrichment,
            enable_web_search=opts.enable_web_search,
            include_usage=include_usage,
        )
        return StreamingResponse(
            gen,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Ratatosk-Provider": sub_p.provider_id,
                "X-Ratatosk-Model": canonical_id,
            },
        )

    result = await run_openai_chat_completion(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        messages=body.messages,
        params=params,
        enrichment_prompt=enrichment,
        enable_web_search=opts.enable_web_search,
    )
    usd, conv, cur, rem = await principal.record_cost(
        provider=result.provider,
        model=result.model,
        operation_type="openai_api",
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens - result.thoughts_tokens
        if result.provider == "google"
        else result.output_tokens,
        thoughts_tokens=result.thoughts_tokens,
        cost_usd=result.cost_usd,
    )
    return JSONResponse(
        content=result.to_openai_dict(),
        headers=principal.build_cost_headers(
            provider=result.provider,
            model=result.model,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


# ==================== LEGACY COMPLETIONS (`/v1/completions`) ====================


@router.post("/completions")
async def create_legacy_completion(
    body: OpenAICompletionRequest,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
):
    """OpenAI-compatible `POST /v1/completions` adapter over Ratatosk's multi-provider engine."""
    sub_p, clean_model, canonical_id = await resolve_openai_model(body.model, principal)
    await principal.check_and_reserve_request_slot()

    prompt_text = body.prompt if isinstance(body.prompt, str) else "\n".join(body.prompt)
    messages = [{"role": "user", "content": prompt_text}]
    params = body.model_dump(exclude={"model", "prompt", "stream", "stream_options"})
    cmpl_id = f"cmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())

    if body.stream:
        include_usage = bool((body.stream_options or {}).get("include_usage", False))

        async def _adapt_stream():
            async for frame in stream_openai_chat_completion(
                principal=principal,
                subprovider=sub_p,
                clean_model=clean_model,
                canonical_model=canonical_id,
                messages=messages,
                params=params,
                include_usage=include_usage,
                operation_type="openai_completion",
            ):
                if frame.strip() == "data: [DONE]":
                    yield "data: [DONE]\n\n"
                    continue
                if not frame.startswith("data: "):
                    continue
                try:
                    chunk = json.loads(frame[6:])
                except json.JSONDecodeError:
                    continue
                ch = (chunk.get("choices") or [{}])[0] if chunk.get("choices") else None
                out: dict[str, Any] = {
                    "id": cmpl_id,
                    "object": "text_completion",
                    "created": created,
                    "model": canonical_id,
                    "choices": (
                        [
                            {
                                "text": (ch.get("delta") or {}).get("content") or "",
                                "index": 0,
                                "logprobs": None,
                                "finish_reason": ch.get("finish_reason"),
                            }
                        ]
                        if ch is not None
                        else []
                    ),
                }
                if chunk.get("usage"):
                    out["usage"] = chunk["usage"]
                yield f"data: {json.dumps(out, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _adapt_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    result = await run_openai_chat_completion(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        messages=messages,
        params=params,
    )
    usd, conv, cur, rem = await principal.record_cost(
        provider=result.provider,
        model=result.model,
        operation_type="openai_completion",
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens - result.thoughts_tokens
        if result.provider == "google"
        else result.output_tokens,
        thoughts_tokens=result.thoughts_tokens,
        cost_usd=result.cost_usd,
    )
    payload = {
        "id": cmpl_id,
        "object": "text_completion",
        "created": result.created,
        "model": result.model,
        "choices": [
            {
                "text": result.content or "",
                "index": 0,
                "logprobs": None,
                "finish_reason": result.finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": result.input_tokens,
            "completion_tokens": result.output_tokens,
            "total_tokens": result.input_tokens + result.output_tokens,
        },
    }
    return JSONResponse(
        content=payload,
        headers=principal.build_cost_headers(
            provider=result.provider,
            model=result.model,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


# ==================== MODERN RESPONSES API (`/v1/responses`) ====================


def _responses_input_to_messages(
    inp: str | list[dict[str, Any]], instructions: str | None
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if instructions and instructions.strip():
        messages.append({"role": "system", "content": instructions.strip()})
    if isinstance(inp, str):
        messages.append({"role": "user", "content": inp})
        return messages
    for item in inp:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user")
        content = item.get("content")
        if isinstance(content, list):
            norm_parts = []
            for p in content:
                if not isinstance(p, dict):
                    continue
                if p.get("type") in ("input_text", "text", "output_text"):
                    norm_parts.append({"type": "text", "text": str(p.get("text") or "")})
                elif p.get("type") == "input_image" and p.get("image_url"):
                    norm_parts.append({"type": "image_url", "image_url": {"url": p["image_url"]}})
                else:
                    norm_parts.append(p)
            messages.append({"role": role, "content": norm_parts})
        else:
            messages.append({"role": role, "content": str(content or "")})
    return messages or [{"role": "user", "content": ""}]


@router.post("/responses")
async def create_openai_response(
    body: OpenAIResponsesRequest,
    request: Request,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
):
    """OpenAI Responses API (`POST /v1/responses`) adapter backed by Ratatosk's multi-provider engine."""
    sub_p, clean_model, canonical_id = await resolve_openai_model(body.model, principal)
    messages = _responses_input_to_messages(body.input, body.instructions)
    opts = _extract_ratatosk_opts(body.ratatosk, request)
    enrichment = await build_ratatosk_enrichment_prompt(principal, messages, opts)
    await principal.check_and_reserve_request_slot()

    params: dict[str, Any] = {}
    if body.temperature is not None:
        params["temperature"] = body.temperature
    if body.top_p is not None:
        params["top_p"] = body.top_p
    if body.max_output_tokens is not None:
        params["max_completion_tokens"] = body.max_output_tokens
    if body.tools:
        params["tools"] = [
            t
            if t.get("function")
            else {
                "type": "function",
                "function": {
                    "name": t.get("name"),
                    "description": t.get("description", ""),
                    "parameters": t.get("parameters", {}),
                },
            }
            for t in body.tools
            if isinstance(t, dict) and t.get("type") == "function"
        ]
    if body.tool_choice is not None:
        params["tool_choice"] = body.tool_choice
    if isinstance(body.text, dict) and isinstance(body.text.get("format"), dict):
        fmt = body.text["format"]
        if fmt.get("type") == "json_schema":
            params["response_format"] = {"type": "json_schema", "json_schema": fmt}
        elif fmt.get("type") == "json_object":
            params["response_format"] = {"type": "json_object"}

    resp_id = f"resp_{uuid.uuid4().hex[:24]}"
    created = int(time.time())

    if body.stream:
        async def _stream_responses():
            full_text: list[str] = []
            final_usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            yield f"event: response.created\ndata: {json.dumps({'type': 'response.created', 'response': {'id': resp_id, 'object': 'response', 'status': 'in_progress', 'model': canonical_id}})}\n\n"
            async for frame in stream_openai_chat_completion(
                principal=principal,
                subprovider=sub_p,
                clean_model=clean_model,
                canonical_model=canonical_id,
                messages=messages,
                params=params,
                enrichment_prompt=enrichment,
                enable_web_search=opts.enable_web_search,
                include_usage=True,
                operation_type="openai_responses",
            ):
                if not frame.startswith("data: ") or frame.strip() == "data: [DONE]":
                    continue
                try:
                    chunk = json.loads(frame[6:])
                except json.JSONDecodeError:
                    continue
                if chunk.get("usage"):
                    u = chunk["usage"]
                    final_usage = {
                        "input_tokens": int(u.get("prompt_tokens") or 0),
                        "output_tokens": int(u.get("completion_tokens") or 0),
                        "total_tokens": int(u.get("total_tokens") or 0),
                    }
                ch = (chunk.get("choices") or [{}])[0] if chunk.get("choices") else {}
                delta_text = (ch.get("delta") or {}).get("content")
                if delta_text:
                    full_text.append(delta_text)
                    yield f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'delta': delta_text}, ensure_ascii=False)}\n\n"

            joined = "".join(full_text)
            completed = {
                "id": resp_id,
                "object": "response",
                "created_at": created,
                "status": "completed",
                "model": canonical_id,
                "output_text": joined,
                "output": [
                    {
                        "id": f"msg_{uuid.uuid4().hex[:16]}",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": joined, "annotations": []}],
                    }
                ],
                "usage": final_usage,
            }
            yield f"event: response.completed\ndata: {json.dumps({'type': 'response.completed', 'response': completed}, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            _stream_responses(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    result = await run_openai_chat_completion(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        messages=messages,
        params=params,
        enrichment_prompt=enrichment,
        enable_web_search=opts.enable_web_search,
    )
    usd, conv, cur, rem = await principal.record_cost(
        provider=result.provider,
        model=result.model,
        operation_type="openai_responses",
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens - result.thoughts_tokens
        if result.provider == "google"
        else result.output_tokens,
        thoughts_tokens=result.thoughts_tokens,
        cost_usd=result.cost_usd,
    )

    output_items: list[dict[str, Any]] = []
    if result.content is not None:
        output_items.append(
            {
                "id": f"msg_{uuid.uuid4().hex[:16]}",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {"type": "output_text", "text": result.content, "annotations": []}
                ],
            }
        )
    for tc in result.tool_calls or []:
        fn = tc.get("function") or {}
        output_items.append(
            {
                "id": f"fc_{uuid.uuid4().hex[:16]}",
                "type": "function_call",
                "call_id": tc.get("id"),
                "name": fn.get("name"),
                "arguments": fn.get("arguments", "{}"),
                "status": "completed",
            }
        )

    payload = {
        "id": resp_id,
        "object": "response",
        "created_at": result.created,
        "status": "completed",
        "model": result.model,
        "output": output_items,
        "output_text": result.content or "",
        "usage": {
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "total_tokens": result.input_tokens + result.output_tokens,
        },
    }
    return JSONResponse(
        content=payload,
        headers=principal.build_cost_headers(
            provider=result.provider,
            model=result.model,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


# ==================== EMBEDDINGS (`/v1/embeddings`) ====================


@router.post("/embeddings")
async def create_embeddings(
    body: OpenAIEmbeddingsRequest,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> JSONResponse:
    """OpenAI-compatible `POST /v1/embeddings` across Google, OpenAI-compatible, and local embedder."""
    texts = [body.input] if isinstance(body.input, str) else list(body.input)
    if not texts:
        raise OpenAIAPIError(400, "'input' must be a non-empty string or array of strings.", param="input")

    requested_model = (body.model or "").strip() or None
    if requested_model:
        prov_hint = requested_model.split("/", 1)[0] if "/" in requested_model else None
        principal.ensure_model_allowed(requested_model, prov_hint)

    await principal.check_and_reserve_request_slot()

    try:
        emb_res = await global_provider.embed_texts(
            texts,
            model=requested_model,
            output_dimensionality=body.dimensions or 768,
            allow_local_fallback=(requested_model is None or requested_model == LOCAL_EMBEDDING_MODEL_ID),
        )
    except Exception as exc:  # noqa: BLE001
        raise OpenAIAPIError(502, f"Embedding failed: {exc}", error_type="server_error") from exc

    principal.ensure_model_allowed(emb_res.model, emb_res.provider)
    usd, conv, cur, rem = await principal.record_cost(
        provider=emb_res.provider,
        model=emb_res.model,
        operation_type="openai_embedding",
        input_tokens=emb_res.input_tokens,
        cost_usd=emb_res.cost_usd,
    )

    items: list[dict[str, Any]] = []
    for idx, vec in enumerate(emb_res.vectors):
        if body.encoding_format == "base64":
            packed = struct.pack(f"<{len(vec)}f", *(float(x) for x in vec))
            val: Any = base64.b64encode(packed).decode("ascii")
        else:
            val = vec
        items.append({"object": "embedding", "index": idx, "embedding": val})

    return JSONResponse(
        content={
            "object": "list",
            "data": items,
            "model": emb_res.model,
            "usage": {
                "prompt_tokens": emb_res.input_tokens,
                "total_tokens": emb_res.input_tokens,
            },
        },
        headers=principal.build_cost_headers(
            provider=emb_res.provider,
            model=emb_res.model,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


# ==================== IMAGES (`/v1/images/generations`) ====================


@router.post("/images/generations")
async def create_image_generation(
    body: OpenAIImageGenerationRequest,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> JSONResponse:
    """OpenAI-compatible `POST /v1/images/generations` across Google Image/Imagen and OpenAI-compatible providers."""
    principal.ensure_capability("capabilities.generate_image", "Image generation")
    sub_p, clean_model, canonical_id = await resolve_model_for_task(
        body.model, task="text-to-image", principal=principal
    )
    await principal.check_and_reserve_request_slot()

    payload, in_t, out_t, th_t, cost_usd = await run_openai_image_generation(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        prompt=body.prompt,
        n=body.n,
        size=body.size,
        aspect_ratio=body.aspect_ratio,
        response_format=body.response_format,
        quality=body.quality,
    )

    # Convert b64_json to stored Ratatosk attachment URL when caller explicitly requested `response_format="url"`
    if body.response_format == "url" and isinstance(payload.get("data"), list):
        storage = FileStorageManager()
        converted_data: list[dict[str, Any]] = []
        for entry in payload["data"]:
            if isinstance(entry, dict) and entry.get("b64_json") and not entry.get("url"):
                raw_bytes = base64.b64decode(entry["b64_json"])
                f_hash, rel_path, f_size = await asyncio.to_thread(
                    storage.save_file, DestPaths.GENERATED, raw_bytes
                )
                w, h = await asyncio.to_thread(storage.get_image_dimensions, rel_path)
                async with async_session_maker() as session:
                    att = Attachment(
                        user_id=principal.user_id,
                        source=f"openai_image:{canonical_id}",
                        file_hash=f_hash,
                        mime_type="image/png",
                        file_path=rel_path,
                        file_size=f_size,
                        width=w,
                        height=h,
                        description=body.prompt[:255],
                        is_generated=True,
                    )
                    session.add(att)
                    await session.commit()
                    await session.refresh(att)
                converted_data.append(
                    {
                        "url": f"/db/attachments/full?attachment_id={att.id}",
                        "revised_prompt": entry.get("revised_prompt", body.prompt),
                    }
                )
            else:
                converted_data.append(entry)
        payload["data"] = converted_data

    usd, conv, cur, rem = await principal.record_cost(
        provider=sub_p.provider_id,
        model=canonical_id,
        operation_type="openai_image_gen",
        input_tokens=in_t,
        output_tokens=out_t,
        thoughts_tokens=th_t,
        cost_usd=cost_usd,
    )
    return JSONResponse(
        content=payload,
        headers=principal.build_cost_headers(
            provider=sub_p.provider_id,
            model=canonical_id,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


# ==================== AUDIO SPEECH / TRANSCRIPTIONS / TRANSLATIONS ====================


@router.post("/audio/speech")
async def create_audio_speech(
    body: OpenAIAudioSpeechRequest,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> Response:
    """OpenAI-compatible `POST /v1/audio/speech` (TTS across Google Gemini TTS and OpenAI-compatible providers)."""
    principal.ensure_capability("capabilities.generate_audio", "Audio & TTS generation")
    sub_p, clean_model, canonical_id = await resolve_model_for_task(
        body.model, task="text-to-speech", principal=principal
    )
    await principal.check_and_reserve_request_slot()

    audio_bytes, media_type, in_t, out_t, cost_usd = await run_openai_audio_speech(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        input_text=body.input,
        voice=body.voice,
        response_format=body.response_format,
        speed=body.speed,
    )
    usd, conv, cur, rem = await principal.record_cost(
        provider=sub_p.provider_id,
        model=canonical_id,
        operation_type="openai_tts",
        input_tokens=in_t,
        output_tokens=out_t,
        cost_usd=cost_usd,
    )
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers=principal.build_cost_headers(
            provider=sub_p.provider_id,
            model=canonical_id,
            cost_usd=usd,
            cost_converted=conv,
            currency=cur,
            remaining_budget_usd=rem,
        ),
    )


async def _handle_audio_stt(
    *,
    principal: AuthenticatedApiPrincipal,
    file: UploadFile,
    model: str | None,
    language: str | None,
    prompt: str | None,
    response_format: str,
    temperature: float | None,
    translate: bool,
) -> Response:
    try:
        raw_bytes = await file.read()
    finally:
        await file.close()
    if not raw_bytes:
        raise OpenAIAPIError(400, "Uploaded audio file is empty.", param="file")

    filename = file.filename or "audio.wav"
    mime_type = (
        file.content_type
        or mimetypes.guess_type(filename)[0]
        or "audio/wav"
    )
    sub_p, clean_model, canonical_id = await resolve_model_for_task(
        model, task="text-generation", principal=principal
    )
    await principal.check_and_reserve_request_slot()

    text, in_t, out_t, cost_usd = await run_openai_audio_transcription(
        subprovider=sub_p,
        clean_model=clean_model,
        canonical_model=canonical_id,
        audio_bytes=raw_bytes,
        filename=filename,
        mime_type=mime_type,
        translate=translate,
        language=language,
        prompt=prompt,
        temperature=temperature,
    )
    usd, conv, cur, rem = await principal.record_cost(
        provider=sub_p.provider_id,
        model=canonical_id,
        operation_type="openai_audio",
        input_tokens=in_t,
        output_tokens=out_t,
        cost_usd=cost_usd,
    )
    headers = principal.build_cost_headers(
        provider=sub_p.provider_id,
        model=canonical_id,
        cost_usd=usd,
        cost_converted=conv,
        currency=cur,
        remaining_budget_usd=rem,
    )
    if response_format == "text":
        return PlainTextResponse(content=text, headers=headers)
    if response_format == "verbose_json":
        return JSONResponse(
            content={
                "task": "translate" if translate else "transcribe",
                "language": "english" if translate else (language or "auto"),
                "text": text,
            },
            headers=headers,
        )
    return JSONResponse(content={"text": text}, headers=headers)


@router.post("/audio/transcriptions")
async def create_audio_transcription(
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
    file: UploadFile = File(...),
    model: str | None = Form(default=None),
    language: str | None = Form(default=None),
    prompt: str | None = Form(default=None),
    response_format: str = Form(default="json"),
    temperature: float | None = Form(default=None),
) -> Response:
    """OpenAI-compatible `POST /v1/audio/transcriptions`."""
    return await _handle_audio_stt(
        principal=principal,
        file=file,
        model=model,
        language=language,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        translate=False,
    )


@router.post("/audio/translations")
async def create_audio_translation(
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
    file: UploadFile = File(...),
    model: str | None = Form(default=None),
    prompt: str | None = Form(default=None),
    response_format: str = Form(default="json"),
    temperature: float | None = Form(default=None),
) -> Response:
    """OpenAI-compatible `POST /v1/audio/translations` (audio -> English text)."""
    return await _handle_audio_stt(
        principal=principal,
        file=file,
        model=model,
        language=None,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        translate=True,
    )


# ==================== FILES API (`/v1/files`) ====================


async def _get_owned_openai_file(
    file_id: str, principal: AuthenticatedApiPrincipal
) -> Attachment:
    raw_id = _parse_openai_file_id(file_id)
    prefix = _file_owner_prefix(principal)
    async with async_session_maker() as session:
        att = await session.get(Attachment, raw_id)
    if att is None or not (att.source or "").startswith("openai_file:"):
        raise OpenAIAPIError(
            404, f"No such File object: {file_id}", code="file_not_found"
        )
    if not principal.is_admin and not (att.source or "").startswith(prefix):
        raise OpenAIAPIError(
            403,
            "You do not have permission to access this file.",
            error_type="permission_error",
        )
    return att


@router.post("/files")
async def upload_openai_file(
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
    file: UploadFile = File(...),
    purpose: str = Form(default="user_data"),
) -> dict[str, Any]:
    """OpenAI-compatible `POST /v1/files` backed by Ratatosk `FileStorageManager`."""
    principal.ensure_capability("capabilities.upload_attachments", "File uploads")
    await principal.check_and_reserve_request_slot()
    try:
        raw_bytes = await file.read()
    finally:
        await file.close()
    if not raw_bytes:
        raise OpenAIAPIError(400, "Uploaded file is empty.", param="file")

    filename = (file.filename or "upload.bin")[:255]
    mime = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    clean_purpose = (purpose or "user_data").strip().replace(":", "_")[:40]
    storage = FileStorageManager()
    f_hash, rel_path, f_size = await asyncio.to_thread(
        storage.save_file, DestPaths.UPLOADS, raw_bytes
    )

    async with async_session_maker() as session:
        att = Attachment(
            user_id=principal.user_id,
            source=f"{_file_owner_prefix(principal)}{clean_purpose}",
            file_hash=f_hash,
            mime_type=mime,
            file_path=rel_path,
            file_size=f_size,
            description=filename,
            is_generated=False,
        )
        session.add(att)
        await session.commit()
        await session.refresh(att)

    return _attachment_to_openai_file(att)


@router.get("/files")
async def list_openai_files(
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
    purpose: str | None = None,
) -> dict[str, Any]:
    """OpenAI-compatible `GET /v1/files`."""
    prefix = _file_owner_prefix(principal)
    async with async_session_maker() as session:
        stmt = select(Attachment).where(Attachment.source.like(f"{prefix}%"))
        if purpose:
            stmt = stmt.where(Attachment.source == f"{prefix}{purpose.strip()}")
        stmt = stmt.order_by(Attachment.created_at.desc())
        rows = list((await session.execute(stmt)).scalars().all())
    return {"object": "list", "data": [_attachment_to_openai_file(r) for r in rows]}


@router.get("/files/{file_id}")
async def retrieve_openai_file(
    file_id: str,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> dict[str, Any]:
    """OpenAI-compatible `GET /v1/files/{file_id}`."""
    return _attachment_to_openai_file(await _get_owned_openai_file(file_id, principal))


@router.get("/files/{file_id}/content")
async def download_openai_file_content(
    file_id: str,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> Response:
    """OpenAI-compatible `GET /v1/files/{file_id}/content`."""
    att = await _get_owned_openai_file(file_id, principal)
    if not att.file_path:
        raise OpenAIAPIError(404, "File content unavailable.", code="file_not_found")
    storage = FileStorageManager()
    try:
        data = await asyncio.to_thread(storage.read_bytes, att.file_path)
    except FileNotFoundError as exc:
        raise OpenAIAPIError(404, "File content missing on disk.", code="file_not_found") from exc
    return Response(content=data, media_type=att.mime_type or "application/octet-stream")


@router.delete("/files/{file_id}")
async def delete_openai_file(
    file_id: str,
    principal: Annotated[AuthenticatedApiPrincipal, Depends(authenticate_openai_request)],
) -> dict[str, Any]:
    """OpenAI-compatible `DELETE /v1/files/{file_id}`."""
    att = await _get_owned_openai_file(file_id, principal)
    stored_path = att.file_path
    async with async_session_maker() as session:
        row = await session.get(Attachment, att.id)
        if row is not None:
            await session.delete(row)
            await session.flush()
            remaining = (
                await session.execute(
                    select(Attachment.id).where(Attachment.file_path == stored_path).limit(1)
                )
            ).scalar_one_or_none()
            await session.commit()
            if remaining is None and stored_path:
                storage = FileStorageManager()
                await asyncio.to_thread(storage.delete_file, stored_path)
    return {"id": f"file-{att.id}", "object": "file", "deleted": True}
