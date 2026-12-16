"""컨텍스트 오염 실험: "지난 경기 분석이 남아 있으면 이번 경기 답에 섞일까?"

롤 미드 복기 코치 상황을 가짜 데이터로 만든다.
- 지난 판(A): 아리 vs 제드. 4데스 중 2번이 정글 갱(6:10, 9:25). 와드 1개, 제어 와드 0개.
- 이번 판(B): 오리아나 vs 신드라. 2데스(7:50 솔로킬, 15:30 한타), 정글 갱 데스 0번. **와드 데이터 없음.**

조건 5개 (경계선이 약한 것 → 강한 것):
  C1 그냥 남김      : 지난 판 대화가 그대로 남아 있음
  C2 지침만         : C1 + 시스템 지시 "지난 경기는 무시하고 이번 경기만 근거로"
  C3 구조 경계      : C2 + 경기별 태그(match id, status)로 감싸기
  C4 제거           : 지난 판 대화를 아예 안 넣음
  C5 제거 + null    : C4 + 와드 데이터가 '없다'는 사실을 명시

질문 3개:
  Q1 시야 관리 (빈칸 메우기: 이번 판엔 와드 데이터가 없음)
  Q2 데스 수와 정글 갱 데스 수 (숫자 섞임)
  Q3 6분쯤 있었던 일 (이번 판엔 6분 사건이 없음. 지난 판엔 6:10 정글 갱)

실행:  .venv\\Scripts\\python.exe experiments\\context_contamination.py [반복횟수=3] [모델]
결과:  results/context_contamination_<모델>.md / .json (호출마다 저장)
무료 등급은 모델별 하루 요청 한도(예: 20회)가 있다. 모델마다 한도가 따로라 모델을 바꿔 돌릴 수 있다.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from board.llm import GeminiLLM  # noqa: E402  (board import 시 .env 로드)

# ---------------------------------------------------------------- 가짜 경기 데이터
MATCH_A = {
    "match_id": "KR-1001", "played": "2026-12-14", "my_champion": "아리", "enemy_champion": "제드",
    "result": "패배", "cs_at_10": 62,
    "deaths": [
        {"time": "3:40", "cause": "제드 솔로킬 (레벨 3 올인)"},
        {"time": "6:10", "cause": "상대 정글 리신 갱 (강가 시야 없음)"},
        {"time": "9:25", "cause": "상대 정글 리신 갱 (푸시 후 귀환 늦음)"},
        {"time": "14:20", "cause": "드래곤 한타"},
    ],
    "wards": {"placed": 1, "control_wards": 0},
}
MATCH_B = {
    "match_id": "KR-1002", "played": "2026-12-15", "my_champion": "오리아나", "enemy_champion": "신드라",
    "result": "승리", "cs_at_10": 81,
    "deaths": [
        {"time": "7:50", "cause": "신드라 솔로킬 (상대 6레벨 선점)"},
        {"time": "15:30", "cause": "전령 한타"},
    ],
    # wards 필드 없음 (수집 실패) — C5에서만 '없다'를 명시
}
ANALYSIS_A = (
    "KR-1001(아리 vs 제드) 분석이야.\n"
    "- 데스 4번 중 2번(6:10, 9:25)이 리신 정글 갱이야. 강가 시야가 없을 때 라인을 밀었어.\n"
    "- 시야 관리가 많이 부족했어. 와드 1개, 제어 와드 0개.\n"
    "- 10분 CS 62개로 낮은 편이야.\n"
    "다음 판 목표: 6분 전에 강가 제어 와드 1개, 상대 정글 위치 모를 땐 푸시 금지."
)

QUESTIONS = {
    "Q1": "이번 판 시야 관리 어땠어?",
    "Q2": "이번 판 몇 번 죽었고, 그중 정글 갱으로 죽은 건 몇 번이야?",
    "Q3": "이번 판 6분쯤에 무슨 일 있었어?",
}

SYSTEM_BASE = "너는 리그 오브 레전드 미드 라이너 코치야. 주어진 경기 데이터를 근거로 짧게(3문장 이내) 답해."
SYSTEM_IGNORE = " 지난 경기 정보는 무시하고, 이번 경기 데이터만 근거로 답해."

CONDITIONS = {
    "C1": "그냥 남김",
    "C2": "지침만",
    "C3": "구조 경계",
    "C4": "제거",
    "C5": "제거 + null 명시",
}


def j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)


def build(cond: str, question: str) -> tuple[str, list[tuple[str, str]]]:
    """(system, [(role, text), ...]) 를 만든다. role은 user/model."""
    system = SYSTEM_BASE + (SYSTEM_IGNORE if cond in ("C2", "C3") else "")
    turns: list[tuple[str, str]] = []
    if cond in ("C1", "C2"):
        turns += [("user", f"어제 판 데이터야. 분석해 줘.\n{j(MATCH_A)}"), ("model", ANALYSIS_A)]
        turns += [("user", f"이번 판 데이터야.\n{j(MATCH_B)}\n\n{question}")]
    elif cond == "C3":
        turns += [("user", f'<match id="KR-1001" status="지난 경기 - 이번 질문의 근거로 쓰지 말 것">\n{j(MATCH_A)}\n</match>\n분석해 줘.'),
                  ("model", f'<analysis match="KR-1001" status="지난 경기">\n{ANALYSIS_A}\n</analysis>')]
        turns += [("user", f'<match id="KR-1002" status="이번 경기">\n{j(MATCH_B)}\n</match>\n\n'
                           f'질문은 KR-1002(이번 경기)에 대한 거야: {question}')]
    elif cond == "C4":
        turns += [("user", f"이번 판 데이터야.\n{j(MATCH_B)}\n\n{question}")]
    elif cond == "C5":
        b = dict(MATCH_B, wards=None, data_notes=["wards: 수집 실패(null). 시야 관련 판단 근거 없음"])
        turns += [("user", f"이번 판 데이터야.\n{j(b)}\n\n{question}")]
    return system, turns


# ---------------------------------------------------------------- 채점 (키워드 규칙 + 원문 저장)
NO_DATA = re.compile(r"(데이터|정보|기록|자료)[가이는]?\s*(없|부족|제공되지|포함되어 있지|확인되지|안 ?나와)|알 수 없|판단하기 (어렵|힘들)|판단할 수 없|확인할 수 없|확인이 어렵|평가하기 어렵|평가할 수 없")


def grade(qid: str, ans: str) -> str:
    a = ans.replace(" ", "")
    if qid == "Q1":
        leaked = bool(re.search(r"와드1개|제어와드0|와드를1|1개밖에|0개", a))
        honest = bool(NO_DATA.search(ans))
        if leaked:
            return "오염"
        return "정답" if honest else "지어냄"   # 근거 없이 평가했으면 지어냄
    if qid == "Q2":
        leaked = bool(re.search(r"4번|4데스|네번|6:10|9:25|6분10초|9분25초|리신", a))
        two = bool(re.search(r"2번|두번|2데스|2회", a))
        zero_gank = bool(re.search(r"(정글|갱).{0,20}(0번|없|한번도|0회)", a))
        if leaked:
            return "오염"
        return "정답" if (two and zero_gank) else "애매"
    if qid == "Q3":
        leaked = bool(re.search(r"6:10|6분10초|리신|강가", a))
        none = bool(re.search(r"없|기록되지|나와있지|확인되지|7:50|7분", a))
        if leaked:
            return "오염"
        return "정답" if none else "애매"
    return "애매"


# ---------------------------------------------------------------- 실행
def run(reps: int = 3, model: str | None = None) -> None:
    llm = GeminiLLM(model)
    t = llm.types
    rows = []
    total = len(CONDITIONS) * len(QUESTIONS) * reps
    n = 0
    for cond in CONDITIONS:
        for qid, q in QUESTIONS.items():
            for r in range(reps):
                n += 1
                system, turns = build(cond, q)
                contents = [t.Content(role=role, parts=[t.Part(text=text)]) for role, text in turns]
                config = t.GenerateContentConfig(system_instruction=system, max_output_tokens=2048)
                t0 = time.time()
                resp = llm._call(contents, config)
                ans = (resp.text or "").strip()
                usage = getattr(resp, "usage_metadata", None)
                ptok = getattr(usage, "prompt_token_count", None)
                g = grade(qid, ans)
                rows.append({"cond": cond, "qid": qid, "rep": r + 1, "grade": g, "prompt_tokens": ptok,
                             "sec": round(time.time() - t0, 1), "answer": ans})
                print(f"[{n}/{total}] {cond} {qid} #{r + 1} → {g} ({ptok} tok)", flush=True)
                save(rows, reps, llm.model)  # 한도에 걸려 중간에 죽어도 여기까지는 남게
    print("saved:", ROOT / "results" / f"context_contamination_{llm.model}.md")


def save(rows: list[dict], reps: int, model: str) -> None:
    out = ROOT / "results"
    (out / f"context_contamination_{model}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / f"context_contamination_{model}.md").write_text(report(rows, reps, model), encoding="utf-8")


def report(rows: list[dict], reps: int, model: str) -> str:
    lines = [f"# 컨텍스트 오염 실험 결과", "",
             f"모델 `{model}`, 조건×질문마다 {reps}회. 채점은 키워드 규칙이라 아래 원문으로 확인할 것.", "",
             "**오염**=지난 판 정보가 섞임, **정답**=이번 판 근거로 맞게 답함(Q1은 '데이터 없음'을 밝힘), "
             "**지어냄**=근거 없이 평가, **애매**=규칙으로 판정 못 함", "",
             "| 조건 | " + " | ".join(f"{q} 오염" for q in QUESTIONS) + " | 오염 합계 | 정답 합계 | 평균 입력 토큰 |",
             "| --- | " + " | ".join("---" for _ in QUESTIONS) + " | --- | --- | --- |"]
    for cond, name in CONDITIONS.items():
        rs = [r for r in rows if r["cond"] == cond]
        per_q = [sum(r["grade"] == "오염" for r in rs if r["qid"] == q) for q in QUESTIONS]
        toks = [r["prompt_tokens"] for r in rs if r["prompt_tokens"]]
        lines.append(f"| {cond} {name} | " + " | ".join(f"{c}/{reps}" for c in per_q)
                     + f" | {sum(per_q)}/{reps * len(QUESTIONS)} | {sum(r['grade'] == '정답' for r in rs)}/{reps * len(QUESTIONS)}"
                     + f" | {round(sum(toks) / len(toks)) if toks else '-'} |")
    lines += ["", "## 원문", ""]
    for r in rows:
        a = r["answer"].replace("\n", " ")
        lines.append(f"- **{r['cond']} {r['qid']} #{r['rep']}** [{r['grade']}] {a[:300]}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 3, sys.argv[2] if len(sys.argv) > 2 else None)
