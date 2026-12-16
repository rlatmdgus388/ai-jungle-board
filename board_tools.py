import re
import sqlite3
from collections import Counter
from datetime import date
from math import sqrt
from typing import Annotated

from flask import current_app
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from db import fetch_post, get_db, serialize_post, timestamp

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]
PostId = Annotated[int, Field(ge=1, le=2**63 - 1)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10000)]
DUPLICATE_CANDIDATE_SCORE = 0.15
DUPLICATE_HIGH_SCORE = 0.50


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchInput(ToolInput):
    keyword: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] | None = None
    tag: Tag | None = None
    date_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    date_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    limit: int = Field(default=5, ge=1, le=10)

    @model_validator(mode="after")
    def check_filters(self):
        if not any((self.keyword, self.tag, self.date_from, self.date_to)):
            raise ValueError("검색어, 태그, 기간 중 하나를 입력해 주세요.")
        start = date.fromisoformat(self.date_from) if self.date_from else None
        end = date.fromisoformat(self.date_to) if self.date_to else None
        if start and end and start > end:
            raise ValueError("시작일이 종료일보다 늦습니다.")
        return self


class PostInput(ToolInput):
    post_id: PostId


class DraftInput(ToolInput):
    title: ShortText = ""
    body: Body = ""
    tags: list[Tag] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def check_text(self):
        if not (self.title or self.body):
            raise ValueError("제목이나 본문을 입력해 주세요.")
        return self


class DuplicateInput(DraftInput):
    limit: int = Field(default=3, ge=1, le=10)


