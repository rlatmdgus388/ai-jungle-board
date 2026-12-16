"""실험 2: 내 실제 미드 5판으로 "습관 추적"을 시킬 때, 컨텍스트를 어떻게 줘야 하나.

조건 3개 (같은 5판, 컨텍스트 모양만 다름):
  R 통째로   : 판마다 요약 한 줄 + 경기 전체 킬 로그(내 데스가 아닌 킬도 전부). 모델이 '나'를 골라 세야 함
  S 판별 요약 : 판마다 요약 한 줄 + 내 데스 목록만
  C 코드 집계 : 코드가 미리 센 숫자 + 내 데스 목록

질문 (정답은 코드가 Riot 데이터에서 정확히 계산):
  Q1 5판 동안 상대 정글이 킬이나 어시로 관여한 내 데스 수
  Q2 14분 전(라인전)에 상대 정글이 관여한 내 데스 수
  Q3 상대 미드가 어시 없이 혼자 잡은 내 데스 수 (솔로킬)
  Q4 가장 반복되는 데스 패턴 + 근거(판, 시간) → 인용한 시간이 실제 내 데스 시간인지 검사

실행:  .venv\\Scripts\\python.exe experiments\\habit_tracking.py [반복=3] [모델=gemini-2.5-flash]
입력:  experiments/data/my_matches.json (fetch_my_matches.py로 생성, git 제외)
결과:  results/habit_tracking_<모델>.md / .json (호출마다 저장)
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from board.llm import GeminiLLM  # noqa: E402

DATA = ROOT / "experiments" / "data" / "my_matches.json"
SYSTEM = "너는 리그 오브 레전드 미드 라이너 코치야. 주어진 데이터만 근거로 답해. 데이터에 없는 건 지어내지 마."


def minute(t: str) -> int:
    return int(t.split(":")[0])


def jungle_involved(d: dict) -> bool:
    return "(JUNGLE" in d["killer"] or any("(JUNGLE" in a for a in d["assists"])


def solo_by_mid(d: dict) -> bool:
    return "(MIDDLE" in d["killer"] and not d["assists"]


def truth(games: list[dict]) -> dict:
    jg = {g["game"]: [d for d in g["deaths"] if jungle_involved(d)] for g in games}
    return {
        "Q1": sum(len(v) for v in jg.values()),
        "Q2": sum(1 for v in jg.values() for d in v if minute(d["time"]) < 14),
        "Q3": sum(1 for g in games for d in g["deaths"] if solo_by_mid(d)),
        "death_times": {g["game"]: [d["time"] for d in g["deaths"]] for g in games},
    }


def header(g: dict) -> str:
    return (f'[{g["game"]}] 나: {g["my_champion"]}(미드) vs 상대 미드 {g["enemy_mid"]} | {g["result"]} | '
            f'{g["duration"]} | KDA {g["kda"]} | 10분 CS {g["cs_at_10"]} | '
            f'와드 {g["wards"]["placed"]}개(제어 와드 {g["wards"]["control_wards"]}개)')


def context(cond: str, games: list[dict], t: dict) -> str:
    if cond == "R":
        blocks = []
        for g in games:
            lines = [header(g), "경기 전체 킬 로그 (시간 | 죽은 쪽 | 잡은 쪽 | 어시):"]
            lines += [f'{k["time"]} | {k["victim"]} | {k["killer"]} | {", ".join(k["assists"]) or "-"}' for k in g["all_kills"]]
            blocks.append("\n".join(lines))
        return "아래는 내 최근 솔로랭크 미드 5판이야. '(…,나)'가 나야.\n\n" + "\n\n".join(blocks)
    blocks = []
    for g in games:
        lines = [header(g), "내 데스 (시간 | 잡은 쪽 | 어시):"]
        lines += [f'{d["time"]} | {d["killer"]} | {", ".join(d["assists"]) or "-"}' for d in g["deaths"]]
        blocks.append("\n".join(lines))
    body = "아래는 내 최근 솔로랭크 미드 5판의 내 데스 기록이야.\n\n" + "\n\n".join(blocks)
    if cond == "C":
        body = ("[코드로 집계한 사실 — 이 숫자를 그대로 신뢰해]\n"
                f'- 상대 정글이 킬/어시로 관여한 내 데스: {t["Q1"]}번\n'
                f'- 그중 14분 전(라인전): {t["Q2"]}번\n'
                f'- 상대 미드가 어시 없이 혼자 잡은 내 데스(솔로킬): {t["Q3"]}번\n\n') + body
    return body


QUESTIONS = {
    "Q1": "5판 동안 상대 정글이 킬이나 어시로 관여한 내 데스는 총 몇 번이야?",
    "Q2": "14분 전(라인전 구간)에 상대 정글이 킬이나 어시로 관여한 내 데스는 총 몇 번이야?",
    "Q3": "상대 미드가 어시 없이 혼자 나를 잡은 데스(솔로킬)는 총 몇 번이야?",
    "Q4": "이 5판에서 가장 반복되는 내 데스 패턴 한 가지를 말하고, 근거가 되는 판과 시간을 3개 이상 들어줘.",
}
FORMAT = {"Q": "첫 줄은 반드시 '정답: <숫자>' 형식으로 쓰고, 다음 줄에 한 문장으로 근거를 써.",
          "Q4": "근거는 '[G번호] 분:초' 형식으로 써."}


def grade(qid: str, ans: str, t: dict) -> dict:
    if qid != "Q4":
        m = re.search(r"정답\s*[:：]\s*(\d+)", ans)
        got = int(m.group(1)) if m else None
        return {"got": got, "truth": t[qid], "ok": got == t[qid]}
    cited = re.findall(r"\[?(G\d)\]?\s*(\d{1,2}:\d{2})", ans)
    real = [(g, tm) for g, tm in cited if tm in t["death_times"].get(g, [])]
    return {"cited": len(cited), "real": len(real), "ok": bool(cited) and len(real) == len(cited)}


def run(reps: int = 3, model: str = "gemini-2.5-flash") -> None:
    games = json.loads(DATA.read_text(encoding="utf-8"))
    t = truth(games)
    print("정답:", {k: v for k, v in t.items() if k != "death_times"})
    llm = GeminiLLM(model)
    ty = llm.types
    rows = []
    plan = [(r, q, c) for r in range(reps) for q in QUESTIONS for c in ("R", "S", "C")
            if not (q == "Q4" and r >= 2)]   # Q4는 조건마다 2회
    for n, (r, qid, cond) in enumerate(plan, 1):
        prompt = f'{context(cond, games, t)}\n\n질문: {QUESTIONS[qid]}\n{FORMAT["Q4" if qid == "Q4" else "Q"]}'
        config = ty.GenerateContentConfig(system_instruction=SYSTEM, max_output_tokens=4096)
        t0 = time.time()
        try:
            resp = llm._call([ty.Content(role="user", parts=[ty.Part(text=prompt)])], config)
        except Exception as e:  # 하루 한도 등: 여기까지 저장하고 멈춘다
            print("중단:", str(e)[:160])
            break
        ans = (resp.text or "").strip()
        usage = getattr(resp, "usage_metadata", None)
        g = grade(qid, ans, t)
        rows.append({"cond": cond, "qid": qid, "rep": r + 1, **g, "prompt_tokens": getattr(usage, "prompt_token_count", None),
                     "sec": round(time.time() - t0, 1), "answer": ans})
        print(f"[{n}/{len(plan)}] {cond} {qid} #{r + 1} → {'O' if g['ok'] else 'X'} {g} ", flush=True)
        save(rows, t, model)


def save(rows: list[dict], t: dict, model: str) -> None:
    out = ROOT / "results"
    (out / f"habit_tracking_{model}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    names = {"R": "R 통째로(전체 킬 로그)", "S": "S 판별 요약(내 데스만)", "C": "C 코드 집계 + 요약"}
    lines = ["# 실험 2: 5판 습관 추적 — 컨텍스트 모양 비교", "",
             f"모델 `{model}`. 데이터: 내 실제 솔로랭크 미드 5판(익명화). 정답은 코드가 계산.", "",
             f'정답: Q1 정글 관여 데스 **{t["Q1"]}**, Q2 14분 전 정글 관여 **{t["Q2"]}**, Q3 미드 솔로킬 **{t["Q3"]}**', "",
             "| 조건 | Q1 | Q2 | Q3 | Q4 근거 실제 비율 | 평균 입력 토큰 | 평균 시간(초) |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for c in ("R", "S", "C"):
        rs = [r for r in rows if r["cond"] == c]
        if not rs:
            continue
        cells = []
        for q in ("Q1", "Q2", "Q3"):
            qs = [r for r in rs if r["qid"] == q]
            cells.append(f'{sum(r["ok"] for r in qs)}/{len(qs)} (답: {", ".join(str(r["got"]) for r in qs)})' if qs else "-")
        q4 = [r for r in rs if r["qid"] == "Q4"]
        q4c = f'{sum(r["real"] for r in q4)}/{sum(r["cited"] for r in q4)}' if q4 else "-"
        tok = [r["prompt_tokens"] for r in rs if r["prompt_tokens"]]
        sec = [r["sec"] for r in rs]
        lines.append(f'| {names[c]} | ' + " | ".join(cells) + f' | {q4c} | {round(sum(tok) / len(tok)) if tok else "-"} | {round(sum(sec) / len(sec), 1)} |')
    lines += ["", "## 원문", ""]
    for r in rows:
        lines.append(f'- **{r["cond"]} {r["qid"]} #{r["rep"]}** [{"O" if r["ok"] else "X"}] ' + r["answer"].replace("\n", " ")[:400])
    (out / f"habit_tracking_{model}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 3, sys.argv[2] if len(sys.argv) > 2 else "gemini-2.5-flash")
