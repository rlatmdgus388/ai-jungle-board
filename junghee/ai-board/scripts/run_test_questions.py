"""테스트 질문 5개 + 통합 시나리오를 실행해 results/test_questions.md 로 저장한다.

실행:  .venv\\Scripts\\python.exe scripts\\run_test_questions.py
ANTHROPIC_API_KEY가 있으면 Claude로, 없으면 offline 규칙 모드로 실행된다.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from board import create_services  # noqa: E402

QUESTIONS = [
    ("RAG", "RAG에서 chunk size와 overlap은 어떻게 정하나요?", None),
    ("RAG", "쿠버네티스 파드 오토스케일링은 어떻게 설정하나요?", None),           # 근거 부족 확인
    ("Agent", "프로세스와 스레드 차이를 설명한 글을 찾아줘", None),
    ("Agent", "논쟁이 심한 댓글이 있는지 봐줘", None),
    ("Agent", "이번 주 많이 나온 주제를 알려줘", None),
]
SCENARIO = {"title": "프로세스와 스레드 차이를 공부했는데 문맥 교환 비용이 아직 헷갈립니다.",
            "body": "이 질문을 게시판에 올려도 될까요?"}


def main() -> None:
    s = create_services()
    out = [f"# 테스트 질문 실행 결과\n",
           f"- 실행 시각: {time.strftime('%Y-%m-%d %H:%M')}",
           f"- LLM: {s.llm.mode} ({getattr(s.llm, 'model', '')}) · embedding: {s.rag.embedder.name}",
           f"- 게시글 {s.db.count_posts()}개 · chunk {s.db.chunk_count(s.rag.embedder.name)}개\n"]
    for i, (kind, q, _) in enumerate(QUESTIONS, 1):
        t0 = time.time()
        out.append(f"## {i}. [{kind}] {q}\n")
        if kind == "RAG":
            r = s.rag.answer(q, s.llm)
            out.append(f"**근거 부족:** {r['insufficient']}  ·  관련 기준: {r['threshold']}\n")
            out.append("| 검색된 글 | cosine | z | 사용 |\n|---|---|---|---|")
            out += [f"| #{h['post_id']} {h['title']} | {h['score']} | {h['z']} | {'✅' if h['relevant'] else '—'} |"
                    for h in r["retrieved"]]
            out.append(f"\n**답변**\n\n{r['answer']}\n")
        else:
            run = s.agent.run(q)
            out.append(f"**요청 유형:** {run['request_type_name']} · **사용한 tool:** {' → '.join(run['used_tools'])}"
                       f" · **종료:** {run['stopped_by']} · run #{run['run_id']}\n")
            out.append(f"**답변**\n\n{run['answer']}\n")
        out.append(f"_소요 {time.time() - t0:.1f}s_\n")

    out.append("## 통합 시나리오: 글쓰기 화면의 \"AI로 점검\"\n")
    out.append(f"**입력 초안**\n\n> {SCENARIO['title']}\n> {SCENARIO['body']}\n")
    run = s.agent.run("이 질문을 게시판에 새 글로 올려도 될까?", draft=SCENARIO)
    out.append(f"**요청 유형:** {run['request_type_name']} · **사용한 tool:** {' → '.join(run['used_tools'])}\n")
    out.append("**실행 과정**\n")
    for st in run["steps"]:
        for c in st["calls"]:
            out.append(f"- step {st['step']}: `{c['tool']}({c['input']})` → {'성공' if c['ok'] else '실패'}")
    out.append(f"\n**최종 답변**\n\n{run['answer']}\n")

    path = ROOT / "results" / f"test_questions_{s.llm.mode}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(out), encoding="utf-8")
    print(f"saved {path}")


if __name__ == "__main__":
    main()
