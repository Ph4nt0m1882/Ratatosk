"""Unified OpenAI-protocol bridge across Ratatosk subproviders (Google GenAI & OpenAI-compatible).

Powers `/v1/chat/completions`, `/v1/completions`, `/v1/responses`, `/v1/images/generations`,
`/v1/audio/speech`, and `/v1/audio/transcriptions|translations` with optional explicit
Ratatosk context enrichment (RAG, rules, persona, skills, web search) and full cost telemetry.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import mimetypes
import re
import time
import uuid
import wave
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

from google.genai import types

from ratatosk.core.api_keys import AuthenticatedApiPrincipal, OpenAIAPIError
from ratatosk.db.prompts import get_final_system_prompts
from ratatosk.db.usage import compute_model_cost_usd
from ratatosk.providers import provider as global_provider
from ratatosk.providers.customizations_context import build_rules_context_block
from ratatosk.providers.google.provider import GoogleProvider
from ratatosk.providers.openai_compatible.provider import (
    OpenAICompatibleProvider,
    _build_request_headers,
    build_openai_endpoint,
)
from ratatosk.providers.persona_context import build_persona_context_block
from ratatosk.providers.provider import BaseProvider
from ratatosk.providers.rag import build_rag_context_block
from ratatosk.providers.skills import build_skills_context_block

logger = logging.getLogger(__name__)

_DATA_URI_RE = re.compile(r"^data:([^;,]+);base64,(.+)$", re.DOTALL)

_SIZE_TO_ASPECT_RATIO: dict[str, str] = {
    "1024x1024": "1:1",
    "512x512": "1:1",
    "256x256": "1:1",
    "1792x1024": "16:9",
    "1536x1024": "3:2",
    "1024x1792": "9:16",
    "1024x1536": "2:3",
    "1280x960": "4:3",
    "960x1280": "3:4",
}

_OPENAI_TO_GEMINI_VOICE: dict[str, str] = {
    "alloy": "Kore",
    "ash": "Fenrir",
    "coral": "Aoede",
    "echo": "Puck",
    "fable": "Charon",
    "nova": "Aoede",
    "onyx": "Fenrir",
    "sage": "Kore",
    "shimmer": "Leda",
}

_GOOGLE_FINISH_MAP: dict[str, str] = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
}


@dataclass(slots=True)
class RatatoskEnrichmentOptions:
    """Explicit opt-in Ratatosk context options accepted on `/v1/chat/completions` & `/v1/responses`."""

    use_rag: bool = False
    use_rules: bool = False
    use_persona: bool = False
    use_skills: bool = False
    use_system_prompt: bool = False
    enable_web_search: bool = False
    rag_top_k: int = 5

    @property
    def any_enabled(self) -> bool:
        return any(
            (
                self.use_rag,
                self.use_rules,
                self.use_persona,
                self.use_skills,
                self.use_system_prompt,
                self.enable_web_search,
            )
        )


@dataclass(slots=True)
class OpenAIChatResult:
    completion_id: str
    created: int
    model: str
    provider: str
    content: str | None
    reasoning_content: str | None
    tool_calls: list[dict[str, Any]] | None
    finish_reason: str
    input_tokens: int
    output_tokens: int
    thoughts_tokens: int
    cost_usd: float | None = None

    def to_openai_dict(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.reasoning_content:
            msg["reasoning_content"] = self.reasoning_content
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        usage: dict[str, Any] = {
            "prompt_tokens": self.input_tokens,
            "completion_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
        }
        if self.thoughts_tokens > 0:
            usage["completion_tokens_details"] = {
                "reasoning_tokens": self.thoughts_tokens
            }
        return {
            "id": self.completion_id,
            "object": "chat.completion",
            "created": self.created,
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "message": msg,
                    "logprobs": None,
                    "finish_reason": self.finish_reason,
                }
            ],
            "usage": usage,
        }


# ==================== MODEL RESOLUTION & OPT-IN CONTEXT ====================


async def resolve_openai_model(
    model_id: str,
    principal: AuthenticatedApiPrincipal,
) -> tuple[BaseProvider, str, str]:
    """Resolve `(subprovider, clean_model, canonical_model_id)` and enforce model permissions."""
    raw = (model_id or "").strip()
    if not raw:
        raise OpenAIAPIError(
            400,
            "Missing required field 'model'.",
            error_type="invalid_request_error",
            code="missing_model",
            param="model",
        )
    try:
        sub_p, clean_model = await global_provider._get_provider_for_model(raw)
    except ValueError as exc:
        raise OpenAIAPIError(
            404,
            f"The model '{raw}' does not exist or its provider is inactive.",
            error_type="invalid_request_error",
            code="model_not_found",
            param="model",
        ) from exc

    canonical_id = (
        f"{sub_p.provider_id}/{clean_model}"
        if isinstance(sub_p, OpenAICompatibleProvider)
        else clean_model
    )
    principal.ensure_model_allowed(raw, sub_p.provider_id)
    principal.ensure_model_allowed(canonical_id, sub_p.provider_id)
    return sub_p, clean_model, canonical_id


async def resolve_model_for_task(
    requested_model: str | None,
    *,
    task: str,
    principal: AuthenticatedApiPrincipal,
) -> tuple[BaseProvider, str, str]:
    """Resolve explicit model or auto-pick the best allowed model supporting `task`."""
    if requested_model and requested_model.strip():
        return await resolve_openai_model(requested_model, principal)

    models = await global_provider.list_models(force_update=False)
    candidates = [
        m
        for m in models
        if task in (m.tasks or [])
        and principal.is_model_allowed(m.id, m.provider)
    ]
    candidates.sort(key=lambda m: (0 if m.is_recommended else 1, m.rank, m.id))
    if not candidates:
        raise OpenAIAPIError(
            404,
            f"No active model supporting task '{task}' is available for this API key.",
            error_type="invalid_request_error",
            code="model_not_found",
            param="model",
        )
    return await resolve_openai_model(candidates[0].id, principal)


def extract_latest_user_text(messages: Sequence[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = [
                str(p.get("text") or "").strip()
                for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            joined = "\n".join(p for p in parts if p)
            if joined:
                return joined
    return ""


async def build_ratatosk_enrichment_prompt(
    principal: AuthenticatedApiPrincipal,
    messages: Sequence[dict[str, Any]],
    opts: RatatoskEnrichmentOptions | None,
) -> str:
    """Build optional opt-in Ratatosk context (RAG, rules, persona, skills, system prompt)."""
    if opts is None or not opts.any_enabled:
        return ""
    if not principal.can_use_ratatosk_context:
        raise OpenAIAPIError(
            403,
            "Opt-in Ratatosk context enrichment is disabled on this virtual API card.",
            error_type="permission_error",
            code="ratatosk_context_disabled",
        )
    if opts.use_rag:
        principal.ensure_capability("capabilities.use_rag", "Knowledge base (RAG)")
    if opts.use_skills:
        principal.ensure_capability("capabilities.use_skills", "Agent Skills")
    if opts.enable_web_search:
        principal.ensure_capability("capabilities.web_search", "Web search")

    query = extract_latest_user_text(messages)
    uid = principal.user_id

    coros: list[tuple[str, Any]] = []
    if opts.use_system_prompt:
        coros.append(("sys", get_final_system_prompts()))
    if opts.use_persona and uid:
        coros.append(("persona", build_persona_context_block(uid, query)))
    if opts.use_rules:
        coros.append(("rules", build_rules_context_block(uid, query_text=query)))
    if opts.use_skills:
        coros.append(("skills", build_skills_context_block(uid)))
    if opts.use_rag and query:
        coros.append(
            ("rag", build_rag_context_block(uid, query, top_k=max(1, min(opts.rag_top_k, 15))))
        )

    if not coros:
        return ""

    results = await asyncio.gather(*(c for _, c in coros), return_exceptions=True)
    sections: list[str] = []
    for (tag, _), res in zip(coros, results):
        if isinstance(res, Exception):
            logger.debug("Opt-in Ratatosk context '%s' skipped: %s", tag, res)
            continue
        if tag == "rag" and isinstance(res, tuple):
            block = str(res[0] or "").strip()
        else:
            block = str(res or "").strip()
        if block:
            sections.append(block)
    return "\n\n".join(sections)


def _prepend_enrichment(
    messages: list[dict[str, Any]], enrichment: str
) -> list[dict[str, Any]]:
    if not enrichment:
        return list(messages)
    return [{"role": "system", "content": enrichment}, *messages]


# ==================== OPENAI <-> GOOGLE TRANSLATORS ====================


def _decode_image_url_to_google_part(url: str) -> dict[str, Any] | None:
    clean = (url or "").strip()
    if not clean:
        return None
    match = _DATA_URI_RE.match(clean)
    if match:
        mime, b64_data = match.group(1).strip(), match.group(2).strip()
        return {"inline_data": {"mime_type": mime, "data": base64.b64decode(b64_data)}}
    if clean.startswith(("http://", "https://")):
        mime = mimetypes.guess_type(clean)[0] or "image/jpeg"
        return {"file_data": {"mime_type": mime, "file_uri": clean}}
    return None


def _openai_messages_to_google(
    messages: Sequence[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    system_blocks: list[str] = []
    contents: list[dict[str, Any]] = []
    call_id_to_name: dict[str, str] = {}

    for msg in messages:
        role = str(msg.get("role") or "user").lower()
        raw_content = msg.get("content")

        if role in ("system", "developer"):
            if isinstance(raw_content, str) and raw_content.strip():
                system_blocks.append(raw_content.strip())
            elif isinstance(raw_content, list):
                txt = "\n".join(
                    str(p.get("text") or "")
                    for p in raw_content
                    if isinstance(p, dict) and p.get("type") == "text"
                ).strip()
                if txt:
                    system_blocks.append(txt)
            continue

        if role == "tool":
            call_id = str(msg.get("tool_call_id") or "")
            fn_name = str(msg.get("name") or call_id_to_name.get(call_id) or "tool")
            raw_str = (
                raw_content
                if isinstance(raw_content, str)
                else json.dumps(raw_content, ensure_ascii=False)
            )
            try:
                parsed = json.loads(raw_str)
                resp_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
            except Exception:  # noqa: BLE001
                resp_obj = {"result": raw_str}
            part = {"function_response": {"name": fn_name, "response": resp_obj}}
            if contents and contents[-1]["role"] == "user":
                contents[-1]["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
            continue

        parts: list[dict[str, Any]] = []
        if isinstance(raw_content, str) and raw_content:
            parts.append({"text": raw_content})
        elif isinstance(raw_content, list):
            for item in raw_content:
                if not isinstance(item, dict):
                    continue
                itype = item.get("type")
                if itype in ("text", "input_text"):
                    txt = str(item.get("text") or "")
                    if txt:
                        parts.append({"text": txt})
                elif itype == "image_url":
                    img_obj = item.get("image_url")
                    url = img_obj.get("url") if isinstance(img_obj, dict) else str(img_obj or "")
                    g_part = _decode_image_url_to_google_part(url)
                    if g_part:
                        parts.append(g_part)
                elif itype == "input_audio":
                    audio_obj = item.get("input_audio") or {}
                    b64_data = str(audio_obj.get("data") or "")
                    fmt = str(audio_obj.get("format") or "wav").lower()
                    if b64_data:
                        parts.append(
                            {
                                "inline_data": {
                                    "mime_type": f"audio/{fmt}",
                                    "data": base64.b64decode(b64_data),
                                }
                            }
                        )

        if role == "assistant":
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                tc_id = str(tc.get("id") or "")
                if tc_id and fn_name:
                    call_id_to_name[tc_id] = fn_name
                raw_args = fn.get("arguments")
                if isinstance(raw_args, str):
                    try:
                        args_dict = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        args_dict = {"raw": raw_args}
                elif isinstance(raw_args, dict):
                    args_dict = raw_args
                else:
                    args_dict = {}
                if fn_name:
                    parts.append({"function_call": {"name": fn_name, "args": args_dict}})
            if parts:
                contents.append({"role": "model", "parts": parts})
        else:
            contents.append({"role": "user", "parts": parts or [{"text": ""}]})

    system_instruction = "\n\n".join(system_blocks) if system_blocks else None
    return system_instruction, contents


def _build_google_chat_config(
    *,
    system_instruction: str | None,
    params: dict[str, Any],
    enable_web_search: bool = False,
) -> dict[str, Any]:
    cfg: dict[str, Any] = {"automatic_function_calling": {"disable": True}}
    if system_instruction:
        cfg["system_instruction"] = system_instruction
    if params.get("temperature") is not None:
        cfg["temperature"] = float(params["temperature"])
    if params.get("top_p") is not None:
        cfg["top_p"] = float(params["top_p"])
    max_tok = params.get("max_completion_tokens") or params.get("max_tokens")
    if max_tok is not None:
        cfg["max_output_tokens"] = int(max_tok)
    if params.get("seed") is not None:
        cfg["seed"] = int(params["seed"])
    stop = params.get("stop")
    if isinstance(stop, str) and stop:
        cfg["stop_sequences"] = [stop]
    elif isinstance(stop, list) and stop:
        cfg["stop_sequences"] = [str(s) for s in stop if s]

    resp_fmt = params.get("response_format")
    if isinstance(resp_fmt, dict):
        rtype = resp_fmt.get("type")
        if rtype == "json_object":
            cfg["response_mime_type"] = "application/json"
        elif rtype == "json_schema":
            schema_obj = resp_fmt.get("json_schema") or {}
            cfg["response_mime_type"] = "application/json"
            if isinstance(schema_obj.get("schema"), dict):
                cfg["response_json_schema"] = schema_obj["schema"]

    google_tools: list[Any] = []
    raw_tools = params.get("tools") or []
    func_decls: list[dict[str, Any]] = []
    for t in raw_tools:
        if not isinstance(t, dict) or t.get("type") != "function":
            continue
        fn = t.get("function") or {}
        if not fn.get("name"):
            continue
        decl: dict[str, Any] = {
            "name": str(fn["name"]),
            "description": str(fn.get("description") or ""),
        }
        if isinstance(fn.get("parameters"), dict):
            decl["parameters_json_schema"] = fn["parameters"]
        func_decls.append(decl)
    if func_decls:
        google_tools.append({"function_declarations": func_decls})
    if enable_web_search and not func_decls:
        google_tools.append({"google_search": {}})
    if google_tools:
        cfg["tools"] = google_tools

    tool_choice = params.get("tool_choice")
    if tool_choice is not None and func_decls:
        if tool_choice == "none":
            cfg["tool_config"] = {"function_calling_config": {"mode": "NONE"}}
        elif tool_choice == "required":
            cfg["tool_config"] = {"function_calling_config": {"mode": "ANY"}}
        elif tool_choice == "auto":
            cfg["tool_config"] = {"function_calling_config": {"mode": "AUTO"}}
        elif isinstance(tool_choice, dict):
            fn_name = (tool_choice.get("function") or {}).get("name")
            if fn_name:
                cfg["tool_config"] = {
                    "function_calling_config": {
                        "mode": "ANY",
                        "allowed_function_names": [str(fn_name)],
                    }
                }

    return cfg


def _map_google_finish_reason(raw_reason: Any, *, has_tool_calls: bool) -> str:
    if has_tool_calls:
        return "tool_calls"
    name = str(getattr(raw_reason, "name", raw_reason) or "").upper().split(".")[-1]
    return _GOOGLE_FINISH_MAP.get(name, "stop")


def _extract_google_parts(chunk: Any) -> tuple[str, str, list[dict[str, Any]], Any]:
    text_buf: list[str] = []
    think_buf: list[str] = []
    calls: list[dict[str, Any]] = []
    finish_raw = None

    cands = getattr(chunk, "candidates", None) or []
    first = cands[0] if cands else None
    if first is not None:
        finish_raw = getattr(first, "finish_reason", None)
        content = getattr(first, "content", None)
        for part in getattr(content, "parts", None) or []:
            is_thought = getattr(part, "thought", False) is True
            p_text = getattr(part, "text", None)
            if p_text:
                (think_buf if is_thought else text_buf).append(str(p_text))
            fc = getattr(part, "function_call", None)
            if fc is not None and getattr(fc, "name", None):
                raw_args = getattr(fc, "args", None) or {}
                calls.append(
                    {
                        "id": f"call_{uuid.uuid4().hex[:20]}",
                        "type": "function",
                        "function": {
                            "name": str(fc.name),
                            "arguments": json.dumps(
                                dict(raw_args) if isinstance(raw_args, dict) else raw_args,
                                ensure_ascii=False,
                            ),
                        },
                    }
                )
    return "".join(text_buf), "".join(think_buf), calls, finish_raw


def _build_upstream_oai_chat_body(
    remote_model: str,
    messages: list[dict[str, Any]],
    params: dict[str, Any],
    *,
    stream: bool,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": remote_model,
        "messages": messages,
        "stream": stream,
    }
    for field in (
        "temperature",
        "top_p",
        "max_tokens",
        "max_completion_tokens",
        "stop",
        "seed",
        "presence_penalty",
        "frequency_penalty",
        "tools",
        "tool_choice",
        "response_format",
        "reasoning_effort",
    ):
        if params.get(field) is not None:
            body[field] = params[field]
    if stream:
        body["stream_options"] = {"include_usage": True}
    return body


# ==================== CHAT COMPLETIONS (NON-STREAM & STREAM) ====================


async def run_openai_chat_completion(
    *,
    subprovider: BaseProvider,
    clean_model: str,
    canonical_model: str,
    messages: list[dict[str, Any]],
    params: dict[str, Any],
    enrichment_prompt: str = "",
    enable_web_search: bool = False,
) -> OpenAIChatResult:
    """Execute a non-streaming OpenAI chat completion against Google or an OpenAI-compatible subprovider."""
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())
    effective_messages = _prepend_enrichment(messages, enrichment_prompt)

    if isinstance(subprovider, OpenAICompatibleProvider):
        endpoint = build_openai_endpoint(subprovider.config.base_url, "chat/completions")
        headers = _build_request_headers(
            api_key=subprovider.config.api_key,
            extra_headers=subprovider.config.extra_headers,
        )
        headers["Content-Type"] = "application/json"
        body = _build_upstream_oai_chat_body(
            clean_model, effective_messages, params, stream=False
        )
        client, owns_client = subprovider._make_client(timeout_seconds=120.0)
        try:
            resp = await client.post(endpoint, headers=headers, json=body)
            if resp.status_code >= 400:
                raise OpenAIAPIError(
                    min(502, resp.status_code) if resp.status_code >= 500 else resp.status_code,
                    f"Upstream provider '{subprovider.provider_id}' error: {resp.text[:500]}",
                    error_type="server_error" if resp.status_code >= 500 else "invalid_request_error",
                )
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        usage = data.get("usage") or {}
        in_t = int(usage.get("prompt_tokens") or 0)
        out_t = int(usage.get("completion_tokens") or 0)
        th_t = int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
        in_usd = await subprovider.calcul_price_usd(canonical_model, in_t, is_input=True)
        out_usd = await subprovider.calcul_price_usd(canonical_model, out_t, is_input=False)
        return OpenAIChatResult(
            completion_id=str(data.get("id") or completion_id),
            created=int(data.get("created") or created),
            model=canonical_model,
            provider=subprovider.provider_id,
            content=msg.get("content"),
            reasoning_content=msg.get("reasoning_content") or msg.get("reasoning"),
            tool_calls=msg.get("tool_calls"),
            finish_reason=str(choice.get("finish_reason") or "stop"),
            input_tokens=in_t,
            output_tokens=out_t,
            thoughts_tokens=th_t,
            cost_usd=round(in_usd + out_usd, 8),
        )

    if isinstance(subprovider, GoogleProvider):
        sys_inst, g_contents = _openai_messages_to_google(effective_messages)
        g_cfg = _build_google_chat_config(
            system_instruction=sys_inst,
            params=params,
            enable_web_search=enable_web_search,
        )
        g_client = subprovider._get_client()
        response = await g_client.aio.models.generate_content(
            model=clean_model,
            contents=g_contents,
            config=g_cfg,
        )
        text, thoughts, calls, finish_raw = _extract_google_parts(response)
        usage = getattr(response, "usage_metadata", None)
        in_t = int(getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
        cand_t = int(getattr(usage, "candidates_token_count", 0) or 0) if usage else 0
        th_t = int(getattr(usage, "thoughts_token_count", 0) or 0) if usage else 0
        out_t = cand_t + th_t
        cost_usd = await compute_model_cost_usd(
            "google",
            clean_model,
            input_tokens=in_t,
            output_tokens=cand_t,
            thoughts_tokens=th_t,
        )
        return OpenAIChatResult(
            completion_id=completion_id,
            created=created,
            model=canonical_model,
            provider="google",
            content=text if (text or not calls) else None,
            reasoning_content=thoughts or None,
            tool_calls=calls or None,
            finish_reason=_map_google_finish_reason(finish_raw, has_tool_calls=bool(calls)),
            input_tokens=in_t,
            output_tokens=out_t,
            thoughts_tokens=th_t,
            cost_usd=cost_usd,
        )

    raise OpenAIAPIError(
        501,
        f"Provider '{subprovider.provider_id}' does not support OpenAI chat completions.",
        error_type="server_error",
    )


def _format_sse_chunk(
    *,
    completion_id: str,
    created: int,
    model: str,
    delta: dict[str, Any] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, Any] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": (
            []
            if (delta is None and finish_reason is None and usage is not None)
            else [
                {
                    "index": 0,
                    "delta": delta or {},
                    "logprobs": None,
                    "finish_reason": finish_reason,
                }
            ]
        ),
    }
    if usage is not None:
        payload["usage"] = usage
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def stream_openai_chat_completion(
    *,
    principal: AuthenticatedApiPrincipal,
    subprovider: BaseProvider,
    clean_model: str,
    canonical_model: str,
    messages: list[dict[str, Any]],
    params: dict[str, Any],
    enrichment_prompt: str = "",
    enable_web_search: bool = False,
    include_usage: bool = False,
    operation_type: str = "openai_api",
) -> AsyncIterator[str]:
    """Stream authentic OpenAI SSE `chat.completion.chunk` frames and log costs upon completion."""
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
    created = int(time.time())
    effective_messages = _prepend_enrichment(messages, enrichment_prompt)

    in_t = 0
    out_t = 0
    th_t = 0
    cand_t = 0

    try:
        if isinstance(subprovider, OpenAICompatibleProvider):
            endpoint = build_openai_endpoint(subprovider.config.base_url, "chat/completions")
            headers = _build_request_headers(
                api_key=subprovider.config.api_key,
                extra_headers=subprovider.config.extra_headers,
            )
            headers["Content-Type"] = "application/json"
            headers["Accept"] = "text/event-stream"
            body = _build_upstream_oai_chat_body(
                clean_model, effective_messages, params, stream=True
            )
            client, owns_client = subprovider._make_client(timeout_seconds=120.0)
            try:
                async with client.stream("POST", endpoint, headers=headers, json=body) as resp:
                    if resp.status_code >= 400:
                        err_txt = (await resp.aread()).decode("utf-8", errors="replace")[:500]
                        yield f"data: {json.dumps({'error': {'message': err_txt, 'type': 'server_error'}})}\n\n"
                        yield "data: [DONE]\n\n"
                        return

                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        u = chunk.get("usage")
                        if isinstance(u, dict):
                            in_t = int(u.get("prompt_tokens") or in_t)
                            out_t = int(u.get("completion_tokens") or out_t)
                            th_t = int(
                                (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
                                or th_t
                            )
                        chunk["id"] = completion_id
                        chunk["model"] = canonical_model
                        if not include_usage and not chunk.get("choices"):
                            continue
                        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            finally:
                if owns_client:
                    await client.aclose()

            yield "data: [DONE]\n\n"

        elif isinstance(subprovider, GoogleProvider):
            sys_inst, g_contents = _openai_messages_to_google(effective_messages)
            g_cfg = _build_google_chat_config(
                system_instruction=sys_inst,
                params=params,
                enable_web_search=enable_web_search,
            )
            g_client = subprovider._get_client()
            stream = await g_client.aio.models.generate_content_stream(
                model=clean_model,
                contents=g_contents,
                config=g_cfg,
            )

            sent_role = False
            tool_idx = 0
            finish_raw = None
            has_tools = False

            async for chunk in stream:
                usage = getattr(chunk, "usage_metadata", None)
                if usage is not None:
                    in_t = int(getattr(usage, "prompt_token_count", 0) or in_t)
                    cand_t = int(getattr(usage, "candidates_token_count", 0) or cand_t)
                    th_t = int(getattr(usage, "thoughts_token_count", 0) or th_t)

                text, thoughts, calls, f_raw = _extract_google_parts(chunk)
                if f_raw is not None:
                    finish_raw = f_raw

                delta: dict[str, Any] = {}
                if not sent_role:
                    delta["role"] = "assistant"
                    sent_role = True
                if thoughts:
                    delta["reasoning_content"] = thoughts
                if text:
                    delta["content"] = text
                if calls:
                    has_tools = True
                    delta["tool_calls"] = [
                        {"index": tool_idx + i, **c} for i, c in enumerate(calls)
                    ]
                    tool_idx += len(calls)

                if delta:
                    yield _format_sse_chunk(
                        completion_id=completion_id,
                        created=created,
                        model=canonical_model,
                        delta=delta,
                    )

            out_t = cand_t + th_t
            yield _format_sse_chunk(
                completion_id=completion_id,
                created=created,
                model=canonical_model,
                delta={},
                finish_reason=_map_google_finish_reason(
                    finish_raw, has_tool_calls=has_tools
                ),
            )
            if include_usage:
                u_obj: dict[str, Any] = {
                    "prompt_tokens": in_t,
                    "completion_tokens": out_t,
                    "total_tokens": in_t + out_t,
                }
                if th_t > 0:
                    u_obj["completion_tokens_details"] = {"reasoning_tokens": th_t}
                yield _format_sse_chunk(
                    completion_id=completion_id,
                    created=created,
                    model=canonical_model,
                    usage=u_obj,
                )
            yield "data: [DONE]\n\n"

    finally:
        if isinstance(subprovider, OpenAICompatibleProvider):
            in_usd = await subprovider.calcul_price_usd(canonical_model, in_t, is_input=True)
            out_usd = await subprovider.calcul_price_usd(canonical_model, out_t, is_input=False)
            cost_usd: float | None = round(in_usd + out_usd, 8)
            rec_out = out_t
        else:
            cost_usd = None
            rec_out = cand_t if cand_t > 0 else out_t

        await principal.record_cost(
            provider=subprovider.provider_id,
            model=canonical_model,
            operation_type=operation_type,
            input_tokens=in_t,
            output_tokens=rec_out,
            thoughts_tokens=th_t,
            cost_usd=cost_usd,
        )


# ==================== IMAGE GENERATION (`/v1/images/generations`) ====================


async def run_openai_image_generation(
    *,
    subprovider: BaseProvider,
    clean_model: str,
    canonical_model: str,
    prompt: str,
    n: int = 1,
    size: str | None = None,
    aspect_ratio: str | None = None,
    response_format: str = "b64_json",
    quality: str | None = None,
) -> tuple[dict[str, Any], int, int, int, float | None]:
    """Generate image(s) via Google GenAI or an OpenAI-compatible upstream and return `(openai_payload, in_t, out_t, th_t, cost_usd)`."""
    created = int(time.time())
    count = max(1, min(int(n or 1), 4))
    eff_ratio = aspect_ratio or _SIZE_TO_ASPECT_RATIO.get((size or "").strip(), "1:1")

    if isinstance(subprovider, OpenAICompatibleProvider):
        endpoint = build_openai_endpoint(subprovider.config.base_url, "images/generations")
        headers = _build_request_headers(
            api_key=subprovider.config.api_key,
            extra_headers=subprovider.config.extra_headers,
        )
        headers["Content-Type"] = "application/json"
        body: dict[str, Any] = {
            "model": clean_model,
            "prompt": prompt,
            "n": count,
            "response_format": response_format,
        }
        if size:
            body["size"] = size
        if quality:
            body["quality"] = quality
        client, owns_client = subprovider._make_client(timeout_seconds=120.0)
        try:
            resp = await client.post(endpoint, headers=headers, json=body)
            if resp.status_code >= 400:
                raise OpenAIAPIError(
                    min(502, resp.status_code) if resp.status_code >= 500 else resp.status_code,
                    f"Upstream image generation error: {resp.text[:500]}",
                )
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()
        return data, 0, 0, 0, 0.0

    if isinstance(subprovider, GoogleProvider):
        g_client = subprovider._get_client()
        images_b64: list[str] = []
        in_t = 0
        out_t = 0
        th_t = 0

        if clean_model.lower().startswith("imagen-"):
            resp = await g_client.aio.models.generate_images(
                model=clean_model,
                prompt=prompt,
                config=types.GenerateImagesConfig(
                    number_of_images=count,
                    aspect_ratio=eff_ratio,
                ),
            )
            for gen_img in getattr(resp, "generated_images", None) or []:
                img_obj = getattr(gen_img, "image", None)
                img_bytes = getattr(img_obj, "image_bytes", None)
                if img_bytes:
                    images_b64.append(base64.b64encode(bytes(img_bytes)).decode("ascii"))
            out_t = 1290 * len(images_b64)
        else:
            async def _gen_one():
                return await g_client.aio.models.generate_content(
                    model=clean_model,
                    contents=prompt,
                    config={
                        "response_modalities": ["IMAGE"],
                        "image_config": {"aspect_ratio": eff_ratio},
                        "automatic_function_calling": {"disable": True},
                    },
                )

            responses = await asyncio.gather(*(_gen_one() for _ in range(count)))
            for resp in responses:
                u = getattr(resp, "usage_metadata", None)
                if u is not None:
                    in_t += int(getattr(u, "prompt_token_count", 0) or 0)
                    out_t += int(getattr(u, "candidates_token_count", 0) or 0)
                    th_t += int(getattr(u, "thoughts_token_count", 0) or 0)
                for cand in getattr(resp, "candidates", None) or []:
                    for part in getattr(getattr(cand, "content", None), "parts", None) or []:
                        inline = getattr(part, "inline_data", None)
                        raw_d = getattr(inline, "data", None) if inline is not None else None
                        if raw_d:
                            raw_b = (
                                base64.b64decode(raw_d)
                                if isinstance(raw_d, str)
                                else bytes(raw_d)
                            )
                            images_b64.append(base64.b64encode(raw_b).decode("ascii"))
                            break

            if out_t == 0 and images_b64:
                out_t = 1290 * len(images_b64)

        if not images_b64:
            raise OpenAIAPIError(
                502,
                f"Model '{canonical_model}' did not return any image data.",
                error_type="server_error",
            )

        cost_usd = await compute_model_cost_usd(
            "google",
            clean_model,
            input_tokens=in_t,
            output_tokens=out_t,
            thoughts_tokens=th_t,
        )
        payload = {
            "created": created,
            "data": [{"b64_json": b64, "revised_prompt": prompt} for b64 in images_b64],
        }
        return payload, in_t, out_t, th_t, cost_usd

    raise OpenAIAPIError(
        501,
        f"Provider '{subprovider.provider_id}' does not support image generation.",
        error_type="server_error",
    )


# ==================== AUDIO SPEECH / TTS (`/v1/audio/speech`) ====================


def _pcm16_to_wav(pcm_bytes: bytes, *, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


async def run_openai_audio_speech(
    *,
    subprovider: BaseProvider,
    clean_model: str,
    canonical_model: str,
    input_text: str,
    voice: str = "alloy",
    response_format: str = "wav",
    speed: float = 1.0,
) -> tuple[bytes, str, int, int, float | None]:
    """Synthesize speech audio and return `(audio_bytes, media_type, in_t, out_t, cost_usd)`."""
    if isinstance(subprovider, OpenAICompatibleProvider):
        endpoint = build_openai_endpoint(subprovider.config.base_url, "audio/speech")
        headers = _build_request_headers(
            api_key=subprovider.config.api_key,
            extra_headers=subprovider.config.extra_headers,
        )
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "*/*"
        client, owns_client = subprovider._make_client(timeout_seconds=120.0)
        try:
            resp = await client.post(
                endpoint,
                headers=headers,
                json={
                    "model": clean_model,
                    "input": input_text,
                    "voice": voice,
                    "response_format": response_format,
                    "speed": speed,
                },
            )
            if resp.status_code >= 400:
                raise OpenAIAPIError(
                    min(502, resp.status_code) if resp.status_code >= 500 else resp.status_code,
                    f"Upstream TTS error: {resp.text[:500]}",
                )
            media = resp.headers.get("content-type") or f"audio/{response_format}"
            in_est = max(1, len(input_text) // 4)
            return resp.content, media, in_est, 0, None
        finally:
            if owns_client:
                await client.aclose()

    if isinstance(subprovider, GoogleProvider):
        g_client = subprovider._get_client()
        gemini_voice = _OPENAI_TO_GEMINI_VOICE.get(voice.strip().lower(), voice.strip() or "Kore")
        resp = await g_client.aio.models.generate_content(
            model=clean_model,
            contents=input_text,
            config={
                "response_modalities": ["AUDIO"],
                "speech_config": {
                    "voice_config": {
                        "prebuilt_voice_config": {"voice_name": gemini_voice}
                    }
                },
                "automatic_function_calling": {"disable": True},
            },
        )
        audio_bytes: bytes | None = None
        audio_mime = "audio/L16"
        for cand in getattr(resp, "candidates", None) or []:
            for part in getattr(getattr(cand, "content", None), "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                raw_d = getattr(inline, "data", None) if inline is not None else None
                if raw_d:
                    audio_bytes = (
                        base64.b64decode(raw_d) if isinstance(raw_d, str) else bytes(raw_d)
                    )
                    audio_mime = str(getattr(inline, "mime_type", None) or "audio/L16")
                    break
            if audio_bytes is not None:
                break

        if not audio_bytes:
            raise OpenAIAPIError(
                502,
                f"Model '{canonical_model}' did not return audio data.",
                error_type="server_error",
            )

        u = getattr(resp, "usage_metadata", None)
        in_t = int(getattr(u, "prompt_token_count", 0) or 0) if u else max(1, len(input_text) // 4)
        out_t = int(getattr(u, "candidates_token_count", 0) or 0) if u else 0
        cost_usd = await compute_model_cost_usd(
            "google", clean_model, input_tokens=in_t, output_tokens=out_t
        )

        is_pcm = any(k in audio_mime.lower() for k in ("l16", "pcm"))
        if is_pcm and response_format.lower() != "pcm":
            return _pcm16_to_wav(audio_bytes), "audio/wav", in_t, out_t, cost_usd
        media = "audio/pcm" if is_pcm else audio_mime
        return audio_bytes, media, in_t, out_t, cost_usd

    raise OpenAIAPIError(
        501,
        f"Provider '{subprovider.provider_id}' does not support text-to-speech.",
        error_type="server_error",
    )


# ==================== AUDIO TRANSCRIPTIONS & TRANSLATIONS ====================


async def run_openai_audio_transcription(
    *,
    subprovider: BaseProvider,
    clean_model: str,
    canonical_model: str,
    audio_bytes: bytes,
    filename: str,
    mime_type: str,
    translate: bool = False,
    language: str | None = None,
    prompt: str | None = None,
    temperature: float | None = None,
) -> tuple[str, int, int, float | None]:
    """Transcribe (or translate to English) audio via OpenAI-compatible upstream or Gemini multimodal."""
    if isinstance(subprovider, OpenAICompatibleProvider):
        sub_path = "audio/translations" if translate else "audio/transcriptions"
        endpoint = build_openai_endpoint(subprovider.config.base_url, sub_path)
        headers = _build_request_headers(
            api_key=subprovider.config.api_key,
            extra_headers=subprovider.config.extra_headers,
        )
        form_data: dict[str, Any] = {"model": clean_model, "response_format": "json"}
        if language and not translate:
            form_data["language"] = language
        if prompt:
            form_data["prompt"] = prompt
        if temperature is not None:
            form_data["temperature"] = str(temperature)

        client, owns_client = subprovider._make_client(timeout_seconds=120.0)
        try:
            resp = await client.post(
                endpoint,
                headers=headers,
                data=form_data,
                files={"file": (filename, audio_bytes, mime_type)},
            )
            if resp.status_code >= 400:
                raise OpenAIAPIError(
                    min(502, resp.status_code) if resp.status_code >= 500 else resp.status_code,
                    f"Upstream audio transcription error: {resp.text[:500]}",
                )
            text = str(resp.json().get("text") or "")
            return text, 0, max(1, len(text) // 4), 0.0
        finally:
            if owns_client:
                await client.aclose()

    if isinstance(subprovider, GoogleProvider):
        g_client = subprovider._get_client()
        if translate:
            instruction = (
                "Transcribe the following audio and translate it accurately into English. "
                "Output ONLY the English translation text without commentary."
            )
        else:
            lang_hint = f" The spoken language is {language}." if language else ""
            instruction = (
                f"Generate an accurate verbatim transcript of the following audio.{lang_hint} "
                "Output ONLY the transcript text without commentary or timestamps."
            )
        if prompt:
            instruction += f"\nContext hint: {prompt}"

        g_cfg: dict[str, Any] = {"automatic_function_calling": {"disable": True}}
        if temperature is not None:
            g_cfg["temperature"] = float(temperature)

        resp = await g_client.aio.models.generate_content(
            model=clean_model,
            contents=[
                {
                    "role": "user",
                    "parts": [
                        {"text": instruction},
                        {"inline_data": {"mime_type": mime_type, "data": audio_bytes}},
                    ],
                }
            ],
            config=g_cfg,
        )
        text = (getattr(resp, "text", None) or "").strip()
        u = getattr(resp, "usage_metadata", None)
        in_t = int(getattr(u, "prompt_token_count", 0) or 0) if u else 0
        out_t = int(getattr(u, "candidates_token_count", 0) or 0) if u else max(1, len(text) // 4)
        cost_usd = await compute_model_cost_usd(
            "google", clean_model, input_tokens=in_t, output_tokens=out_t
        )
        return text, in_t, out_t, cost_usd

    raise OpenAIAPIError(
        501,
        f"Provider '{subprovider.provider_id}' does not support audio transcription.",
        error_type="server_error",
    )
