import json

from board.tools import LOG_PATH, validate


def test_definitions_look_like_claude_tools(fast_services):
    defs = fast_services.tools.definitions()
    assert len(defs) >= 3
    for d in defs:
        assert set(d) == {"name", "description", "input_schema"}
        assert d["input_schema"]["type"] == "object"


def test_input_validation_errors(fast_services):
    out = fast_services.tools.call("search_posts", {"limit": 50, "foo": 1})
    assert out["ok"] is False and out["error"]["code"] == "INVALID_INPUT"
    assert any("foo" in d for d in out["error"]["details"])
    assert any("10 이하" in d for d in out["error"]["details"])
    out = fast_services.tools.call("get_post", {"post_id": "3"})
    assert out["error"]["code"] == "INVALID_INPUT"
    out = fast_services.tools.call("topic_report", {"date_from": "12/01"})
    assert out["error"]["code"] == "INVALID_INPUT"


def test_error_responses(fast_services):
    assert fast_services.tools.call("get_post", {"post_id": 9999})["error"]["code"] == "NOT_FOUND"
    assert fast_services.tools.call("no_such_tool", {})["error"]["code"] == "UNKNOWN_TOOL"
    out = fast_services.tools.call("search_posts", {})
    assert out["error"]["code"] == "INVALID_INPUT"


def test_calls_are_logged(fast_services):
    before = len(fast_services.db.recent_tool_calls(500))
    fast_services.tools.call("get_post", {"post_id": 1}, source="test")
    fast_services.tools.call("get_post", {"post_id": 9999}, source="test")
    logs = fast_services.db.recent_tool_calls(500)
    assert len(logs) == before + 2
    assert logs[0]["ok"] == 0 and logs[1]["ok"] == 1 and logs[0]["source"] == "test"
    last = json.loads(LOG_PATH.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert last["tool"] == "get_post" and last["ok"] is False


def test_tool_results(fast_services):
    t = fast_services.tools
    assert t.call("get_post", {"post_id": 1})["result"]["comments"]
    thread = t.call("summarize_thread", {"post_id": 23})["result"]
    assert thread["is_heated"] and len(thread["heated_comments"]) >= 2
    tags = t.call("suggest_tags", {"title": "TCP handshake가 왜 3번인가요", "body": "네트워크 질문"})["result"]["tags"]
    assert "네트워크" in tags or "TCP" in tags
    draft = t.call("create_post_draft", {"title": "TCP handshake 질문"})["result"]
    assert "## 질문" in draft["body"]
    rep = t.call("topic_report", {"date_from": "2026-12-08", "date_to": "2026-12-14"})["result"]
    assert rep["post_count"] > 0 and rep["top_tags"]
    filt = t.call("search_posts", {"tag": "운영체제", "limit": 3})["result"]
    assert filt["count"] == 3 and all("운영체제" in p["tags"] for p in filt["posts"])


def test_validator_unit():
    schema = {"type": "object", "properties": {"n": {"type": "integer", "minimum": 1}}, "required": ["n"],
              "additionalProperties": False}
    assert validate(schema, {"n": 2}) == []
    assert validate(schema, {}) and validate(schema, {"n": 0}) and validate(schema, {"n": True})
