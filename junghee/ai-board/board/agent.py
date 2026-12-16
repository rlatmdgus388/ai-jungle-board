"""Agent: 요청 이해 → 필요한 작업 판단 → tool 선택 → 실행 → 결과 확인 → 최종 답변.

무엇을 호출할지는 Claude가 정한다(tool_use). 이 코드는 루프와 안전장치를 맡는다.
- 최대 반복 횟수 MAX_STEPS
- 같은 tool + 같은 입력 반복 차단, tool별 호출 한도
- tool 실패 이유를 결과로 돌려주고 최종 답변에 반영
- 사용한 tool 목록 표시, 실행 과정 로그 저장 (agent_runs 테이블)
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

MAX_STEPS = 6
MAX_CALLS_PER_TOOL = 3
TOOL_RESULT_LIMIT = 6000  # tool 결과 하나가 컨텍스트에서 차지할 수 있는 최대 글자 수


def fit_tool_result(result, limit: int = TOOL_RESULT_LIMIT) -> str:
    """tool 결과를 limit 글자 안으로 줄이되, 항상 올바른 JSON을 돌려주고 줄였다는 사실을 남긴다.

    예전에는 json.dumps(result)[:6000] 으로 문자열 앞부분만 잘랐다. 그러면
      1) 닫는 괄호가 없는 깨진 JSON이 되고
      2) 뒤에 있던 댓글 등이 소리 없이 사라져서, 모델은 그게 전부인 줄 알고 답한다(빈칸을 지어냄).
    그래서 가장 긴 문자열부터 줄이고, 그래도 길면 가장 긴 목록의 뒤쪽 항목을 빼며,
    줄인 자리와 맨 위 `_truncated` 에 "무엇을 얼마나 뺐는지"를 적는다.
    """
    text = json.dumps(result, ensure_ascii=False)
    if len(text) <= limit:
        return text
    data = json.loads(text)  # 원본을 건드리지 않게 복사
    notes: list[str] = []

    def leaves(node, kind):
        """(부모, 키, 값) 중 kind(str|list)인 것들."""
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
        for k, v in items:
            if isinstance(v, kind):
                yield node, k, v
            if isinstance(v, (dict, list)):
                yield from leaves(v, kind)

    def size():
        return len(json.dumps(data, ensure_ascii=False)) + 200  # _truncated 안내문 자리

    # 1단계: 가장 긴 문자열을 줄인다 (본문, 댓글 같은 긴 텍스트)
    while size() > limit:
        cands = [(p, k, v) for p, k, v in leaves(data, str) if len(v) > 160]
        if not cands:
            break
        p, k, v = max(cands, key=lambda x: len(x[2]))
        keep = max(120, len(v) - (size() - limit) - 30)
        p[k] = v[:keep] + f"…(이하 {len(v) - keep}자 생략)"
        notes.append(f"긴 텍스트 {len(v) - keep}자")

    # 2단계: 그래도 길면 가장 긴 목록의 뒤쪽 항목을 뺀다 (검색 결과, 댓글 목록 등)
    while size() > limit:
        cands = [(p, k, v) for p, k, v in leaves(data, list) if len(v) > 1]
        if not cands:
            break
        p, k, v = max(cands, key=lambda x: len(json.dumps(x[2], ensure_ascii=False)))
        cut = max(1, len(v) // 2)
        p[k] = v[: len(v) - cut] + [f"…({cut}개 항목 생략)"]
        notes.append(f"목록 항목 {cut}개")

    info = {"note": "결과가 길어 일부를 줄였음. 생략 표시가 있는 부분은 실제로 더 있음. 필요하면 범위를 좁혀 다시 조회할 것.",
            "omitted": notes}
    if isinstance(data, dict):
        data = {"_truncated": info, **data}
    else:
        data = {"_truncated": info, "items": data}
    out = json.dumps(data, ensure_ascii=False)
    if len(out) <= limit:
        return out
    # 최후의 수단: 구조를 포기하더라도 올바른 JSON과 안내는 지킨다
    return json.dumps({"_truncated": info, "preview": text[: max(0, limit - 600)] + "…"}, ensure_ascii=False)

REQUEST_TYPES = {
    "qa": "게시판 질문 답변",
    "duplicate": "중복 글 확인",
    "writing": "글쓰기 보조",
    "draft_review": "새 글 초안 점검 (중복 확인 + 글쓰기 보조)",
    "comment_summary": "댓글 요약",
    "moderation": "운영자 보조 (논쟁 댓글 확인)",
    "weekly_report": "주간 리포트",
}

TYPE_TOOLS = {
    "qa": ["search_posts", "get_post"],
    "duplicate": ["detect_duplicate", "search_posts", "get_post"],
    "writing": ["suggest_tags", "create_post_draft", "search_posts"],
    "draft_review": ["detect_duplicate", "search_posts", "get_post", "suggest_tags", "create_post_draft"],
    "comment_summary": ["search_posts", "get_post", "summarize_thread"],
    "moderation": ["topic_report", "search_posts", "summarize_thread", "get_post"],
    "weekly_report": ["topic_report", "search_posts"],
}

TYPE_GUIDE = {
    "qa": "관련 글을 search_posts로 찾고, 필요하면 get_post로 댓글까지 확인한 뒤 근거 글 번호를 [#번호]로 인용해 답한다.",
    "duplicate": "detect_duplicate로 중복 가능성을 확인하고, 가장 비슷한 글은 get_post로 실제 내용을 읽어 정말 같은 질문인지 판단한다.",
    "writing": "suggest_tags와 create_post_draft로 제목, 태그, 본문 구조를 제안한다.",
    "draft_review": ("1) detect_duplicate로 유사 글을 찾고 2) 가장 비슷한 글을 get_post로 읽어 실제로 같은 질문인지 확인한 뒤 "
                     "3) suggest_tags로 태그를 고른다. 최종 답변은 반드시 다음 항목을 이 순서로 쓴다:\n"
                     "## 중복 가능성\n## 관련 게시글 (번호와 제목, 왜 관련 있는지)\n## 제안 (새 글 작성 또는 기존 글 댓글)\n"
                     "## 개선된 제목\n## 추천 태그"),
    "comment_summary": "대상 글 번호를 모르면 search_posts로 찾고, summarize_thread로 댓글 흐름을 정리한다.",
    "moderation": "summarize_thread의 heated_comments로 논쟁 신호를 확인한다. 글 번호가 없으면 topic_report의 댓글 많은 글부터 본다. 비난하지 말고 사실만 보고한다.",
    "weekly_report": "topic_report로 이번 주 태그와 댓글 많은 글을 집계해 많이 나온 주제를 정리한다.",
}

SYSTEM = """너는 크래프톤 정글 학습 게시판의 AI Agent야. 제공된 tool로 게시판 데이터를 직접 확인한 뒤 답한다.
규칙:
- 게시판에 관한 내용은 추측하지 말고 반드시 tool 결과를 근거로 쓴다. 근거 글은 [#번호]로 표시한다.
- 같은 tool을 같은 입력으로 다시 부르지 않는다. 결과가 부족하면 입력을 바꾸거나 다른 tool을 쓴다.
- tool이 실패(ok=false)하면 그 이유를 최종 답변에 짧게 밝힌다.
- 충분한 근거가 모이면 tool 호출을 멈추고 한국어로 간결하게 최종 답변을 쓴다.
이번 요청 유형: {type_name}
진행 방법: {guide}"""


def classify(request: str, has_draft: bool = False) -> str:
    """사용자 요청 유형 분류 (규칙 기반: 결과가 예측 가능하고 테스트하기 쉽다)."""
    if has_draft:
        return "draft_review"
    r = request.replace(" ", "")
    if any(k in r for k in ["이번주", "주간", "많이나온", "트렌드", "리포트"]):
        return "weekly_report"
    if any(k in r for k in ["논쟁", "싸움", "심한댓글", "과열", "신고", "분위기"]):
        return "moderation"
    if "댓글" in r and any(k in r for k in ["요약", "정리", "흐름"]):
        return "comment_summary"
    if any(k in r for k in ["올려도", "중복", "비슷한글", "새글로", "이미있"]):
        return "duplicate"
    if any(k in r for k in ["제목", "태그", "초안", "다듬"]):
        return "writing"
    return "qa"


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class Decision:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    raw: object = None


# ---------------------------------------------------------------- 두뇌: Claude
class ClaudeBrain:
    mode = "claude"

    def __init__(self, llm, system: str, tools: list[dict], user_text: str):
        self.llm, self.system, self.tools = llm, system, tools
        self.mode = llm.mode  # "claude" 또는 "gemini" (Gemini도 어댑터가 Claude 형식으로 맞춰 준다)
        self.messages: list = [{"role": "user", "content": user_text}]

    def decide(self) -> Decision:
        resp = self.llm.create(system=self.system, messages=self.messages, tools=self.tools)
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in resp.content if b.type == "tool_use"]
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        return Decision(text=text, calls=calls, stop_reason=resp.stop_reason, raw=resp.content)

    def observe(self, decision: Decision, results: list[tuple[ToolCall, dict, bool]], note: str | None = None):
        self.messages.append({"role": "assistant", "content": decision.raw})
        content = [{"type": "tool_result", "tool_use_id": c.id,
                    "content": fit_tool_result(r), "is_error": is_err}
                   for c, r, is_err in results]
        if note:
            content.append({"type": "text", "text": note})
        self.messages.append({"role": "user", "content": content})

    def nudge(self, decision: Decision, text: str):
        self.messages.append({"role": "assistant", "content": decision.raw})
        self.messages.append({"role": "user", "content": text})


# ---------------------------------------------------------------- 두뇌: offline 규칙
class OfflineBrain:
    """API 키가 없을 때 같은 루프를 체험하기 위한 규칙 기반 계획자. 이전 결과를 보고 다음 tool을 고른다."""

    mode = "offline"

    def __init__(self, request_type: str, request: str, draft: dict | None):
        self.type, self.request, self.draft = request_type, request, draft or {}
        self.seen: dict[str, dict] = {}
        self.n = 0

    def _id(self):
        self.n += 1
        return f"offline_{self.n}"

    def _post_id_in_request(self):
        m = re.search(r"#(\d+)|(\d+)\s*번", self.request)
        return int(m.group(1) or m.group(2)) if m else None

    def decide(self) -> Decision:
        s, t = self.seen, self.type
        title = self.draft.get("title") or self.request.splitlines()[0][:150]
        body = self.draft.get("body") or self.request
        plan: list[tuple[str, dict]] = []
        if t == "qa":
            plan = [("search_posts", {"query": self.request, "limit": 3})]
            top = self._top_relevant("search_posts")
            if top:
                plan.append(("get_post", {"post_id": top}))
        elif t in ("duplicate", "draft_review"):
            plan = [("detect_duplicate", {"title": title, "body": body})]
            dup = s.get("detect_duplicate", {}).get("result", {})
            if dup.get("candidates"):
                plan.append(("get_post", {"post_id": dup["candidates"][0]["id"]}))
            if t == "draft_review":
                plan += [("suggest_tags", {"title": title, "body": body}), ("create_post_draft", {"title": title, "body": body})]
        elif t == "writing":
            plan = [("suggest_tags", {"title": title, "body": body}), ("create_post_draft", {"title": title, "body": body})]
        elif t == "comment_summary":
            pid = self._post_id_in_request()
            if not pid:
                plan = [("search_posts", {"query": self.request, "limit": 3})]
                pid = self._top_relevant("search_posts")
            if pid:
                plan.append(("summarize_thread", {"post_id": pid}))
        elif t == "moderation":
            pid = self._post_id_in_request()
            if pid:
                plan = [("summarize_thread", {"post_id": pid})]
            else:
                plan = [("topic_report", {"date_from": "2026-11-01"})]
                rep = s.get("topic_report", {}).get("result", {})
                for p in rep.get("most_discussed", [])[:2]:
                    plan.append(("summarize_thread", {"post_id": p["id"]}))
        elif t == "weekly_report":
            plan = [("topic_report", {})]

        for name, args in plan:
            key = name + json.dumps(args, sort_keys=True, ensure_ascii=False)
            if key not in s:
                s[key] = {}
                return Decision(calls=[ToolCall(self._id(), name, args)], stop_reason="tool_use")
        return Decision(text=self._compose(), stop_reason="end_turn")

    def _top_relevant(self, tool):
        res = self.seen.get(tool, {}).get("result", {})
        for p in res.get("posts", []):
            if p.get("relevant", True):
                return p["id"]
        return None

    def observe(self, decision: Decision, results, note=None):
        for call, out, _ in results:
            self.seen[call.name] = out
            if call.name == "summarize_thread":
                self.seen.setdefault("_threads", []).append(out)

    def nudge(self, decision, text):
        pass

    def _compose(self) -> str:
        s, t = self.seen, self.type
        lines = ["[offline 모드: Claude 없이 규칙으로 tool을 골라 결과를 정리했습니다]"]
        if t == "qa":
            posts = [p for p in s.get("search_posts", {}).get("result", {}).get("posts", []) if p.get("relevant")]
            if not posts:
                lines.append("게시판에 관련 근거가 부족합니다.")
            for p in posts:
                lines.append(f"- {p['title']} [#{p['id']}] (유사도 {p['score']})")
            post = s.get("get_post", {}).get("result")
            if post and post.get("comments"):
                lines.append(f"가장 관련 있는 글의 첫 답변: {post['comments'][0]['body']}")
        if t in ("duplicate", "draft_review"):
            dup = s.get("detect_duplicate", {}).get("result", {})
            lines.append(f"## 중복 가능성\n{dup.get('duplicate_level', '알 수 없음')} — {dup.get('advice', '')}")
            lines.append("## 관련 게시글")
            for c in dup.get("candidates", [])[:3]:
                lines.append(f"- [#{c['id']}] {c['title']} (유사도 {c['score']}, {c['level']})")
            lines.append("## 제안")
            lines.append("기존 글에 댓글로 질문하기" if dup.get("duplicate_level") == "높음" else "새 글로 작성하기")
        if t in ("writing", "draft_review"):
            d = s.get("create_post_draft", {}).get("result", {})
            tags = s.get("suggest_tags", {}).get("result", {}).get("tags", [])
            lines.append(f"## 개선된 제목\n{d.get('title', '')}")
            lines.append(f"## 추천 태그\n{', '.join(tags)}")
        if t in ("comment_summary", "moderation"):
            for th in s.get("_threads", []):
                r = th.get("result", {})
                if not r:
                    continue
                lines.append(f"## [#{r['post_id']}] {r['title']} (댓글 {r['comment_count']}개)\n{r['summary']}")
                if t == "moderation":
                    flag = "논쟁 신호 있음" if r["is_heated"] else "특이 사항 없음"
                    lines.append(f"→ {flag}: " + " / ".join(f"{c['author']}: {c['body']}" for c in r["heated_comments"]))
        if t == "weekly_report":
            r = s.get("topic_report", {}).get("result", {})
            lines.append(f"{r.get('date_from')} ~ {r.get('date_to')} 글 {r.get('post_count')}개")
            lines.append("많이 나온 태그: " + ", ".join(f"{x['tag']}({x['count']})" for x in r.get("top_tags", [])))
            lines.append("댓글이 많은 글: " + ", ".join(f"[#{p['id']}] {p['title']}" for p in r.get("most_discussed", [])))
        return "\n".join(lines)


# ---------------------------------------------------------------- 루프
class Agent:
    def __init__(self, db, registry, llm, max_steps: int = MAX_STEPS):
        self.db, self.registry, self.llm, self.max_steps = db, registry, llm, max_steps

    def run(self, request: str, draft: dict | None = None, request_type: str | None = None, brain=None) -> dict:
        rtype = request_type or classify(request, has_draft=bool(draft))
        tool_names = TYPE_TOOLS[rtype]
        user_text = request
        if draft:
            user_text = (f"[게시글 초안]\n제목: {draft.get('title', '')}\n본문: {draft.get('body', '')}\n\n"
                         f"요청: {request or '이 질문을 게시판에 새 글로 올려도 될까?'}")
        if brain is None:
            if self.llm.mode != "offline":
                system = SYSTEM.format(type_name=REQUEST_TYPES[rtype], guide=TYPE_GUIDE[rtype])
                brain = ClaudeBrain(self.llm, system, self.registry.definitions(tool_names), user_text)
            else:
                brain = OfflineBrain(rtype, request, draft)

        trace, used, failures, seen_calls = [], [], [], set()
        per_tool: dict[str, int] = {}
        final, stopped_by = "", "end_turn"
        nudged = False
        refs: dict[int, dict] = {}

        for step in range(1, self.max_steps + 1):
            t0 = time.perf_counter()
            decision = brain.decide()
            entry = {"step": step, "stop_reason": decision.stop_reason, "thought": decision.text,
                     "calls": [], "llm_ms": round((time.perf_counter() - t0) * 1000)}
            trace.append(entry)

            if decision.stop_reason in ("refusal", "max_tokens"):
                final = decision.text or "(모델이 답변을 끝내지 못했습니다.)"
                stopped_by = decision.stop_reason
                break
            if not decision.calls:
                # tool을 한 번도 안 쓰고 끝내려 하면 한 번은 근거를 확인하도록 되돌린다
                if not used and not nudged:
                    nudged = True
                    entry["note"] = "tool 없이 답하려 해서 게시판 확인을 요청함"
                    brain.nudge(decision, "답하기 전에 먼저 tool로 게시판 데이터를 확인해 주세요.")
                    continue
                final = decision.text
                break

            results = []
            for call in decision.calls:
                key = (call.name, json.dumps(call.input, sort_keys=True, ensure_ascii=False))
                if key in seen_calls:
                    out = {"ok": False, "tool": call.name, "error": {"code": "DUPLICATE_CALL",
                           "message": "이미 같은 입력으로 호출했습니다. 이전 결과를 쓰거나 입력을 바꾸세요."}}
                    blocked = True
                elif call.name not in tool_names:
                    out = {"ok": False, "tool": call.name, "error": {"code": "TOOL_NOT_ALLOWED",
                           "message": f"이 요청 유형에서는 {tool_names}만 쓸 수 있습니다."}}
                    blocked = True
                elif per_tool.get(call.name, 0) >= MAX_CALLS_PER_TOOL:
                    out = {"ok": False, "tool": call.name, "error": {"code": "TOOL_LIMIT",
                           "message": f"{call.name}은 최대 {MAX_CALLS_PER_TOOL}번까지 호출할 수 있습니다."}}
                    blocked = True
                else:
                    seen_calls.add(key)
                    per_tool[call.name] = per_tool.get(call.name, 0) + 1
                    out = self.registry.call(call.name, call.input, source=f"agent:{brain.mode}")
                    blocked = False
                    used.append(call.name)
                if not out["ok"]:
                    failures.append({"tool": call.name, "input": call.input, "error": out["error"]})
                else:
                    self._collect_refs(refs, call, out["result"])
                results.append((call, out, not out["ok"]))
                entry["calls"].append({"tool": call.name, "input": call.input, "ok": out["ok"], "blocked": blocked,
                                       "output_preview": json.dumps(out, ensure_ascii=False)[:1200]})

            note = None
            if step == self.max_steps - 1:
                note = "다음이 마지막 단계입니다. 더 이상 tool을 부르지 말고 지금까지의 결과로 최종 답변을 작성하세요."
            brain.observe(decision, results, note)
        else:
            stopped_by = "max_steps"
            final = final or "최대 반복 횟수에 도달해 실행을 멈췄습니다. 지금까지 확인한 내용으로는 결론을 내리지 못했습니다."

        used_unique = list(dict.fromkeys(used))
        footer = [f"\n---\n사용한 도구: {', '.join(used_unique) if used_unique else '없음'}"]
        if failures:
            footer.append("실패한 도구 호출: " + "; ".join(
                f"{f['tool']} → {f['error']['code']} ({f['error']['message']})" for f in failures))
        answer = (final or "").strip() + "\n".join(footer)

        run_id = self.db.save_agent_run(user_text, rtype, brain.mode, answer, used_unique, trace)
        return {"run_id": run_id, "request_type": rtype, "request_type_name": REQUEST_TYPES[rtype],
                "mode": brain.mode, "answer": answer, "used_tools": used_unique, "failures": failures,
                "stopped_by": stopped_by, "steps": trace,
                "references": sorted(refs.values(), key=lambda r: (not r["read"], -r.get("score", 0)))}

    @staticmethod
    def _collect_refs(refs: dict, call: ToolCall, result: dict) -> None:
        """Agent가 tool로 확인한 게시글 목록 (화면의 '참고 게시글')."""
        if call.name in ("get_post", "summarize_thread"):
            pid = result.get("id") or result.get("post_id")
            ref = refs.setdefault(pid, {"id": pid, "title": result["title"], "score": 0})
            ref["read"] = True
            ref["how"] = "상세 조회" if call.name == "get_post" else "댓글 요약"
        elif call.name == "detect_duplicate":
            for c in result.get("candidates", [])[:3]:
                ref = refs.setdefault(c["id"], {"id": c["id"], "title": c["title"], "read": False})
                ref["score"] = c["score"]
                ref.setdefault("how", f"유사도 {c['score']} ({c['level']})")
        elif call.name == "search_posts":
            for p in result.get("posts", [])[:3]:
                if p.get("relevant", True):
                    ref = refs.setdefault(p["id"], {"id": p["id"], "title": p["title"], "read": False})
                    ref["score"] = p.get("score", 0)
                    ref.setdefault("how", f"검색 유사도 {p.get('score', '-')}")
