import json
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if "db" not in g:
        connection = sqlite3.connect(current_app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        g.db = connection
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db():
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            author TEXT NOT NULL,
            tags TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY,
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS comments_post_id ON comments(post_id);
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS rag_embeddings (
            model TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            vector TEXT NOT NULL,
            PRIMARY KEY (model, content_hash)
        );
        CREATE TABLE IF NOT EXISTS tool_call_logs (
            id INTEGER PRIMARY KEY,
            tool_name TEXT NOT NULL,
            origin TEXT NOT NULL,
            run_id TEXT,
            status TEXT NOT NULL,
            error_code TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_runs (
            id TEXT PRIMARY KEY,
            intent TEXT NOT NULL,
            status TEXT NOT NULL,
            steps TEXT NOT NULL,
            issues TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT
        );
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM metadata WHERE key = 'seed_v1'").fetchone():
            return
        with current_app.open_resource("data/posts.json", mode="r") as file:
            seeds = json.load(file)
        for post in seeds:
            post_id = insert_post(post, post["created_at"], db)
            for comment in post["comments"]:
                insert_comment(post_id, comment, comment["created_at"], db)
        db.execute("INSERT INTO metadata (key) VALUES ('seed_v1')")


def insert_post(post, created_at, db):
    cursor = db.execute(
        "INSERT INTO posts (title, body, author, tags, created_at) VALUES (?, ?, ?, ?, ?)",
        (post["title"], post["body"], post["author"], json.dumps(post["tags"], ensure_ascii=False), created_at),
    )
    return cursor.lastrowid


def insert_comment(post_id, comment, created_at, db):
    cursor = db.execute(
        "INSERT INTO comments (post_id, author, body, created_at) VALUES (?, ?, ?, ?)",
        (post_id, comment["author"], comment["body"], created_at),
    )
    return cursor.lastrowid


def serialize_post(row):
    post = dict(row)
    post["tags"] = json.loads(post["tags"])
    return post


def fetch_post(post_id):
    db = get_db()
    row = db.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    if row is None:
        return None
    post = serialize_post(row)
    post["comments"] = [dict(comment) for comment in db.execute("""
        SELECT id, author, body, created_at FROM comments WHERE post_id = ? ORDER BY id
    """, (post_id,))]
    return post
