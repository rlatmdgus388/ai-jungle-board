import json
import re
from typing import Annotated
from uuid import uuid4

from flask import current_app
from openai import APIError, AuthenticationError, RateLimitError
from pydantic import Field, StringConstraints

from board_tools import Body, PostId, ShortText, Tag, ToolInput, call_tool, excerpt, log_call, reference, tool_error
from db import get_db, timestamp
from rag import RAGResponseError, answer_question

MAX_TOOL_STEPS = 4
POST_NUMBER = re.compile(r"(?:/posts/|#)([0-9]{1,19})(?![0-9])|(?<![0-9])([0-9]{1,19})\s*번")
DUPLICATE_REQUEST = re.compile(r"중복|유사(?:한)?\s*(?:게시글|글)|같은\s*(?:게시글|질문)|올려도|새 글로 올")
WRITING_REQUEST = re.compile(r"제목|태그|글쓰기|본문 구조|작성 보조")
WRITING_COMMAND = re.compile(r"(?:제목|태그|본문 구조).*(?:추천|제안|만들어|작성해)")
PUBLISH_COMMAND = re.compile(
    r"(?:(?:이\s+)?(?:질문|글|초안)\s*(?:을|를|은|는)?\s*(?:(?:게시판에|새 글로)\s*)?"
    r"|(?:게시판에|새 글로)\s*)올려도.*$"
)


class AgentRequest(ToolInput):
    request: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    title: ShortText = ""
    body: Body = ""
    tags: list[Tag] = Field(default_factory=list, max_length=8)
    post_id: PostId | None = None


def classify(message):
    text = message.request
    if re.search(r"요약|정리|흐름", text) and (message.post_id or re.search(r"댓글", text) or POST_NUMBER.search(text)):
        return "thread_summary"
    if DUPLICATE_REQUEST.search(text):
        return "draft_check" if WRITING_REQUEST.search(text) else "duplicate_check"
    if WRITING_REQUEST.search(text) or re.search(r"초안|글을 써", text):
        return "writing_help"
    return "board_question"


def draft_fields(message):
    body = message.body
    if not body and not message.title:
        quoted = re.search(r'["“]([^"”]+)["”]', message.request)
        if quoted:
            body = quoted.group(1).strip()
        else:
            body = WRITING_COMMAND.split(message.request, maxsplit=1)[0]
            body = PUBLISH_COMMAND.sub("", body).strip(" .!?\n")
    return {"title": message.title, "body": body, "tags": message.tags}


def rag_result(question, api_key):
    try:
        return {"ok": True, "data": answer_question(question, api_key)}
    except AuthenticationError:
        return tool_error("rag_auth_failed", "OpenAI API 인증에 실패했습니다.")
    except RateLimitError:
        return tool_error("rag_rate_limited", "OpenAI API 사용 한도에 도달했습니다.")
    except (APIError, RAGResponseError):
        return tool_error("rag_upstream_failed", "OpenAI에서 RAG 답변을 생성하지 못했습니다.")


class AgentRun:
    def __init__(self, intent):
        self.id = uuid4().hex
        self.intent = intent
        self.steps = []
        self.issues = []
        self.seen = set()
        self.db = get_db()
        with self.db:
            self.db.execute("""
                INSERT INTO agent_runs (id, intent, status, steps, issues, started_at)
                VALUES (?, ?, 'running', '[]', '[]', ?)
            """, (self.id, intent, timestamp()))

    def call(self, name, **arguments):
        signature = (name, json.dumps(arguments, ensure_ascii=False, sort_keys=True))
        if len(self.steps) >= MAX_TOOL_STEPS:
            self.issues.append({"tool": name, "code": "step_limit", "message": "최대 도구 호출 횟수에 도달했습니다."})
            return None
        if signature in self.seen:
            self.issues.append({"tool": name, "code": "repeated_call", "message": "같은 인자의 도구 요청을 중단했습니다."})
            return None
        self.seen.add(signature)

        if name == "rag_ask":
            result = rag_result(arguments["question"], current_app.config["OPENAI_API_KEY"].strip())
            log_call(name, "agent", self.id, result)
        else:
            result = call_tool(name, arguments, origin="agent", run_id=self.id)

        step = {"tool": name, "status": "ok" if result["ok"] else "error"}
        if not result["ok"]:
            step["error_code"] = result["error"]["code"]
            self.issues.append({"tool": name, **result["error"]})
        self.steps.append(step)
        return result.get("data")

    def finish(self, result):
        if self.issues:
            status = "partial" if any(step["status"] == "ok" for step in self.steps) else "failed"
            details = "\n".join(
                f"- {issue['tool']} · {issue['message']}" if issue["tool"] else f"- {issue['message']}"
                for issue in self.issues
            )
            result["answer"] += "\n\n처리 중 확인한 문제\n" + details
        else:
            status = "completed"

        with self.db:
            self.db.execute("""
                UPDATE agent_runs SET status = ?, steps = ?, issues = ?, finished_at = ? WHERE id = ?
            """, (status, json.dumps(self.steps, ensure_ascii=False),
                  json.dumps(self.issues, ensure_ascii=False), timestamp(), self.id))
        return {
            "sources": [],
            **result,
            "run_id": self.id,
            "intent": self.intent,
            "status": status,
            "tools": list(dict.fromkeys(step["tool"] for step in self.steps)),
        }


