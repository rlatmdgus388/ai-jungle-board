import pytest

import app as webapp


@pytest.fixture()
def client(fast_services):
    webapp.svc = fast_services
    webapp.app.testing = True
    return webapp.app.test_client()


def test_seed_has_30_or_more_posts(client):
    data = client.get("/api/posts").get_json()
    assert len(data["posts"]) >= 30
    first = data["posts"][0]
    assert {"id", "title", "author", "tags", "created_at"} <= set(first)


def test_detail_includes_comments(client):
    post = client.get("/api/posts/1").get_json()
    assert post["comments"] and post["tags"]
    assert client.get("/api/posts/9999").status_code == 404


def test_create_post_and_comment_are_searchable(client, fast_services):
    res = client.post("/api/posts", json={"title": "Redis 퍼시스턴스 RDB vs AOF", "body": "둘의 차이가 궁금합니다",
                                          "author": "tester", "tags": ["redis", "DB"]})
    assert res.status_code == 201
    pid = res.get_json()["id"]
    res = client.post(f"/api/posts/{pid}/comments", json={"author": "a", "body": "AOF는 명령을 기록합니다"})
    assert res.status_code == 201 and len(res.get_json()["comments"]) == 1
    # 새 글은 바로 색인되어 검색된다
    hits = fast_services.rag.search("Redis 퍼시스턴스 RDB AOF", k=1)
    assert hits[0]["post_id"] == pid


def test_validation_errors(client):
    res = client.post("/api/posts", json={"title": "", "body": ""})
    assert res.status_code == 400
    err = res.get_json()["error"]
    assert err["code"] == "INVALID_INPUT" and err["details"]
    assert client.post("/api/posts/1/comments", json={"body": " "}).status_code == 400
    assert client.post("/api/rag/ask", json={}).status_code == 400


def test_pages_render(client):
    for path in ["/", "/posts/1", "/write", "/assistant"]:
        assert client.get(path).status_code == 200


def test_rag_and_agent_endpoints(client):
    r = client.post("/api/rag/ask", json={"question": "Pintos priority donation 회고"}).get_json()
    assert "answer" in r and "sources" in r
    run = client.post("/api/agent/run", json={"request": "이번 주 많이 나온 주제를 알려줘"}).get_json()
    assert run["request_type"] == "weekly_report" and "topic_report" in run["used_tools"]
    log = client.get(f"/api/agent/runs/{run['run_id']}").get_json()
    assert log["trace"] and log["used_tools"] == run["used_tools"]
