"""LLM HTTP simulator: Anthropic Messages, OpenAI Chat Completions and Gemini generateContent (M52 R-E20).

Request/response shapes follow the vendors' public API references:
- POST /v1/messages (Anthropic)  headers x-api-key, anthropic-version; body model, max_tokens, messages[, system]
  -> {id, type "message", role "assistant", model, content [{type "text", text}], stop_reason, usage {input_tokens, output_tokens}}
- POST /v1/chat/completions (OpenAI)  Bearer; body model, messages[, max_tokens, temperature]
  -> {id, object "chat.completion", model, choices [{index, message {role, content}, finish_reason}], usage {prompt_tokens, completion_tokens, total_tokens}}
- POST /v1beta/models/{model}:generateContent (Gemini)  x-goog-api-key; body contents [{role, parts [{text}]}][, systemInstruction, generationConfig]
  -> {candidates [{content {role "model", parts [{text}]}, finishReason "STOP"}], usageMetadata {promptTokenCount, candidatesTokenCount, totalTokenCount}}
Errors use each vendor's envelope (Anthropic {type "error", error {type, message}}, OpenAI {error {message, type, code}}, Gemini {error {code, message, status}}).

Fault injection: POST /_control/mode {"mode": "ok" | "rate_limit" | "timeout" | "malformed" | "server_error"} (sticky), POST /_control/reset.
POST /_control/reply {"text": ..., "when": "M52 x"} answers only requests whose body contains "M52 x" (without when: every request).
rate_limit answers 429 with Retry-After: 7. timeout sleeps `timeout_s` (default 2) so a client with a shorter timeout fails. Synthetic data only.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

ANTHROPIC_KEY, OPENAI_KEY, GEMINI_KEY = "sim-anthropic-key", "sim-openai-key", "sim-gemini-key"


def sim_settings(base: str) -> dict:
    base = base.rstrip("/")
    return {"ANTHROPIC_BASE_URL": base, "OPENAI_BASE_URL": base + "/v1", "GEMINI_BASE_URL": base,
            "ANTHROPIC_API_KEY": ANTHROPIC_KEY, "OPENAI_API_KEY": OPENAI_KEY, "GEMINI_API_KEY": GEMINI_KEY}


def make_app() -> FastAPI:
    app = FastAPI()
    state = {"mode": "ok", "timeout_s": 2.0, "reply": None, "keyed": {}}
    calls: list[dict] = []

    async def _fault(envelope: dict):
        mode = state["mode"]
        if mode == "rate_limit":
            return JSONResponse(envelope, status_code=429, headers={"Retry-After": "7"})
        if mode == "server_error":
            return JSONResponse(envelope, status_code=500)
        if mode == "timeout":
            await asyncio.sleep(state["timeout_s"])
        if mode == "malformed":
            return Response("<html>upstream gateway</html>", media_type="text/html")
        return None

    @app.post("/_control/mode")
    async def set_mode(body: dict):
        state["mode"] = body["mode"]
        state["timeout_s"] = float(body.get("timeout_s", 2.0))
        return {"ok": True}

    @app.post("/_control/reply")
    async def set_reply(body: dict):
        """Sticky scripted answer text (e.g. the JSON a prompt asks for); null restores the echo answer."""
        if body.get("when"):   # only for requests whose body contains `when`: parallel callers keep their own answer
            state["keyed"][body["when"]] = body.get("text")
        else:
            state["reply"] = body.get("text")
        return {"ok": True}

    def _reply(b: dict):
        raw = json.dumps(b, ensure_ascii=False)
        return next((t for w, t in reversed(list(state["keyed"].items())) if w in raw), None) or state["reply"]

    @app.post("/_control/reset")
    async def reset():
        state.update(mode="ok", timeout_s=2.0, reply=None, keyed={})
        calls.clear()
        return {"ok": True}

    @app.get("/_control/calls")
    async def get_calls():
        return calls

    @app.post("/v1/messages")
    async def anthropic(req: Request, x_api_key: str = Header(None), anthropic_version: str = Header(None)):
        b = await req.json()
        calls.append({"vendor": "anthropic", "body": b})
        if x_api_key != ANTHROPIC_KEY or not anthropic_version:
            return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}, status_code=401)
        if not b.get("model") or not b.get("max_tokens") or not b.get("messages"):
            return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "model, max_tokens and messages are required"}}, status_code=400)
        f = await _fault({"type": "error", "error": {"type": "rate_limit_error", "message": "rate limited"}})
        if f is not None:
            return f
        text = _reply(b) or "[sim-anthropic] " + str(b["messages"][-1]["content"])[:60]
        return {"id": "msg_sim01", "type": "message", "role": "assistant", "model": b["model"], "stop_reason": "end_turn", "stop_sequence": None,
                "content": [{"type": "text", "text": text}], "usage": {"input_tokens": 12, "output_tokens": 9}}

    @app.post("/v1/chat/completions")
    async def openai(req: Request, authorization: str = Header(None)):
        b = await req.json()
        calls.append({"vendor": "openai", "body": b})
        if authorization != f"Bearer {OPENAI_KEY}":
            return JSONResponse({"error": {"message": "Incorrect API key provided", "type": "invalid_request_error", "code": "invalid_api_key"}}, status_code=401)
        if not b.get("model") or not b.get("messages"):
            return JSONResponse({"error": {"message": "model and messages are required", "type": "invalid_request_error", "code": None}}, status_code=400)
        f = await _fault({"error": {"message": "Rate limit reached", "type": "requests", "code": "rate_limit_exceeded"}})
        if f is not None:
            return f
        text = _reply(b) or "[sim-openai] " + str(b["messages"][-1]["content"])[:60]
        return {"id": "chatcmpl-sim01", "object": "chat.completion", "created": 1790000000, "model": b["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 8, "total_tokens": 19}}

    @app.post("/v1beta/models/{model_action}")
    async def gemini(model_action: str, req: Request, x_goog_api_key: str = Header(None)):
        b = await req.json()
        calls.append({"vendor": "gemini", "model_action": model_action, "body": b})
        if not model_action.endswith(":generateContent"):
            return JSONResponse({"error": {"code": 404, "message": "method not found", "status": "NOT_FOUND"}}, status_code=404)
        if x_goog_api_key != GEMINI_KEY:
            return JSONResponse({"error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}}, status_code=400)
        if not b.get("contents"):
            return JSONResponse({"error": {"code": 400, "message": "contents is required", "status": "INVALID_ARGUMENT"}}, status_code=400)
        f = await _fault({"error": {"code": 429, "message": "Resource has been exhausted", "status": "RESOURCE_EXHAUSTED"}})
        if f is not None:
            return f
        text = _reply(b) or "[sim-gemini] " + str(b["contents"][-1]["parts"][0]["text"])[:60]
        return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP", "index": 0}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 7, "totalTokenCount": 17}}

    return app
