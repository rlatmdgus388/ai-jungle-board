"""LLM 호출 래퍼 (Claude 또는 Gemini).

자격 증명(ANTHROPIC_API_KEY 등)이 없으면 offline 모드로 동작한다.
offline 모드에서는 RAG/Agent가 규칙 기반 대체 로직을 쓰므로 화면과 흐름은 그대로 확인할 수 있다.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")


def has_claude_credentials() -> bool:
    if os.getenv("LLM_MODE", "").lower() == "offline":
        return False
    if os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"):
        return True
    # `ant auth login`으로 만든 프로필
    return (Path.home() / ".config" / "anthropic").exists()


class ClaudeLLM:
    mode = "claude"

    def __init__(self, model: str = MODEL):
        import anthropic

        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model

    def create(self, *, system: str, messages: list, tools: list | None = None, max_tokens: int = 8000):
        """messages.create 한 번. 거절(refusal)되면 서버가 다른 모델로 자동 재시도하도록 fallback을 켠다."""
        kwargs = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if tools:
            kwargs["tools"] = tools
        return self.client.beta.messages.create(**kwargs)

    def text(self, *, system: str, prompt: str, max_tokens: int = 4000) -> str:
        resp = self.create(system=system, messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens)
        if resp.stop_reason == "refusal":
            return "(모델이 이 요청에 답하지 않았습니다.)"
        return "".join(b.text for b in resp.content if b.type == "text").strip()


class _Blocks(list):
    """Claude 응답의 content 블록 목록과 같은 모양. Gemini 원본 Content도 함께 들고 다닌다."""
    gemini = None


class GeminiLLM:
    """Gemini API를 Claude Messages API와 같은 모양으로 감싼 어댑터.

    Agent/RAG 코드는 Claude 형식(tool_use, tool_result 블록)만 알고 있으므로,
    여기서 요청은 Claude 형식 → Gemini 형식으로, 응답은 Gemini → Claude 형식으로 바꾼다.

        Claude                         Gemini
        system                     →   system_instruction
        tools[].input_schema       →   FunctionDeclaration.parameters_json_schema
        assistant: tool_use 블록    ←   model: function_call part
        user: tool_result 블록      →   user: function_response part
        stop_reason "tool_use"     ←   function_call이 있으면
    """

    mode = "gemini"

    def __init__(self, model: str | None = None):
        from google import genai
        from google.genai import types

        self.types = types
        self.client = genai.Client(api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
        self._ids = 0

    # ---- Claude 형식 → Gemini 형식
    def _contents(self, messages: list):
        t = self.types
        names: dict[str, str] = {}  # tool_use_id → tool 이름 (function_response에 이름이 필요)
        out = []
        for m in messages:
            content = m["content"]
            if m["role"] == "assistant":
                for b in content:
                    if getattr(b, "type", None) == "tool_use":
                        names[b.id] = b.name
                out.append(content.gemini)  # 모델이 준 원본 그대로 (thought_signature 보존)
                continue
            if isinstance(content, str):
                out.append(t.Content(role="user", parts=[t.Part(text=content)]))
                continue
            parts = []
            for b in content:
                if b["type"] == "text":
                    parts.append(t.Part(text=b["text"]))
                elif b["type"] == "tool_result":
                    try:
                        payload = json.loads(b["content"])
                    except ValueError:
                        payload = b["content"]
                    key = "error" if b.get("is_error") else "output"
                    parts.append(t.Part.from_function_response(name=names.get(b["tool_use_id"], "tool"),
                                                               response={key: payload}))
            out.append(t.Content(role="user", parts=parts))
        return out

    def create(self, *, system: str, messages: list, tools: list | None = None, max_tokens: int = 8000):
        t = self.types
        config = t.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),  # 루프는 우리 Agent가 돈다
            tools=[t.Tool(function_declarations=[
                t.FunctionDeclaration(name=x["name"], description=x["description"],
                                      parameters_json_schema=x["input_schema"]) for x in tools])] if tools else None,
        )
        resp = self._call(self._contents(messages), config)
        return self._to_claude(resp)

    def _call(self, contents, config, retries: int = 4):
        """무료 등급은 분당 호출 제한(429)이 있어서 잠깐 기다렸다가 다시 시도한다."""
        for attempt in range(retries + 1):
            try:
                return self.client.models.generate_content(model=self.model, contents=contents, config=config)
            except Exception as e:
                code = getattr(e, "code", None)
                if code in (429, 500, 503) and attempt < retries:
                    time.sleep(min(60, 5 * 2 ** attempt))
                    continue
                raise

    # ---- Gemini 형식 → Claude 형식
    def _to_claude(self, resp):
        cand = resp.candidates[0] if resp.candidates else None
        blocks = _Blocks()
        parts = (cand.content.parts if cand and cand.content and cand.content.parts else [])
        for p in parts:
            if p.function_call:
                self._ids += 1
                fc = p.function_call
                blocks.append(SimpleNamespace(type="tool_use", id=fc.id or f"gm_{self._ids}",
                                              name=fc.name, input=dict(fc.args or {})))
            elif p.text and not p.thought:
                blocks.append(SimpleNamespace(type="text", text=p.text))
        blocks.gemini = cand.content if cand and cand.content else self.types.Content(role="model", parts=[])
        reason = str(getattr(cand, "finish_reason", "") or "")
        if any(b.type == "tool_use" for b in blocks):
            stop = "tool_use"
        elif "MAX_TOKENS" in reason:
            stop = "max_tokens"
        elif any(k in reason for k in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")) or cand is None:
            stop = "refusal"
        else:
            stop = "end_turn"
        return SimpleNamespace(content=blocks, stop_reason=stop)

    def text(self, *, system: str, prompt: str, max_tokens: int = 4000) -> str:
        resp = self.create(system=system, messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens)
        if resp.stop_reason == "refusal":
            return "(모델이 이 요청에 답하지 않았습니다.)"
        return "".join(b.text for b in resp.content if b.type == "text").strip()


class OfflineLLM:
    """API 키가 없을 때 쓰는 자리표시자. 실제 생성은 하지 않는다."""

    mode = "offline"
    model = "offline-rules"


def make_llm():
    """LLM_PROVIDER(claude|gemini|offline)로 고른다. 지정이 없으면 키가 있는 쪽을 쓴다."""
    provider = os.getenv("LLM_PROVIDER", "").lower()
    if os.getenv("LLM_MODE", "").lower() == "offline" or provider == "offline":
        return OfflineLLM()
    has_gemini = bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
    order = ["gemini", "claude"] if provider == "gemini" or (has_gemini and provider != "claude") else ["claude", "gemini"]
    for name in order:
        try:
            if name == "claude" and has_claude_credentials():
                return ClaudeLLM()
            if name == "gemini" and has_gemini:
                return GeminiLLM()
        except Exception as e:  # SDK 문제 등
            print(f"[llm] {name} 초기화 실패: {e}", file=sys.stderr)
    return OfflineLLM()
