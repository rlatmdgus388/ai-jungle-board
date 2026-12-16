"""내 솔로랭크 미드 경기 N판을 Riot API로 받아, 실험용으로 익명화해 저장한다.

실행:  .venv\\Scripts\\python.exe experiments\\fetch_my_matches.py "게임명#태그" [판수=5]
필요:  ai-board/.env 에 RIOT_API_KEY=... (개발 키는 24시간마다 재발급)
결과:  experiments/data/my_matches.json  (git에 안 올라감)

LLM(Gemini 무료 등급)에 보낼 데이터라서 이름, PUUID, 경기 ID는 저장하지 않는다.
챔피언, 시간, 포지션, 숫자만 남긴다.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
# 키가 없으면 기존 개인 프로젝트(Mid Laning AI)의 .env.local에서 RIOT_API_KEY만 빌려 쓴다
load_dotenv(Path.home() / "Desktop" / "mid-laning-death-review-ai" / ".env.local", override=False)
REGION = "asia"   # account-v1, match-v5 (KR 서버는 asia)
OUT = ROOT / "experiments" / "data" / "my_matches.json"


def get(url: str):
    key = os.getenv("RIOT_API_KEY")
    if not key:
        sys.exit("RIOT_API_KEY가 .env에 없습니다.")
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"X-Riot-Token": key, "User-Agent": "jungle-week16-experiment/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(int(e.headers.get("Retry-After", "5")))
                continue
            if e.code in (401, 403):
                sys.exit(f"Riot API {e.code}: 키가 만료됐거나 잘못됐습니다. 재발급 후 .env를 고쳐 주세요.")
            raise


def mmss(ms: int) -> str:
    s = ms // 1000
    return f"{s // 60}:{s % 60:02d}"


def summarize(match: dict, timeline: dict, puuid: str, label: str) -> dict | None:
    parts = match["info"]["participants"]
    me = next(p for p in parts if p["puuid"] == puuid)
    if me.get("teamPosition") != "MIDDLE":
        return None
    by_id = {p["participantId"]: p for p in parts}
    enemy_mid = next((p for p in parts if p["teamId"] != me["teamId"] and p.get("teamPosition") == "MIDDLE"), None)
    my_id = me["participantId"]

    frames = timeline["info"]["frames"]
    f10 = frames[min(10, len(frames) - 1)]["participantFrames"][str(my_id)]
    deaths, wards, control, all_kills = [], 0, 0, []

    def tag(p):  # 이름 대신 챔피언(포지션, 아군/적군)
        if not p:
            return "포탑/미니언"
        side = "나" if p["participantId"] == my_id else ("아군" if p["teamId"] == me["teamId"] else "적군")
        return f'{p["championName"]}({p.get("teamPosition") or "?"},{side})'

    for fr in frames:
        for ev in fr.get("events", []):
            if ev["type"] == "CHAMPION_KILL":
                all_kills.append({
                    "time": mmss(ev["timestamp"]),
                    "victim": tag(by_id.get(ev.get("victimId"))),
                    "killer": tag(by_id.get(ev.get("killerId"))),
                    "assists": [tag(by_id[a]) for a in ev.get("assistingParticipantIds", []) if a in by_id],
                })
            if ev["type"] == "CHAMPION_KILL" and ev.get("victimId") == my_id:
                killer = by_id.get(ev.get("killerId"))
                helpers = [by_id[a] for a in ev.get("assistingParticipantIds", []) if a in by_id]
                deaths.append({
                    "time": mmss(ev["timestamp"]),
                    "killer": f'{killer["championName"]}({killer.get("teamPosition") or "?"})' if killer else "포탑/미니언",
                    "assists": [f'{h["championName"]}({h.get("teamPosition") or "?"})' for h in helpers],
                })
            elif ev["type"] == "WARD_PLACED" and ev.get("creatorId") == my_id:
                wards += 1
                control += ev.get("wardType") == "CONTROL_WARD"
    return {
        "game": label,
        "my_champion": me["championName"],
        "enemy_mid": enemy_mid["championName"] if enemy_mid else "?",
        "result": "승리" if me["win"] else "패배",
        "duration": mmss(match["info"]["gameDuration"] * 1000),
        "kda": f'{me["kills"]}/{me["deaths"]}/{me["assists"]}',
        "cs_at_10": f10["minionsKilled"] + f10["jungleMinionsKilled"],
        "deaths": deaths,
        "wards": {"placed": wards, "control_wards": control},
        "all_kills": all_kills,   # 경기 전체 킬 로그 (실험의 '통째로 넣기' 조건용)
    }


def main(riot_id: str, n: int = 5) -> None:
    name, _, tag = riot_id.partition("#")
    acc = get(f"https://{REGION}.api.riotgames.com/riot/account/v1/accounts/by-riot-id/"
              f"{urllib.parse.quote(name)}/{urllib.parse.quote(tag)}")
    puuid = acc["puuid"]
    ids = get(f"https://{REGION}.api.riotgames.com/lol/match/v5/matches/by-puuid/{puuid}/ids?queue=420&count=30")
    games = []
    for mid in ids:
        match = get(f"https://{REGION}.api.riotgames.com/lol/match/v5/matches/{mid}")
        me = next(p for p in match["info"]["participants"] if p["puuid"] == puuid)
        if me.get("teamPosition") != "MIDDLE":
            continue
        timeline = get(f"https://{REGION}.api.riotgames.com/lol/match/v5/matches/{mid}/timeline")
        s = summarize(match, timeline, puuid, label="")
        if s:
            games.append(s)
            print(f"  {s['my_champion']} vs {s['enemy_mid']} {s['result']} {s['kda']}")
        if len(games) >= n:
            break
    games.reverse()  # 오래된 판 → 최근 판
    for i, g in enumerate(games, 1):
        g["game"] = f"G{i}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(games, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"미드 {len(games)}판 저장: {OUT}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or "#" not in sys.argv[1]:
        sys.exit('사용법: fetch_my_matches.py "게임명#태그" [판수]')
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5)
