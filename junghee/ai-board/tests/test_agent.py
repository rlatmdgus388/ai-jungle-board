"""Agent 루프 테스트. Claude 응답을 흉내 내는 가짜 LLM으로 안전장치를 확인한다."""
from types import SimpleNamespace as NS

import pytest

from board.agent import MAX_STEPS, Agent, classify


def tool_use(i, name, **inp):
    return NS(type="tool_use", id=f"tu_{i}", name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


class FakeClaude:
    """미리 정한 응답을 순서대로 돌려준다. 받은 messages를 기록해 tool_result가 잘 돌아왔는지 확인."""
    mode = "claude"
    model = "fake"

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def create(self, *, system, messages, tools=None, max_tokens=8000):
        self.calls.append({"system": system, "messages": list(messages), "tools": tools})
        content, stop = self.script.pop(0) if self.script else ([text("끝")], "end_turn")
        return NS(content=content, stop_reason=stop)

    def text(self, *, system, prompt, max_tokens=4000):
        return "요약"


def agent_with(svc, script):
    llm = FakeClaude(script)
    return Agent(svc.db, svc.tools, llm), llm


@pytest.mark.parametrize("req,expected", [
    ("프로세스와 스레드 차이를 설명한 글을 찾아줘", "qa"),
    ("이 질문을 새 글로 올려도 될까?", "duplicate"),
    ("제목과 태그를 추천해줘", "writing"),
    ("이 게시글 댓글 흐름을 정리해줘", "comment_summary"),
    ("논쟁이 심한 댓글이 있는지 봐줘", "moderation"),
    ("이번 주 많이 나온 주제를 알려줘", "weekly_report"),
])
def test_classify(req, expected):
    assert classify(req) == expected
    assert classify(req, has_draft=True) == "draft_review"


def test_tool_loop_and_tool_result_round_trip(fast_services):
    agent, llm = agent_with(fast_services, [
        ([text("검색해 볼게요"), tool_use(1, "search_posts", query="문맥 교환")], "tool_use"),
        ([tool_use(2, "get_post", post_id=6)], "tool_use"),
        ([text("[#6] 글에 따르면 TLB 비용이 추가됩니다.")], "end_turn"),
    ])
    run = agent.run("프로세스와 스레드 차이를 설명한 글을 찾아줘")
    assert run["mode"] == "claude" and run["stopped_by"] == "end_turn"
    assert run["used_tools"] == ["search_posts", "get_post"]
    assert "사용한 도구: search_posts, get_post" in run["answer"]
    # 두 번째 요청에 첫 tool_use에 대한 tool_result가 들어 있다
    last_user = llm.calls[1]["messages"][-1]["content"]
    assert last_user[0]["type"] == "tool_result" and last_user[0]["tool_use_id"] == "tu_1"
    # 요청 유형에 맞는 tool만 Claude에게 보여 준다
    assert {t["name"] for t in llm.calls[0]["tools"]} == {"search_posts", "get_post"}
    assert any(r["id"] == 6 and r["read"] for r in run["references"])
    assert fast_services.db.get_agent_run(run["run_id"])["trace"]


def test_duplicate_call_is_blocked(fast_services):
    agent, llm = agent_with(fast_services, [
        ([tool_use(1, "search_posts", query="DP")], "tool_use"),
        ([tool_use(2, "search_posts", query="DP")], "tool_use"),
        ([text("답")], "end_turn"),
    ])
    run = agent.run("DP 글 찾아줘")
    assert run["used_tools"] == ["search_posts"]
    assert run["failures"][0]["error"]["code"] == "DUPLICATE_CALL"
    blocked = llm.calls[2]["messages"][-1]["content"][0]
    assert blocked["is_error"] is True


def test_max_steps(fast_services):
    script = [([tool_use(i, "search_posts", query=f"q{i}")], "tool_use") for i in range(20)]
    agent, llm = agent_with(fast_services, script)
    run = agent.run("DP 글 찾아줘")
    assert run["stopped_by"] == "max_steps"
    assert len(llm.calls) == MAX_STEPS
    assert "최대 반복" in run["answer"]
    # 마지막 직전 단계에서 마무리하라는 안내를 보낸다
    assert any(b.get("type") == "text" and "마지막" in b.get("text", "")
               for b in llm.calls[-1]["messages"][-1]["content"])


def test_tool_failure_is_reported(fast_services):
    agent, _ = agent_with(fast_services, [
        ([tool_use(1, "get_post", post_id=9999)], "tool_use"),
        ([text("9999번 글은 없었습니다.")], "end_turn"),
    ])
    run = agent.run("9999번 게시글 내용 알려줘")
    assert run["failures"][0]["error"]["code"] == "NOT_FOUND"
    assert "실패한 도구 호출: get_post → NOT_FOUND" in run["answer"]


def test_not_allowed_tool_and_nudge(fast_services):
    agent, llm = agent_with(fast_services, [
        ([text("그냥 답할게요")], "end_turn"),                         # tool 없이 끝내려 함 → 한 번 되돌림
        ([tool_use(1, "topic_report")], "tool_use"),                  # qa 유형에서 허용 안 된 tool
        ([tool_use(2, "search_posts", query="BFS")], "tool_use"),
        ([text("[#17] 참고")], "end_turn"),
    ])
    run = agent.run("BFS DFS 차이 알려줘")
    assert run["steps"][0]["note"]
    assert run["failures"][0]["error"]["code"] == "TOOL_NOT_ALLOWED"
    assert run["used_tools"] == ["search_posts"]


def test_offline_agent_handles_all_types(fast_services):
    agent = fast_services.agent
    for req, rtype in [("이번 주 많이 나온 주제를 알려줘", "weekly_report"), ("논쟁이 심한 댓글이 있는지 봐줘", "moderation"),
                       ("23번 게시글 댓글 흐름을 정리해줘", "comment_summary"), ("TCP 3-way handshake 글 찾아줘", "qa")]:
        run = agent.run(req)
        assert run["request_type"] == rtype and run["used_tools"], req
    run = agent.run("", draft={"title": "프로세스 스레드 문맥 교환 비용", "body": "헷갈려요"})
    assert run["request_type"] == "draft_review"
    for section in ["## 중복 가능성", "## 관련 게시글", "## 제안", "## 개선된 제목", "## 추천 태그", "사용한 도구"]:
        assert section in run["answer"]
