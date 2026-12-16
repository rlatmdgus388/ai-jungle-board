"""tool 결과 줄이기(fit_tool_result): 잘려도 올바른 JSON이고, 잘렸다는 사실이 남는지."""
import json

from board.agent import fit_tool_result


def test_short_result_is_unchanged():
    r = {"ok": True, "post": {"id": 6, "title": "프로세스와 스레드"}}
    assert json.loads(fit_tool_result(r)) == r


def test_long_body_is_shortened_but_json_stays_valid():
    r = {"ok": True, "post": {"id": 20, "title": "긴 회고", "body": "가" * 9000,
                              "comments": [{"author": "a", "body": "마지막 댓글"}]}}
    out = fit_tool_result(r, limit=6000)
    assert len(out) <= 6000
    data = json.loads(out)                       # 예전 방식([:6000])이면 여기서 깨짐
    assert data["_truncated"]["omitted"]         # 줄였다는 사실이 남는다
    assert "자 생략" in data["post"]["body"]       # 어디를 얼마나 줄였는지 표시
    assert data["post"]["comments"][0]["body"] == "마지막 댓글"   # 뒤쪽 댓글이 사라지지 않는다


def test_long_list_drops_tail_items_with_marker():
    r = {"ok": True, "results": [{"id": i, "title": f"글 {i}", "snippet": "내용" * 40} for i in range(200)]}
    out = fit_tool_result(r, limit=6000)
    data = json.loads(out)
    assert len(out) <= 6000
    assert any(isinstance(x, str) and "항목 생략" in x for x in data["results"])


def test_old_slicing_would_have_broken_json():
    """회귀 확인용: 예전 코드가 왜 문제였는지 남겨 둔다."""
    r = {"ok": True, "post": {"body": "가" * 9000, "comments": [{"body": "댓글"}]}}
    old = json.dumps(r, ensure_ascii=False)[:6000]
    try:
        json.loads(old)
        broken = False
    except ValueError:
        broken = True
    assert broken
