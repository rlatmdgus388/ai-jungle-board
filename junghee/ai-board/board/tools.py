"""게시판 기능을 AI가 호출할 수 있는 tool로 포장한다.

tool 하나 = 이름 + 설명 + 입력 JSON 스키마 + 실제 함수.
call() 한 곳에서 입력 검증 → 실행 → 오류 응답 → 호출 로그를 모두 처리한다.
같은 registry를 MCP 서버(mcp_server.py)와 Agent(agent.py)가 함께 쓴다.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "tool_calls.jsonl"

# 댓글에서 논쟁 신호로 볼 표현 (운영자 보조용 단순 규칙)
HEATED_MARKERS = ["핑계", "심하", "말도 안", "동의 못", "틀렸", "아니라고", "무슨 소리", "미안한데", "세게"]


class ToolError(Exception):
    def __init__(self, code: str, message: str, details: list | None = None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or []


# ---------------------------------------------------------------- 입력 검증
def validate(schema: dict, data) -> list[str]:
    """필요한 만큼만 구현한 JSON Schema 검증기 (type, required, enum, 범위, 길이, pattern, additionalProperties)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["입력은 JSON 객체여야 합니다"]
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in data or data[key] in (None, ""):
            errors.append(f"'{key}'는 필수입니다")
    if schema.get("additionalProperties") is False:
        for key in data:
            if key not in props:
                errors.append(f"알 수 없는 입력 '{key}'")
    for key, rule in props.items():
        if key not in data or data[key] is None:
            continue
        v, t = data[key], rule.get("type")
        if t == "integer" and (not isinstance(v, int) or isinstance(v, bool)):
            errors.append(f"'{key}'는 정수여야 합니다")
            continue
        if t == "string" and not isinstance(v, str):
            errors.append(f"'{key}'는 문자열이어야 합니다")
            continue
        if t == "array" and not isinstance(v, list):
            errors.append(f"'{key}'는 배열이어야 합니다")
            continue
        if "enum" in rule and v not in rule["enum"]:
            errors.append(f"'{key}'는 {rule['enum']} 중 하나여야 합니다")
        if "minimum" in rule and v < rule["minimum"]:
            errors.append(f"'{key}'는 {rule['minimum']} 이상이어야 합니다")
        if "maximum" in rule and v > rule["maximum"]:
            errors.append(f"'{key}'는 {rule['maximum']} 이하여야 합니다")
        if "minLength" in rule and len(v) < rule["minLength"]:
            errors.append(f"'{key}'는 {rule['minLength']}자 이상이어야 합니다")
        if "maxLength" in rule and len(v) > rule["maxLength"]:
            errors.append(f"'{key}'는 {rule['maxLength']}자 이하여야 합니다")
        if "pattern" in rule and isinstance(v, str) and not re.match(rule["pattern"], v):
            errors.append(f"'{key}' 형식이 올바르지 않습니다 (예: 2026-12-14)")
        if t == "array" and "items" in rule:
            for item in v:
                if rule["items"].get("type") == "string" and not isinstance(item, str):
                    errors.append(f"'{key}'의 항목은 문자열이어야 합니다")
                    break
    return errors


