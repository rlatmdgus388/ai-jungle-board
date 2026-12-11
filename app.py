import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from db import close_db, get_db, init_db, insert_comment, insert_post, serialize_post, timestamp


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
        db = get_db()
        row = db.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if row is None:
            return error("게시글을 찾을 수 없습니다.", 404, "post_not_found")
        post = serialize_post(row)
        post["comments"] = [dict(comment) for comment in db.execute("""
            SELECT id, author, body, created_at FROM comments WHERE post_id = ? ORDER BY id
        """, (post_id,))]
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
    @app.post("/api/agent/run")
    @app.post("/api/posts/<int:post_id>/summary")
    def ai_pending(post_id=None):
        # Replace each registered route with its AI handler when integrating.
        return error("AI 기능은 아직 연결되지 않았습니다.", 501, "ai_not_implemented")

    return app
