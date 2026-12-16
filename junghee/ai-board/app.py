"""Flask 웹 앱: 게시판 화면 4개 + REST API."""
from __future__ import annotations

import os

from flask import Flask, abort, jsonify, render_template, request

from board import create_services

app = Flask(__name__)
app.json.ensure_ascii = False
svc = None


def services():
    global svc
    if svc is None:
        svc = create_services()
    return svc


def bad_request(message: str, details: list | None = None):
    return jsonify({"ok": False, "error": {"code": "INVALID_INPUT", "message": message, "details": details or []}}), 400


# ------------------------------------------------------------------ 화면
@app.get("/")
def page_list():
    return render_template("list.html")


@app.get("/posts/<int:post_id>")
def page_detail(post_id):
    return render_template("detail.html", post_id=post_id)


@app.get("/write")
def page_write():
    return render_template("write.html")


@app.get("/assistant")
def page_assistant():
    return render_template("assistant.html")


# ------------------------------------------------------------------ 게시판 API
@app.get("/api/status")
def api_status():
    s = services()
    return jsonify({"llm_mode": s.llm.mode, "model": getattr(s.llm, "model", None),
                    "embedder": s.rag.embedder.name, "posts": s.db.count_posts(),
                    "chunks": s.db.chunk_count(s.rag.embedder.name), "relevance_rule": f"z ≥ {s.rag.embedder.min_z}"})


@app.get("/api/posts")
def api_posts():
    s = services()
    posts = s.db.list_posts(keyword=request.args.get("keyword") or None, tag=request.args.get("tag") or None)
    return jsonify({"posts": posts, "tags": s.db.all_tags()})


@app.get("/api/posts/<int:post_id>")
def api_post(post_id):
    post = services().db.get_post(post_id)
    if not post:
        abort(404)
    return jsonify(post)


@app.post("/api/posts")
def api_create_post():
    data = request.get_json(silent=True) or {}
    title, body = (data.get("title") or "").strip(), (data.get("body") or "").strip()
    author = (data.get("author") or "").strip() or "익명"
    tags = data.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    errors = [m for ok, m in [(title, "제목을 입력하세요"), (body, "본문을 입력하세요"),
                              (len(title) <= 200, "제목은 200자 이하"), (isinstance(tags, list), "tags는 배열")] if not ok]
    if errors:
        return bad_request("입력값이 올바르지 않습니다", errors)
    s = services()
    pid = s.db.create_post(title, body, author, [t for t in tags if t][:8])
    s.rag.index_post(pid)  # 새 글도 바로 검색되도록 색인
    return jsonify(s.db.get_post(pid)), 201


@app.post("/api/posts/<int:post_id>/comments")
def api_add_comment(post_id):
    s = services()
    if not s.db.get_post(post_id):
        abort(404)
    data = request.get_json(silent=True) or {}
    body = (data.get("body") or "").strip()
    if not body:
        return bad_request("댓글 내용을 입력하세요")
    s.db.add_comment(post_id, (data.get("author") or "").strip() or "익명", body)
    s.rag.index_post(post_id)  # 댓글도 RAG 문서에 포함되므로 다시 색인
    return jsonify(s.db.get_post(post_id)), 201


@app.post("/api/posts/<int:post_id>/summary")
def api_summary(post_id):
    return jsonify(services().tools.call("summarize_thread", {"post_id": post_id}, source="web:summary-button"))


# ------------------------------------------------------------------ AI API
@app.post("/api/rag/ask")
def api_rag_ask():
    data = request.get_json(silent=True) or {}
    q = (data.get("question") or "").strip()
    if not q:
        return bad_request("질문을 입력하세요")
    s = services()
    return jsonify(s.rag.answer(q, s.llm))


@app.post("/api/agent/run")
def api_agent_run():
    data = request.get_json(silent=True) or {}
    req = (data.get("request") or "").strip()
    draft = data.get("draft")
    if not req and not draft:
        return bad_request("요청 또는 초안을 입력하세요")
    return jsonify(services().agent.run(req, draft=draft, request_type=data.get("type")))


@app.get("/api/agent/runs/<int:run_id>")
def api_agent_run_log(run_id):
    run = services().db.get_agent_run(run_id)
    if not run:
        abort(404)
    return jsonify(run)


@app.get("/api/tools")
def api_tools():
    return jsonify(services().tools.definitions())


@app.post("/api/tools/<name>")
def api_tool_call(name):
    return jsonify(services().tools.call(name, request.get_json(silent=True) or {}, source="web:api"))


@app.get("/api/logs/tools")
def api_tool_logs():
    return jsonify(services().db.recent_tool_calls(int(request.args.get("limit", 50))))


if __name__ == "__main__":
    services()
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", 5016)), debug=False)
