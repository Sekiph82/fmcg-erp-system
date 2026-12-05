# Copyright 2023 LiveKit, Inc. (stream structure ported from livekit/agents tests/fake_llm.py, agents-main.zip)
# Copyright 2026 POVU (ERP relay)
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""The "LLM" of the voice session is the ERP: every caller turn goes to the ERP's grounded service agent and its answer is spoken
word for word. No model ever chooses ERP tools or invents an answer. When the ERP hands the call over, this stream emits a
`transfer_to_human` tool call so the agent moves the caller (LiveKit SIP) to the queue the ERP already put them in."""
from __future__ import annotations

import uuid
from typing import Any

from livekit.agents.llm import LLM, ChatChunk, ChatContext, ChoiceDelta, FunctionToolCall, LLMStream, Tool, ToolChoice
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, APIConnectOptions, NotGivenOr

from .erp import Erp


class ErpLLM(LLM):
    def __init__(self, erp: Erp, session_id: str) -> None:
        super().__init__()
        self.erp, self.session_id = erp, session_id

    @property
    def model(self) -> str:
        return "povu-erp-service-agent"

    def chat(self, *, chat_ctx: ChatContext, tools: list[Tool] | None = None,
             conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS, parallel_tool_calls: NotGivenOr[bool] = NOT_GIVEN,
             tool_choice: NotGivenOr[ToolChoice] = NOT_GIVEN, extra_kwargs: NotGivenOr[dict[str, Any]] = NOT_GIVEN) -> LLMStream:
        return ErpStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class ErpStream(LLMStream):
    def __init__(self, llm: ErpLLM, *, chat_ctx: ChatContext, tools: list[Tool], conn_options: APIConnectOptions) -> None:
        super().__init__(llm, chat_ctx=chat_ctx, tools=tools, conn_options=conn_options)
        self._erp_llm = llm

    async def _run(self) -> None:
        item = self.chat_ctx.items[-1] if self.chat_ctx.items else None
        if item is None or item.type != "message" or item.role != "user" or not item.text_content:
            return          # after a tool ran (its output was already spoken) or a system prompt: nothing more to say
        r = await self._erp_llm.erp.turn(self._erp_llm.session_id, item.text_content)
        self._send(delta=r["text"])
        if r.get("action") == "transfer":
            self._send(tool_calls=[FunctionToolCall(name="transfer_to_human", arguments="{}", call_id=f"erp-{uuid.uuid4().hex[:8]}")])

    def _send(self, *, delta: str | None = None, tool_calls: list[FunctionToolCall] | None = None) -> None:
        self._event_ch.send_nowait(ChatChunk(id=str(id(self)), delta=ChoiceDelta(role="assistant", content=delta, tool_calls=tool_calls or [])))
