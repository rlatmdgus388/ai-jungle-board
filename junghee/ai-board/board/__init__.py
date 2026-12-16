"""AI 게시판 도우미 핵심 모듈 묶음."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from .agent import Agent  # noqa: E402
from .db import Database  # noqa: E402
from .embeddings import make_embedder  # noqa: E402
from .llm import make_llm  # noqa: E402
from .rag import RagIndex  # noqa: E402
from .tools import ToolRegistry  # noqa: E402


@dataclass
class Services:
    db: Database
    rag: RagIndex
    llm: object
    tools: ToolRegistry
    agent: Agent


def seed_if_empty(db: Database, path: Path = ROOT / "data" / "seed_posts.json") -> int:
    if db.count_posts() > 0:
        return 0
    posts = json.loads(path.read_text(encoding="utf-8"))
    for p in posts:
        pid = db.create_post(p["title"], p["body"], p["author"], p["tags"], p["created_at"])
        for c in p.get("comments", []):
            db.add_comment(pid, c["author"], c["body"], c["created_at"])
    return len(posts)


def create_services(db_path: str | None = None, embedder: str | None = None, llm=None, source: str = "app") -> Services:
    db = Database(db_path or os.getenv("DB_PATH", str(ROOT / "data" / "board.db")))
    seed_if_empty(db)
    rag = RagIndex(db, make_embedder(embedder))
    rag.ensure_index()
    llm = llm or make_llm()
    tools = ToolRegistry(db, rag, llm, source=source)
    return Services(db, rag, llm, tools, Agent(db, tools, llm))