class ToolFailure(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def excerpt(text, limit=220):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def reference(post):
    return {"id": post["id"], "title": post["title"]}


def search_posts(args):
    rows = get_db().execute("""
        SELECT * FROM posts
        WHERE (? IS NULL OR date(created_at, '+9 hours') >= ?)
          AND (? IS NULL OR date(created_at, '+9 hours') <= ?)
        ORDER BY created_at DESC, id DESC
    """, (args.date_from, args.date_from, args.date_to, args.date_to))
    terms = set(words(args.keyword or ""))
    matches = []
    for row in rows:
        post = serialize_post(row)
        tags = [tag.casefold() for tag in post["tags"]]
        if args.tag and args.tag.casefold() not in tags:
            continue

        headline = " ".join([post["title"].casefold(), *tags])
        content = post["body"].casefold()
        rank = sum(3 if term in headline else int(term in content) for term in terms)
        if args.keyword and not rank:
            continue
        matches.append((rank, {
            **reference(post), "tags": post["tags"], "created_at": post["created_at"],
            "excerpt": excerpt(post["body"]),
        }))
    matches.sort(key=lambda match: match[0], reverse=True)
    return {"posts": [post for _, post in matches[:args.limit]]}


def get_post(args):
    post = fetch_post(args.post_id)
    if post is None:
        raise ToolFailure("post_not_found", "게시글을 찾을 수 없습니다.")
    return post


def summarize_thread(args):
    post = get_post(args)
    lines = [f"본문 요지 · {excerpt(post['body'])}"]
    comments = post["comments"]
    if comments:
        lines.append(f"댓글 흐름 · 전체 {len(comments)}개")
        for index, comment in enumerate(comments[:5], start=1):
            writer = excerpt(comment["author"], limit=40)
            lines.append(f"{index}. {writer} · {excerpt(comment['body'], limit=160)}")
        if len(comments) > 5:
            lines.append(f"나머지 {len(comments) - 5}개는 원문에서 확인할 수 있습니다.")
    else:
        lines.append("등록된 댓글이 없습니다.")
    return {"answer": "\n".join(lines), "sources": [reference(post)], "comment_count": len(comments)}


def trigram_counts(text):
    normalized = " ".join(words(text))
    return Counter(normalized[index:index + 3] for index in range(len(normalized) - 2))


def similar_posts(text, limit):
    vector = trigram_counts(text)
    query_words = {word for word in words(text) if len(word) >= 2}
    norm = sum(value**2 for value in vector.values())
    if not query_words:
        return []

    matches = []
    for row in get_db().execute("SELECT * FROM posts ORDER BY id"):
        post = serialize_post(row)
        candidate = " ".join([post["title"], post["body"], *post["tags"]])
        other = trigram_counts(candidate)
        other_norm = sum(value**2 for value in other.values())
        cosine = (sum(value * other[gram] for gram, value in vector.items())
                  / sqrt(norm * other_norm)) if norm and other_norm else 0.0
        candidate_words = set(words(candidate))
        coverage = len(query_words & candidate_words) / len(query_words)
        score = 0.75 * cosine + 0.25 * coverage
        if score >= DUPLICATE_CANDIDATE_SCORE:
            matches.append({
                **reference(post), "score": round(score, 4), "tags": post["tags"],
                "excerpt": excerpt(post["body"]),
            })
    return sorted(matches, key=lambda match: match["score"], reverse=True)[:limit]


def detect_duplicate(args):
    query = " ".join([args.title, args.body, *args.tags])
    matches = similar_posts(query, args.limit)
    level = "low"
    if matches:
        level = "high" if matches[0]["score"] >= DUPLICATE_HIGH_SCORE else "possible"
    return {"duplicate_level": level, "matches": matches}


def suggest_tags(args):
    text = " ".join([args.title, args.body])
    normalized = text.casefold()
    known = {}
    for row in get_db().execute("SELECT tags FROM posts ORDER BY id"):
        for tag in serialize_post(row)["tags"]:
            known.setdefault(tag.casefold(), tag)
    mentioned = [tag for key, tag in known.items() if key in normalized]
    related = [tag for post in similar_posts(text, 2) for tag in post["tags"]]
    selected = {}
    for tag in [*args.tags, *mentioned, *related]:
        selected.setdefault(tag.casefold(), tag)
    if not selected:
        selected["질문"] = "질문"
    return {"suggested_tags": list(selected.values())[:5]}


def create_post_draft(args):
    lines = re.split(r"(?<=[.!?。])\s+|\n+", args.body)
    sentences = [line.strip() for line in lines if line.strip()]
    substantive = [line for line in sentences if not re.search(r"올려도 될|새 글로 올릴", line)]
    title = args.title or next(iter(substantive or sentences), "")
    title = re.sub(r"^(질문\s*[:：]\s*|\[질문\]\s*)", "", title).strip()
    title = re.sub(r"(?:이|가|을|를)?\s+(?:아직\s+)?(?:헷갈립니다|궁금합니다|질문입니다)[.!?]?$", "", title)
    title = title.replace("차이를 공부했는데", "차이와").rstrip(" .!。")
    return {
        "suggested_title": excerpt(title or "학습 질문", limit=75),
        **suggest_tags(args),
        "outline": ["배경과 학습한 내용", "직접 확인한 내용 또는 예시", "구체적으로 궁금한 점"],
    }


TOOLS = {
    "search_posts": ("키워드, 태그, 작성 기간으로 게시글을 검색합니다.", SearchInput, search_posts),
    "get_post": ("게시글 ID로 본문과 댓글을 조회합니다.", PostInput, get_post),
    "summarize_thread": ("게시글과 댓글 흐름을 작성 순서대로 요약합니다.", PostInput, summarize_thread),
    "suggest_tags": ("제목과 본문에 맞는 태그를 추천합니다.", DraftInput, suggest_tags),
    "detect_duplicate": ("초안과 유사한 게시글을 찾고 중복 가능성을 평가합니다.", DuplicateInput, detect_duplicate),
    "create_post_draft": ("초안의 제목, 본문 구조, 태그를 제안합니다.", DraftInput, create_post_draft),
}


def tool_error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def log_call(name, origin, run_id, result):
    db = get_db()
    with db:
        db.execute("""
            INSERT INTO tool_call_logs (tool_name, origin, run_id, status, error_code, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (name, origin, run_id, "ok" if result["ok"] else "error",
              result.get("error", {}).get("code"), timestamp()))


def call_tool(name, arguments, *, origin="mcp", run_id=None):
    try:
        tool = TOOLS.get(name)
        if tool is None:
            raise ToolFailure("unknown_tool", "등록된 도구를 사용해 주세요.")
        _, schema, function = tool
        result = {"ok": True, "data": function(schema.model_validate(arguments))}
    except ValidationError as exc:
        details = exc.errors(include_input=False, include_context=False, include_url=False)
        fields = ", ".join(".".join(map(str, item["loc"])) or "검색 조건 또는 초안" for item in details)
        result = tool_error("invalid_arguments", f"도구 입력값을 확인해 주세요. ({fields})")
    except ToolFailure as exc:
        result = tool_error(exc.code, str(exc))
    except sqlite3.Error:
        current_app.logger.exception("Database error in board tool %s", name)
        result = tool_error("database_error", "게시판 데이터베이스에서 작업을 처리하지 못했습니다.")

    try:
        log_call(name, origin, run_id, result)
    except sqlite3.Error:
        current_app.logger.exception("Could not persist board tool log for %s", name)
        return tool_error("log_write_failed", "도구 실행 기록을 저장하지 못했습니다.")
    return result
