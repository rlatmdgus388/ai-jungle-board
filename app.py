import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from openai import APIError, AuthenticationError, RateLimitError
from werkzeug.exceptions import HTTPException

from board_agent import AgentRequest, run_agent
from db import close_db, fetch_post, get_db, init_db, insert_comment, insert_post, serialize_post, timestamp
from rag import RAGResponseError, answer_question


def error(message, status, code):
    return jsonify(error={"code": code, "message": message}), status


def json_object():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError("JSON 객체를 보내 주세요.")
    return payload


def required_text(payload, key, label, maximum):
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}을(를) 입력해 주세요.")
    value = value.strip()
    if len(value) > maximum:
        raise ValueError(f"{label}은(는) {maximum}자까지 입력할 수 있습니다.")
    return value


def parse_tags(payload):
    tags = payload.get("tags", [])
    if not isinstance(tags, list) or len(tags) > 8:
        raise ValueError("태그는 목록으로 최대 8개까지 입력해 주세요.")
    normalized = {}
    for tag in tags:
        if not isinstance(tag, str) or not 1 <= len(tag.strip()) <= 24:
            raise ValueError("각 태그는 1~24자로 입력해 주세요.")
        tag = tag.strip()
        normalized.setdefault(tag.casefold(), tag)
    return list(normalized.values())


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get("BOARD_DATABASE") or str(Path(app.instance_path) / "board.sqlite3"),
        MAX_CONTENT_LENGTH=256 * 1024,
        OPENAI_API_KEY=os.getenv("OPENAI_API_KEY", ""),
        OPENAI_EMBEDDING_MODEL=os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"),
        OPENAI_RAG_MODEL=os.getenv("OPENAI_RAG_MODEL", "gpt-4.1-mini"),
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()

    @app.errorhandler(HTTPException)
    def http_error(exc):
        if request.path.startswith("/api/"):
            response = exc.get_response()
            response.set_data(app.json.dumps({"error": {
                "code": exc.name.lower().replace(" ", "_"),
                "message": exc.description,
            }}))
            response.mimetype = "application/json"
            return response
        return exc

    @app.get("/")
    @app.get("/posts/new")
    @app.get("/posts/<int:post_id>")
    @app.get("/assistant")
    def page(post_id=None):
        return render_template("board.html")

    @app.get("/api/posts")
    def list_posts():
        rows = get_db().execute("""
            SELECT posts.id, posts.title, posts.author, posts.tags, posts.created_at,
                   COUNT(comments.id) AS comment_count
            FROM posts LEFT JOIN comments ON posts.id = comments.post_id
            GROUP BY posts.id
            ORDER BY posts.created_at DESC, posts.id DESC
        """).fetchall()
        return jsonify(posts=[serialize_post(row) for row in rows])

    @app.get("/api/posts/<int:post_id>")
    def get_post(post_id):
        post = fetch_post(post_id)
        if post is None:
            return error("게시글을 찾을 수 없습니다.", 404, "post_not_found")
        return jsonify(post)

    @app.post("/api/posts")
    def create_post():
        try:
            payload = json_object()
            post = {
                "title": required_text(payload, "title", "제목", 120),
                "body": required_text(payload, "body", "본문", 10000),
                "author": required_text(payload, "author", "작성자", 40),
                "tags": parse_tags(payload),
            }
        except ValueError as exc:
            return error(str(exc), 400, "invalid_input")

        db = get_db()
        post["created_at"] = timestamp()
        with db:
            post["id"] = insert_post(post, post["created_at"], db)
        return jsonify({**post, "comments": []}), 201

    @app.post("/api/posts/<int:post_id>/comments")
    def create_comment(post_id):
        try:
            payload = json_object()
            comment = {
                "author": required_text(payload, "author", "작성자", 40),
                "body": required_text(payload, "body", "댓글", 2000),
            }
        except ValueError as exc:
            return error(str(exc), 400, "invalid_input")

        db = get_db()
        comment["created_at"] = timestamp()
        with db:
            if db.execute("SELECT 1 FROM posts WHERE id = ?", (post_id,)).fetchone() is None:
                return error("게시글을 찾을 수 없습니다.", 404, "post_not_found")
            comment["id"] = insert_comment(post_id, comment, comment["created_at"], db)
        return jsonify(comment), 201

    @app.post("/api/rag/ask")
    def ask_rag():
        try:
            question = required_text(json_object(), "question", "질문", 2000)
        except ValueError as exc:
            return error(str(exc), 400, "invalid_input")

        api_key = app.config["OPENAI_API_KEY"].strip()
        if not api_key:
            return error("RAG를 사용하려면 서버에 OPENAI_API_KEY를 설정해 주세요.", 503, "rag_not_configured")

        try:
            return jsonify(answer_question(question, api_key))
        except AuthenticationError:
            return error("OpenAI 인증에 실패했습니다. 서버의 API 키를 확인해 주세요.", 502, "rag_auth_failed")
        except RateLimitError:
            return error("OpenAI API의 사용 한도에 도달했습니다. 잠시 후 다시 시도하거나 API 사용량을 확인해 주세요.", 503, "rag_rate_limited")
        except (APIError, RAGResponseError) as exc:
            app.logger.warning("RAG request failed: %s", type(exc).__name__)
            return error("AI 답변을 생성하지 못했습니다. 잠시 후 다시 시도해 주세요.", 502, "rag_upstream_failed")

    @app.post("/api/agent/run")
    def agent():
        try:
            message = AgentRequest.model_validate(json_object())
        except ValueError:
            return error("요청 문장, 제목, 본문, 태그 또는 게시글 ID를 확인해 주세요.", 400, "invalid_input")
        return jsonify(run_agent(message))

    @app.post("/api/posts/<int:post_id>/summary")
    def summarize_post(post_id):
        try:
            message = AgentRequest(request="이 게시글의 본문과 댓글 흐름을 요약해 주세요.", post_id=post_id)
        except ValueError:
            return error("게시글 ID를 확인해 주세요.", 400, "invalid_input")
        return jsonify(run_agent(message))

    return app
