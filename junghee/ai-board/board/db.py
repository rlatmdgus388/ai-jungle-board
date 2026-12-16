"""SQLite 저장소: posts, comments, tags, post_tags + RAG chunk / 로그 테이블."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS post_tags (
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (post_id, tag_id)
);
-- RAG: 게시글 하나를 여러 chunk로 나누고 chunk마다 embedding 벡터를 저장
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedder TEXT NOT NULL,
    vector BLOB NOT NULL
);
-- MCP tool 호출 로그
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL,
    tool TEXT NOT NULL,
    input TEXT NOT NULL,
    ok INTEGER NOT NULL,
    output TEXT NOT NULL,
    duration_ms REAL NOT NULL
);
-- Agent 실행 로그 (실행 과정 전체를 JSON으로)
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    request TEXT NOT NULL,
    request_type TEXT NOT NULL,
    mode TEXT NOT NULL,
    final_answer TEXT NOT NULL,
    used_tools TEXT NOT NULL,
    trace TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ------------------------------------------------------------ posts
    def create_post(self, title: str, body: str, author: str, tags: list[str],
                    created_at: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO posts (title, body, author, created_at) VALUES (?, ?, ?, ?)",
            (title, body, author, created_at or now_iso()),
        )
        post_id = cur.lastrowid
        self._set_tags(post_id, tags)
        self.conn.commit()
        return post_id

    def _set_tags(self, post_id: int, tags: list[str]) -> None:
        for name in dict.fromkeys(t.strip() for t in tags if t and t.strip()):
            self.conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (name,))
            tag_id = self.conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()["id"]
            self.conn.execute("INSERT OR IGNORE INTO post_tags (post_id, tag_id) VALUES (?, ?)", (post_id, tag_id))

    def add_comment(self, post_id: int, author: str, body: str, created_at: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO comments (post_id, author, body, created_at) VALUES (?, ?, ?, ?)",
            (post_id, author, body, created_at or now_iso()),
        )
        self.conn.commit()
        return cur.lastrowid

    def tags_of(self, post_id: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT t.name FROM tags t JOIN post_tags pt ON pt.tag_id = t.id WHERE pt.post_id = ? ORDER BY t.name",
            (post_id,),
        ).fetchall()
        return [r["name"] for r in rows]

    def comments_of(self, post_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, author, body, created_at FROM comments WHERE post_id = ? ORDER BY created_at, id",
            (post_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_post(self, post_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not row:
            return None
        post = dict(row)
        post["tags"] = self.tags_of(post_id)
        post["comments"] = self.comments_of(post_id)
        return post

    def list_posts(self, keyword: str | None = None, tag: str | None = None,
                   date_from: str | None = None, date_to: str | None = None,
                   limit: int | None = None) -> list[dict]:
        sql = "SELECT p.*, (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id) AS comment_count FROM posts p WHERE 1=1"
        args: list = []
        if keyword:
            sql += " AND (p.title LIKE ? OR p.body LIKE ?)"
            args += [f"%{keyword}%", f"%{keyword}%"]
        if tag:
            sql += " AND p.id IN (SELECT pt.post_id FROM post_tags pt JOIN tags t ON t.id = pt.tag_id WHERE t.name = ?)"
            args.append(tag)
        if date_from:
            sql += " AND p.created_at >= ?"
            args.append(date_from)
        if date_to:
            sql += " AND p.created_at <= ?"
            args.append(date_to + "T23:59:59" if len(date_to) == 10 else date_to)
        sql += " ORDER BY p.created_at DESC, p.id DESC"
        if limit:
            sql += " LIMIT ?"
            args.append(limit)
        posts = [dict(r) for r in self.conn.execute(sql, args).fetchall()]
        for p in posts:
            p["tags"] = self.tags_of(p["id"])
        return posts

    def all_tags(self) -> list[str]:
        return [r["name"] for r in self.conn.execute("SELECT name FROM tags ORDER BY name").fetchall()]

    def count_posts(self) -> int:
        return self.conn.execute("SELECT COUNT(*) AS n FROM posts").fetchone()["n"]

    # ------------------------------------------------------------ chunks (RAG)
    def replace_chunks(self, post_id: int, embedder: str, rows: list[tuple[int, str, bytes]]) -> None:
        self.conn.execute("DELETE FROM chunks WHERE post_id = ?", (post_id,))
        self.conn.executemany(
            "INSERT INTO chunks (post_id, chunk_index, text, embedder, vector) VALUES (?, ?, ?, ?, ?)",
            [(post_id, i, text, embedder, vec) for i, text, vec in rows],
        )
        self.conn.commit()

    def all_chunks(self, embedder: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, post_id, chunk_index, text, vector FROM chunks WHERE embedder = ? ORDER BY post_id, chunk_index",
            (embedder,),
        ).fetchall()

    def chunk_count(self, embedder: str) -> int:
        return self.conn.execute("SELECT COUNT(*) AS n FROM chunks WHERE embedder = ?", (embedder,)).fetchone()["n"]

    # ------------------------------------------------------------ logs
    def log_tool_call(self, source: str, tool: str, input_: dict, ok: bool, output: dict, duration_ms: float) -> None:
        self.conn.execute(
            "INSERT INTO tool_calls (created_at, source, tool, input, ok, output, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now_iso(), source, tool, json.dumps(input_, ensure_ascii=False), int(ok),
             json.dumps(output, ensure_ascii=False)[:4000], duration_ms),
        )
        self.conn.commit()

    def recent_tool_calls(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM tool_calls ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def save_agent_run(self, request: str, request_type: str, mode: str, final_answer: str,
                       used_tools: list[str], trace: list[dict]) -> int:
        cur = self.conn.execute(
            "INSERT INTO agent_runs (created_at, request, request_type, mode, final_answer, used_tools, trace) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now_iso(), request, request_type, mode, final_answer,
             json.dumps(used_tools, ensure_ascii=False), json.dumps(trace, ensure_ascii=False, default=str)),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_agent_run(self, run_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        run = dict(row)
        run["used_tools"] = json.loads(run["used_tools"])
        run["trace"] = json.loads(run["trace"])
        return run