def board_question(run, request):
    if current_app.config["OPENAI_API_KEY"].strip():
        result = run.call("rag_ask", question=request)
        if result and result["sources"]:
            return result

    keyword = re.sub(r"\s*(?:(?:설명한|다룬|관련된)\s*)?(?:게시글|글)을?\s*찾아\s*줘[.!?]?$", "", request)
    candidates = run.call("search_posts", keyword=keyword or request, limit=2)
    posts = []
    for candidate in (candidates or {}).get("posts", []):
        post = run.call("get_post", post_id=candidate["id"])
        if post:
            posts.append(post)
    if not posts:
        return {"answer": "게시판에서 질문에 답할 충분한 근거를 찾지 못했습니다."}

    lines = ["관련 게시글에서 발췌한 내용입니다."]
    for post in posts:
        lines.append(f"#{post['id']} {post['title']}\n{excerpt(post['body'], limit=240)}")
        for comment in post["comments"][:1]:
            lines.append(f"댓글 · {excerpt(comment['body'], limit=180)}")
    return {"answer": "\n\n".join(lines), "sources": [reference(post) for post in posts]}


def review_duplicates(run, fields):
    review = run.call("detect_duplicate", **fields)
    if review is None:
        return {"answer": "중복 여부를 확인하려면 작성한 제목이나 본문을 입력해 주세요."}

    matches = review["matches"]
    sources = []
    first_detail = None
    for match in matches[:2]:
        post = run.call("get_post", post_id=match["id"])
        if first_detail is None and post:
            first_detail = post
        sources.append(reference(post or match))

    level = review["duplicate_level"]
    if level == "high":
        answer = "기존 글과 제목 또는 본문이 많이 겹칩니다."
        recommendation = "관련 글에 댓글로 질문을 이어가 보세요."
    elif level == "possible":
        answer = "질문의 주제가 겹치는 글이 있습니다."
        recommendation = "기존 답변에 빠진 부분이라면 댓글로 질문하고, 다른 상황이나 실험을 다룬다면 새 글에 차이를 적어 주세요."
    else:
        answer = "검색한 범위에서는 내용이 크게 겹치는 글이 발견되지 않았습니다."
        recommendation = "새 글로 작성하고, 직접 확인한 내용이나 궁금한 지점을 함께 적어 주세요."
    if first_detail:
        answer += f"\n가장 가까운 글의 본문 · {excerpt(first_detail['body'], limit=180)}"

    return {"answer": answer, "sources": sources, "duplicate_level": level, "recommendation": recommendation}


def write_draft(run, fields):
    draft = run.call("create_post_draft", **fields)
    if draft is None:
        return {"answer": "제안할 제목이나 본문의 주제를 입력해 주세요."}
    return {"answer": "입력한 내용을 바탕으로 제목과 태그를 제안했습니다.", **draft}


def summary(run, message):
    post_id = message.post_id
    if post_id is None:
        match = POST_NUMBER.search(message.request)
        if match:
            post_id = int(match.group(1) or match.group(2))
    result = run.call("summarize_thread", post_id=post_id)
    return result or {"answer": "댓글 흐름을 요약할 게시글을 확인하지 못했습니다. 게시글 번호를 입력해 주세요."}


def run_agent(message):
    intent = classify(message)
    run = AgentRun(intent)
    try:
        if intent == "thread_summary":
            result = summary(run, message)
        elif intent == "board_question":
            result = board_question(run, message.request)
        else:
            fields = draft_fields(message)
            if intent == "writing_help":
                result = write_draft(run, fields)
            else:
                result = review_duplicates(run, fields)
                if intent == "draft_check":
                    draft = run.call("create_post_draft", **fields)
                    if draft:
                        result.update(draft)
    except Exception:
        current_app.logger.exception("Agent run failed: %s", run.id)
        run.issues.append({"tool": None, "code": "agent_internal_error", "message": "에이전트 실행 중 오류가 발생했습니다."})
        result = {"answer": "요청 처리를 완료하지 못했습니다."}
    return run.finish(result)
