"""Gemini 어댑터 변환 테스트 (네트워크 없이 가짜 client로)."""
import json
from types import SimpleNamespace as NS

from google.genai import types

from board.llm import GeminiLLM


class FakeModels:
    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def generate_content(self, *, model, contents, config):
        self.requests.append({"contents": contents, "config": config})
        return self.responses.pop(0)


def reply(*parts, finish="STOP"):
    return NS(candidates=[NS(content=types.Content(role="model", parts=list(parts)), finish_reason=finish)])


def make(responses):
    llm = GeminiLLM.__new__(GeminiLLM)
    llm.types, llm.model, llm._ids = types, "fake", 0
    llm.client = NS(models=FakeModels(responses))
    return llm


def test_function_call_round_trip():
    llm = make([
        reply(types.Part(text="검색할게요"), types.Part.from_function_call(name="get_post", args={"post_id": 6})),
        reply(types.Part(text="[#6] 참고")),
    ])
    tools = [{"name": "get_post", "description": "글 조회",
              "input_schema": {"type": "object", "properties": {"post_id": {"type": "integer"}}}}]
    r1 = llm.create(system="sys", messages=[{"role": "user", "content": "6번 글"}], tools=tools)
    assert r1.stop_reason == "tool_use"
    call = [b for b in r1.content if b.type == "tool_use"][0]
    assert call.name == "get_post" and call.input == {"post_id": 6}

    messages = [{"role": "user", "content": "6번 글"}, {"role": "assistant", "content": r1.content},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call.id,
                                              "content": json.dumps({"ok": False}), "is_error": True}]}]
    r2 = llm.create(system="sys", messages=messages, tools=tools)
    assert r2.stop_reason == "end_turn" and r2.content[0].text == "[#6] 참고"

    sent = llm.client.models.requests[1]
    assert [c.role for c in sent["contents"]] == ["user", "model", "user"]
    fr = sent["contents"][2].parts[0].function_response
    assert fr.name == "get_post" and fr.response == {"error": {"ok": False}}  # 실패는 error 키로
    assert sent["config"].tools[0].function_declarations[0].name == "get_post"
    assert sent["config"].automatic_function_calling.disable is True


def test_stop_reasons():
    assert make([reply(types.Part(text="..."), finish="MAX_TOKENS")]).create(
        system="s", messages=[{"role": "user", "content": "q"}]).stop_reason == "max_tokens"
    assert make([reply(finish="SAFETY")]).create(
        system="s", messages=[{"role": "user", "content": "q"}]).stop_reason == "refusal"