def obj(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


class ToolRegistry:
    def __init__(self, db, rag, llm, source: str = "app"):
        self.db, self.rag, self.llm, self.source = db, rag, llm, source
        self.tools = {
            "search_posts": (self.search_posts, "게시글을 검색한다. query는 의미 기반(embedding) 검색, tag와 날짜 범위로 거를 수 있다. "
                             "비슷한 질문이 이미 있는지, 어떤 글이 있는지 찾을 때 가장 먼저 쓴다.",
                             obj({"query": {"type": "string", "minLength": 1, "maxLength": 300, "description": "검색할 내용"},
                                  "tag": {"type": "string", "maxLength": 40, "description": "이 태그가 달린 글만"},
                                  "date_from": {"type": "string", "pattern": DATE_RE, "description": "YYYY-MM-DD 이후 글만"},
                                  "date_to": {"type": "string", "pattern": DATE_RE, "description": "YYYY-MM-DD 이전 글만"},
                                  "limit": {"type": "integer", "minimum": 1, "maximum": 10, "description": "최대 개수 (기본 5)"}},
                                 [])),
            "get_post": (self.get_post, "게시글 ID로 본문, 태그, 댓글 전체를 조회한다. 검색 결과 중 자세히 봐야 할 글이 있을 때 쓴다.",
                         obj({"post_id": {"type": "integer", "minimum": 1, "description": "게시글 번호"}}, ["post_id"])),
            "summarize_thread": (self.summarize_thread, "게시글과 댓글 흐름을 요약하고, 댓글 사이 논쟁 신호(서로 반박하거나 말이 세진 댓글)를 표시한다.",
                                 obj({"post_id": {"type": "integer", "minimum": 1}}, ["post_id"])),
            "suggest_tags": (self.suggest_tags, "제목과 본문을 보고 게시판에서 이미 쓰는 태그 중 어울리는 것을 추천한다.",
                             obj({"title": {"type": "string", "minLength": 2, "maxLength": 200},
                                  "body": {"type": "string", "maxLength": 5000},
                                  "max_tags": {"type": "integer", "minimum": 1, "maximum": 5}}, ["title"])),
            "detect_duplicate": (self.detect_duplicate, "새 글 초안과 비슷한 기존 게시글을 찾아 중복 가능성(높음/중간/낮음)을 판단한다.",
                                 obj({"title": {"type": "string", "minLength": 2, "maxLength": 200},
                                      "body": {"type": "string", "maxLength": 5000}}, ["title"])),
            "create_post_draft": (self.create_post_draft, "질문 초안을 게시판 형식(상황/시도한 것/질문) 초안으로 구조화하고 추천 태그를 붙인다.",
                                  obj({"title": {"type": "string", "minLength": 2, "maxLength": 200},
                                       "body": {"type": "string", "maxLength": 5000}}, ["title"])),
            "topic_report": (self.topic_report, "기간 안에 올라온 글의 태그별 개수와 댓글이 많은 글을 집계한다. 주간 리포트에 쓴다.",
                             obj({"date_from": {"type": "string", "pattern": DATE_RE},
                                  "date_to": {"type": "string", "pattern": DATE_RE}}, [])),
        }

    # ------------------------------------------------------------ 공통 진입점
    def definitions(self, names: list[str] | None = None) -> list[dict]:
        """Claude API tools 형식 (MCP tools/list 결과와 같은 정보)."""
        return [{"name": n, "description": d, "input_schema": s}
                for n, (_, d, s) in self.tools.items() if names is None or n in names]

    def call(self, name: str, args: dict | None, source: str | None = None) -> dict:
        start = time.perf_counter()
        args = args or {}
        try:
            if name not in self.tools:
                raise ToolError("UNKNOWN_TOOL", f"'{name}' tool은 없습니다", list(self.tools))
            fn, _, schema = self.tools[name]
            errors = validate(schema, args)
            if errors:
                raise ToolError("INVALID_INPUT", "입력값이 올바르지 않습니다", errors)
            out = {"ok": True, "tool": name, "result": fn(**args)}
        except ToolError as e:
            out = {"ok": False, "tool": name, "error": {"code": e.code, "message": e.message, "details": e.details}}
        except Exception as e:  # 예상 못 한 오류도 실패 응답으로 바꿔 돌려준다
            out = {"ok": False, "tool": name, "error": {"code": "INTERNAL_ERROR", "message": str(e), "details": []}}
        ms = round((time.perf_counter() - start) * 1000, 1)
        self._log(source or self.source, name, args, out, ms)
        return out

    def _log(self, source, name, args, out, ms):
        self.db.log_tool_call(source, name, args, out["ok"], out, ms)
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"source": source, "tool": name, "input": args, "ok": out["ok"],
                                "error": out.get("error"), "ms": ms}, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------ tool 구현
    def _brief(self, p: dict, score: float | None = None) -> dict:
        item = {"id": p["id"], "title": p["title"], "author": p["author"], "tags": p["tags"],
                "created_at": p["created_at"], "comment_count": p.get("comment_count", len(p.get("comments", [])))}
        if score is not None:
            item["score"] = score
        return item

    def search_posts(self, query=None, tag=None, date_from=None, date_to=None, limit=5):
        if not (query or tag or date_from or date_to):
            raise ToolError("INVALID_INPUT", "query, tag, date_from, date_to 중 하나는 있어야 합니다")
        if query:
            hits = self.rag.search(query, k=max(limit * 3, 10))
            results = []
            for h in hits:
                p = self.db.get_post(h["post_id"])
                if tag and tag not in p["tags"]:
                    continue
                if date_from and p["created_at"][:10] < date_from:
                    continue
                if date_to and p["created_at"][:10] > date_to:
                    continue
                item = self._brief(p, h["score"])
                item["z"] = h["z"]
                item["relevant"] = h["relevant"]
                results.append(item)
            results = results[:limit]
            return {"mode": "semantic", "relevance_rule": f"z ≥ {self.rag.embedder.min_z}",
                    "count": len(results), "posts": results}
        posts = self.db.list_posts(tag=tag, date_from=date_from, date_to=date_to, limit=limit)
        return {"mode": "filter", "count": len(posts), "posts": [self._brief(p) for p in posts]}

    def get_post(self, post_id):
        post = self.db.get_post(post_id)
        if not post:
            raise ToolError("NOT_FOUND", f"{post_id}번 게시글이 없습니다")
        return post

    def summarize_thread(self, post_id):
        post = self.get_post(post_id)
        heated = [c for c in post["comments"] if any(m in c["body"] for m in HEATED_MARKERS)]
        if self.llm.mode != "offline":
            thread = "\n".join(f"- {c['author']}: {c['body']}" for c in post["comments"]) or "(댓글 없음)"
            summary = self.llm.text(
                system="게시글과 댓글 흐름을 3~5줄로 요약한다. 의견이 갈렸다면 각 입장을 공정하게 정리한다.",
                prompt=f"제목: {post['title']}\n본문: {post['body']}\n댓글:\n{thread}", max_tokens=2000)
        else:
            parts = [f"질문: {post['body'][:120]}"]
            parts += [f"{c['author']}: {c['body'][:80]}" for c in post["comments"]]
            summary = "\n".join(parts)
        return {"post_id": post_id, "title": post["title"], "comment_count": len(post["comments"]),
                "summary": summary,
                "heated_comments": [{"author": c["author"], "body": c["body"]} for c in heated],
                "is_heated": len(heated) >= 2}

    def suggest_tags(self, title, body="", max_tags=3):
        text = f"{title}\n{body}"
        vocab = self.db.all_tags()
        score: Counter = Counter()
        for h in self.rag.search(text, k=5):
            if h["relevant"]:
                for t in h["tags"]:
                    score[t] += h["score"]
        lowered = text.lower()
        for t in vocab:  # 본문에 태그 이름이 직접 등장하면 가산점
            if len(t) >= 2 and t.lower() in lowered:
                score[t] += 0.5
        tags = [t for t, _ in score.most_common(max_tags)]
        return {"tags": tags, "candidates": [{"tag": t, "score": round(s, 3)} for t, s in score.most_common(8)]}

    def detect_duplicate(self, title, body=""):
        hits = self.rag.search(f"{title}\n{body}", k=5)
        emb = self.rag.embedder
        def level(z):
            return "높음" if z >= emb.duplicate_high_z else "중간" if z >= emb.duplicate_mid_z else "낮음"
        cands = [{"id": h["post_id"], "title": h["title"], "score": h["score"], "z": h["z"], "level": level(h["z"])}
                 for h in hits]
        top = cands[0]["level"] if cands else "낮음"
        advice = {"높음": "거의 같은 질문이 있습니다. 새 글 대신 기존 글에 댓글로 묻는 것을 추천합니다.",
                  "중간": "비슷한 글이 있습니다. 기존 글을 읽고, 다른 점을 분명히 해서 새 글로 올리세요.",
                  "낮음": "비슷한 글이 없습니다. 새 글로 올려도 좋습니다."}[top]
        return {"duplicate_level": top, "advice": advice, "candidates": cands,
                "rule": f"z ≥ {emb.duplicate_high_z}: 높음, z ≥ {emb.duplicate_mid_z}: 중간"}

    def create_post_draft(self, title, body=""):
        tags = self.suggest_tags(title, body)["tags"]
        clean = re.sub(r"\s+", " ", title.strip().rstrip("."))
        clean = re.split(r"(?<=[.!?])\s", clean)[0]          # 첫 문장만
        improved = f"[{'/'.join(tags[:2])}] {clean}" if tags else clean  # 검색되기 쉽게 핵심 태그를 앞에
        draft_body = ("## 상황\n" + (body.strip() or "(무엇을 하다가 궁금해졌는지)") +
                      "\n\n## 시도한 것\n(찾아본 자료나 직접 해 본 것)\n\n## 질문\n(정확히 무엇이 헷갈리는지 한 문장으로)")
        return {"title": improved, "body": draft_body, "tags": tags}

    def topic_report(self, date_from=None, date_to=None):
        today = date.today()
        date_to = date_to or today.isoformat()
        date_from = date_from or (date.fromisoformat(date_to) - timedelta(days=6)).isoformat()
        if date_from > date_to:
            raise ToolError("INVALID_INPUT", "date_from이 date_to보다 늦습니다")
        posts = self.db.list_posts(date_from=date_from, date_to=date_to)
        tag_count = Counter(t for p in posts for t in p["tags"])
        hot = sorted(posts, key=lambda p: -p["comment_count"])[:3]
        return {"date_from": date_from, "date_to": date_to, "post_count": len(posts),
                "top_tags": [{"tag": t, "count": c} for t, c in tag_count.most_common(8)],
                "most_discussed": [self._brief(p) for p in hot]}
