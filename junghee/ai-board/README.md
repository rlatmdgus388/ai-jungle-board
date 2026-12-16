# AI 게시판 도우미 (WEEK16)

정글 학습 게시판에 **RAG · MCP · Agent**를 붙인 웹 앱입니다.
게시판은 단순하게 두고, 게시글 데이터가 **AI 검색 → tool 호출 → 에이전트 판단**으로 어떻게 이어지는지 보여 주는 데 집중했습니다.

```
사용자 질문 ──► RAG (embedding 검색 → 근거로 답변)
글 초안 ──► Agent ──► tool 선택 ──► ToolRegistry ◄── MCP 서버 (Claude Desktop 등 외부 클라이언트)
                         (search_posts, get_post, detect_duplicate, …)
```

## 1. 사용 기술

| 영역 | 선택 | 이유 |
| --- | --- | --- |
| Frontend | HTML + CSS + JavaScript (fetch) | 프레임워크 없이 화면 4개 |
| Backend | Flask | 입학시험 때 쓰던 스택 |
| DB | SQLite (`posts`, `comments`, `tags`, `post_tags`, `chunks`, `tool_calls`, `agent_runs`) | 파일 하나로 실행 |
| LLM | **Gemini API** (`gemini-3.5-flash`, `google-genai`, 무료 등급) 또는 Claude API (`claude-opus-5-5`, `anthropic`) | 답변 생성, Agent의 tool 선택. 키가 있는 쪽을 자동 선택 |
| Embedding | `intfloat/multilingual-e5-small` (sentence-transformers, 로컬) | Claude API에는 embedding이 없어서 로컬 다국어 모델 사용 |
| Vector store | SQLite BLOB + numpy 내적 (단순 벡터 검색) | 글 34개, chunk 38개라 전수 비교로 충분 |
| MCP | 공식 `mcp` Python SDK 2.x (`MCPServer`, stdio) | |

## 2. 실행 방법

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env        # GEMINI_API_KEY 또는 ANTHROPIC_API_KEY 입력 (없으면 offline 모드)
.\.venv\Scripts\python.exe app.py
```

http://127.0.0.1:5016 을 엽니다. 처음 실행하면 seed 글 34개를 DB에 넣고 embedding 색인을 만듭니다. embedding 모델은 처음 한 번 약 470MB를 내려받습니다.

| 환경 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `GEMINI_API_KEY` | (없음) | https://aistudio.google.com 에서 무료 발급 |
| `ANTHROPIC_API_KEY` | (없음) | 둘 다 없으면 **offline 모드**: 규칙 기반으로 답변하고 tool을 골라서, 화면과 흐름은 그대로 확인할 수 있음 |
| `LLM_PROVIDER` | (자동) | `gemini` \| `claude` \| `offline`. 키가 둘 다 있을 때 고르기 |
| `GEMINI_MODEL` / `CLAUDE_MODEL` | `gemini-3.5-flash` / `claude-opus-5-5` | |
| `LLM_MODE` | | `offline`이면 키가 있어도 Claude를 쓰지 않음 |
| `EMBEDDER` | `sentence` | `hash`: 모델 없이 글자 n-gram 해싱 (테스트용) |
| `DB_PATH` / `PORT` | `data/board.db` / `5016` | |

**LLM 공급자 교체:** Agent·RAG 코드는 Claude Messages API 형식(tool_use, tool_result 블록)만 압니다. `GeminiLLM`([`board/llm.py`](board/llm.py))이 Gemini의 function_call/function_response를 그 형식으로 바꿔 주는 어댑터라서, 공급자를 바꿔도 나머지 코드는 그대로입니다. 무료 등급의 분당 호출 제한(429)은 기다렸다가 다시 시도합니다.

Claude 호출에는 **서버 측 fallback**(`server-side-fallback-2026-07-01`, `fallbacks="default"`)을 켜 두었습니다. 안전 분류기가 요청을 거절(`stop_reason: refusal`)하면 API가 다른 모델로 자동으로 다시 시도합니다. effort는 `medium`입니다.

## 3. 웹 화면

| 화면 | 경로 | 기능 |
| --- | --- | --- |
| 게시글 목록 | `/` | 제목, 작성자, 태그, 작성일, 댓글 수. 키워드와 태그로 필터 |
| 게시글 상세 | `/posts/<id>` | 본문, 댓글, 댓글 작성, **AI 요약** 버튼 (`summarize_thread` tool) |
| 게시글 작성 | `/write` | 제목, 본문, 태그 입력 후 저장. **🤖 AI로 점검** → Agent 결과와 "추천 제목·태그 적용" 버튼 |
| AI 도우미 | `/assistant` | **RAG 탭**: 질문 → 답변, 참고 게시글, 검색된 chunk의 유사도. **Agent 탭**: 요청 → 답변, 사용한 tool, 단계별 실행 과정 |

상단 바에 현재 모드(Claude 또는 offline), embedding 모델, 글과 chunk 수가 표시됩니다.

## 4. API

| Method | Path | 역할 |
| --- | --- | --- |
| GET | `/api/posts?keyword=&tag=` | 게시글 목록 |
| GET | `/api/posts/<id>` | 게시글 상세 (댓글 포함) |
| POST | `/api/posts` | 게시글 작성 → 바로 RAG 색인 |
| POST | `/api/posts/<id>/comments` | 댓글 작성 → 해당 글 다시 색인 |
| POST | `/api/posts/<id>/summary` | AI 요약 (`summarize_thread`) |
| POST | `/api/rag/ask` | `{question}` → 게시판 근거로 답변 |
| POST | `/api/agent/run` | `{request, draft?}` → Agent 실행 |
| GET | `/api/agent/runs/<id>` | Agent 실행 로그 (단계별 trace) |
| GET / POST | `/api/tools`, `/api/tools/<name>` | tool 정의 조회, 직접 호출 |
| GET | `/api/logs/tools` | tool 호출 로그 |

잘못된 입력에는 `400 {"ok": false, "error": {"code": "INVALID_INPUT", "message", "details": [...]}}`을 돌려줍니다.

## 5. 데이터 구조

seed: [`data/seed_posts.json`](data/seed_posts.json). 34개 글이 2026-11-23 ~ 12-14 사이에 있고, 모든 글에 댓글이 달려 있습니다. 주제는 RAG/Agent, 운영체제, 네트워크, 알고리즘, 웹, 회고입니다.
일부러 넣은 글도 있습니다. 중복 탐지용 "프로세스와 스레드 차이…"(#6), 논쟁 댓글 스레드(#23), chunk 분할이 필요한 긴 회고(#20)입니다.

```json
{ "id": 6, "title": "프로세스와 스레드 차이, 문맥 교환 비용은 왜 다른가요?", "body": "...",
  "author": "student13", "tags": ["운영체제", "프로세스", "스레드", "context-switch"],
  "comments": [{"author": "...", "body": "프로세스 전환은 주소 공간이 바뀌니까 ...", "created_at": "..."}],
  "created_at": "2026-12-03T20:10:00" }
```

## 6. RAG 구현 ([`board/rag.py`](board/rag.py))

```
게시글 → 문서(제목+태그+본문+댓글) → chunk(400자, overlap 80) → embedding("passage: ") → SQLite
질문 → embedding("query: ") → 모든 chunk와 cosine → 글별 최고점 → top-4 → z-score로 관련 여부 판단
     → 관련 글 있음: <post id=..> context + 질문 → Claude (출처 [#id] 필수) → 답변 + 참고 게시글
     → 관련 글 없음: LLM을 부르지 않고 "근거가 부족합니다"
```

- **chunking:** 문장 경계로 자르고 80자를 겹칩니다. 두 번째 chunk부터는 앞에 `[제목] 태그`를 붙여서, 잘린 조각도 어떤 글인지 알 수 있게 했습니다.
- **검색은 chunk 단위, context는 글 단위:** 게시글은 대부분 짧아서, 찾은 글은 전체(제목, 본문, 댓글)를 context로 넣습니다. 긴 글만 chunk를 넣습니다.
- **"근거 부족" 판단을 cosine 절대값 대신 z-score로 한 이유:** e5 모델은 무관한 질문도 cosine이 0.80 안팎으로 나옵니다. 그래서 고정 기준값으로는 구분이 안 됐습니다. 대신 "1등 글이 다른 글들보다 얼마나 튀는가"를 봤습니다.

  | 질문 | 1등 cosine | 1등 z |
  | --- | --- | --- |
  | RAG chunk size overlap (관련 있음) | 0.889 | 4.15 |
  | context switching overhead (영어 질문, 관련 있음) | 0.821 | 3.11 |
  | 쿠버네티스 오토스케일링 (게시판에 없음) | 0.821 | 2.46 |
  | 롤 미드 라인전 팁 (무관) | 0.800 | 1.84 |

  관련 질문의 cosine과 무관한 질문의 cosine이 겹칩니다(0.821 = 0.821). z로 보면 2.8을 경계로 나뉩니다.
- **모델 선택:** 처음 쓴 `paraphrase-multilingual-MiniLM`은 "문맥 교환 비용" 질문의 1위가 다익스트라 글이었습니다. 후보 3개를 같은 질문 8개로 비교해서 e5-small을 골랐습니다.

## 7. MCP tool ([`board/tools.py`](board/tools.py), [`mcp_server.py`](mcp_server.py))

tool 로직은 `ToolRegistry` 하나에 있고, **MCP 서버와 Agent가 같은 registry를 씁니다.** 그래서 검증, 오류 응답, 로그가 어디서 부르든 같습니다.

| Tool | 역할 |
| --- | --- |
| `search_posts` | `query`(의미 검색)와 `tag`, `date_from`, `date_to`(필터) 중 하나 이상 |
| `get_post` | ID로 본문, 태그, 댓글 조회 |
| `summarize_thread` | 글과 댓글 흐름 요약, 논쟁 신호 댓글 표시 |
| `suggest_tags` | 비슷한 글들의 태그와 키워드로 기존 태그 추천 |
| `detect_duplicate` | 초안과 유사한 글 + 중복 가능성 높음/중간/낮음 |
| `create_post_draft` | 상황, 시도한 것, 질문 구조의 초안과 개선 제목 |
| `topic_report` | 기간별 태그 빈도와 댓글 많은 글 |

- **입력 검증:** JSON schema(타입, 범위, 날짜 형식, 필수값, 알 수 없는 필드)로 검사합니다. 실패하면 `INVALID_INPUT`과 이유 목록을 돌려줍니다.
- **오류 응답:** `UNKNOWN_TOOL`, `INVALID_INPUT`, `NOT_FOUND`, `INTERNAL_ERROR`. MCP에서는 `is_error=true`로도 표시합니다.
- **호출 로그:** 모든 호출을 `tool_calls` 테이블과 `logs/tool_calls.jsonl`에 남깁니다. 호출 경로(web, agent, mcp), 입력, 성공 여부, 소요 시간이 기록됩니다.
- **확인 방법:**
  - `.\.venv\Scripts\python.exe scripts\mcp_client_demo.py`: 실제 MCP 프로토콜로 서버를 띄우고 `tools/list`, `tools/call`(정상 4건, 오류 2건)을 실행합니다. 결과는 [`results/mcp_client_demo.txt`](results/mcp_client_demo.txt)에 있습니다.
  - Claude Desktop이나 Claude Code에 `command: <venv python>`, `args: [mcp_server.py]`로 등록해 쓸 수도 있습니다.

## 8. Agent 처리 흐름 ([`board/agent.py`](board/agent.py))

```
요청 → ① 유형 분류(키워드 규칙) → ② 유형별로 허용할 tool만 Claude에게 제공
     → ③ 반복 (최대 6단계)
           Claude: tool_use 또는 최종 답변
           코드: 안전장치 검사 → registry.call() → tool_result(is_error 포함)를 대화에 추가
     → ④ 최종 답변 + "사용한 도구" + "실패한 도구 호출" → agent_runs 테이블에 trace 저장
```

| 요청 유형 | 예시 | 허용 tool |
| --- | --- | --- |
| 게시판 질문 답변 | "프로세스와 스레드 차이를 설명한 글을 찾아줘" | search_posts, get_post |
| 중복 글 확인 | "이 질문을 새 글로 올려도 될까?" | detect_duplicate, get_post, search_posts |
| 글쓰기 보조 | "제목과 태그를 추천해줘" | suggest_tags, create_post_draft, search_posts |
| 새 글 초안 점검 (AI로 점검) | 초안 + 위 질문 | detect_duplicate, get_post, suggest_tags, create_post_draft |
| 댓글 요약 | "23번 게시글 댓글 흐름을 정리해줘" | summarize_thread, get_post, search_posts |
| 운영자 보조 | "논쟁이 심한 댓글이 있는지 봐줘" | topic_report, summarize_thread, search_posts |
| 주간 리포트 | "이번 주 많이 나온 주제를 알려줘" | topic_report, search_posts |

**안전장치**

| 위험 | 처리 |
| --- | --- |
| 끝없이 반복 | 최대 6단계. 마지막 직전 단계에 "이번에 마무리하라"는 안내를 보내고, 넘으면 `stopped_by=max_steps` |
| 같은 tool 무한 반복 | 같은 tool과 같은 입력은 `DUPLICATE_CALL`로 차단. tool당 최대 3회(`TOOL_LIMIT`) |
| 엉뚱한 tool | 유형에 없는 tool은 `TOOL_NOT_ALLOWED` |
| tool 없이 지어내기 | tool을 한 번도 안 쓰고 끝내려 하면 한 번 되돌려 검색하게 함 |
| tool 실패 | `is_error` tool_result로 Claude에게 알려 주고, 최종 답변 끝에 "실패한 도구 호출: get_post → NOT_FOUND"를 붙임 |
| 거절, 토큰 초과 | `stop_reason`이 `refusal`이나 `max_tokens`면 그 사실을 답변에 표시 |

## 9. 통합 시나리오 결과

입력 (글쓰기 화면 → 🤖 AI로 점검):
> 프로세스와 스레드 차이를 공부했는데 문맥 교환 비용이 아직 헷갈립니다. 이 질문을 게시판에 올려도 될까요?

Gemini(`gemini-3.5-flash`)가 고른 실행 과정: `detect_duplicate` → `get_post(6)` → `suggest_tags`
(`create_post_draft`도 쓸 수 있었지만 부르지 않았습니다. 시스템 지시의 작업 순서가 "detect_duplicate → get_post → suggest_tags"였고, 제목 개선은 모델이 직접 쓸 수 있기 때문입니다. 반면 offline 규칙은 `create_post_draft`까지 4개를 고정 순서로 부릅니다.)

```
## 중복 가능성
높음

## 관련 게시글
- [#6] 프로세스와 스레드 차이, 문맥 교환 비용은 왜 다른가요?
  - 관련 이유: 같은 질문(문맥 교환 비용 차이와 원인: TLB 비우기, 캐시 비용)에 이미 상세한 답변과 댓글이 있음

## 제안
새 글보다는 기존 글 [#6]에 댓글로 묻는 것을 추천합니다. 다른 관점이 있어 새 글을 쓴다면
상황 / 시도한 것 / 헷갈리는 지점을 명시해 주세요.

## 개선된 제목
[운영체제] 프로세스와 스레드의 문맥 교환(Context Switch) 비용 차이 발생 원인

## 추천 태그
스레드, 프로세스, context-switch, 운영체제
---
사용한 도구: detect_duplicate, get_post, suggest_tags
```

## 10. 테스트 질문 5개

전체 결과: Gemini [`results/test_questions_gemini.md`](results/test_questions_gemini.md), offline 규칙 [`results/test_questions_offline.md`](results/test_questions_offline.md). 다시 만들려면 `scripts\run_test_questions.py`를 실행하면 됩니다.

| # | 질문 | 결과 |
| --- | --- | --- |
| 1 | [RAG] RAG에서 chunk size와 overlap은 어떻게 정하나요? | #1만 관련(z 4.74). Gemini가 #1 본문과 댓글을 근거로 분할 기준과 overlap 10~20%를 출처 [#1]과 함께 답변 |
| 2 | [RAG] 쿠버네티스 파드 오토스케일링은 어떻게 설정하나요? | 1등 z 2.62 < 2.8 → **근거 부족**, LLM 호출 안 함 |
| 3 | [Agent] 프로세스와 스레드 차이를 설명한 글을 찾아줘 | 게시판 질문 답변 → `search_posts → get_post(6)`, #6의 TLB·페이지 테이블 설명 정리 |
| 4 | [Agent] 논쟁이 심한 댓글이 있는지 봐줘 | 운영자 보조 → `topic_report`로 댓글 많은 글을 찾고 → `summarize_thread(23)`, 논쟁 댓글 3개와 사과로 마무리된 흐름 |
| 5 | [Agent] 이번 주 많이 나온 주제를 알려줘 | 주간 리포트 → `topic_report`, RAG·embedding / AI 공부법 토론 / Agent 디버깅으로 묶어 설명 |

자동 테스트: `.\.venv\Scripts\python.exe -m pytest -q` → **34 passed**.
API, RAG(chunk, 의미 검색, 근거 부족, 중복), tool(검증, 오류, 로그), Agent, MCP(stdio)를 다룹니다.
Gemini 어댑터의 형식 변환도 가짜 client로 검사합니다. Agent 테스트는 LLM 응답을 흉내 내는 가짜 LLM으로 안전장치를 확인합니다: tool_result 왕복, 중복 차단, 최대 단계, 실패 반영, 허용 안 된 tool.

## 11. 구현하며 배운 점

- **RAG의 핵심은 "언제 모른다고 할지"였다.** 검색은 늘 무언가를 1등으로 돌려준다. 그래서 근거가 정말 있는지 판단하는 기준이 답변 품질을 좌우했다. cosine 절대값은 모델마다 분포가 달라서 쓸 수 없었고, 상대적인 기준(z-score)이 훨씬 안정적이었다.
- **embedding 모델도 직접 비교해 봐야 한다.** 다국어 모델이라도 한국어 기술 용어 검색에서 1위가 엉뚱하게 나왔다. 같은 질문 세트로 모델 3개를 비교한 게 가장 효과가 컸다. e5 계열은 `query:`, `passage:` 접두어를 붙여야 제대로 동작한다.
- **tool use와 MCP는 층이 다르다.** tool use는 모델과 앱 사이의 약속(모델이 `tool_use`를 출력하면 앱이 실행)이다. MCP는 앱과 서비스 사이의 약속(도구 목록과 호출 형식의 표준)이다. 로직을 registry 하나로 두니 같은 tool을 Agent, MCP, 웹 API에서 그대로 쓸 수 있었다.
- **Agent의 대부분은 안전장치 코드다.** 루프 자체는 열 줄 정도다. 나머지는 반복 제한, 중복 차단, 실패 전달, 로그 같은 "모델이 이상하게 굴 때"를 위한 코드였다. 유형별로 tool을 좁혀 주는 것만으로도 엉뚱한 호출이 줄었다.

## 12. 한계점과 개선 아이디어

- **요청 유형 분류가 키워드 규칙이다.** "이거 올려도 돼?"처럼 키워드가 없으면 기본값(질문 답변)으로 간다. Claude에게 분류를 맡기거나(분류용 호출 1회), 분류 없이 모든 tool을 주고 모델이 고르게 하는 방식과 비교해 볼 만하다.
- **z-score 기준은 글 34개로 정했다.** 글이 많아지거나 한 주제에 몰리면 분포가 바뀐다. 키워드 검색(BM25)과 섞는 hybrid search, 또는 Claude에게 "이 글들이 근거가 되는가"를 판정시키는 reranker 단계를 추가하면 좋겠다.
- **게시글 30개면 RAG 없이 전부 넣는 게 더 정확할 수 있다.** 34개 글 전체가 약 1.5만 토큰이라, prompt caching과 함께 통째로 넣는 방식과 비교 실험을 해 보고 싶다.
- **offline 모드는 흐름 확인용이다.** 제목 개선이나 요약은 LLM 모드에서만 제대로 된 문장이 나온다.
- **무료 등급은 느릴 때가 있다.** 분당 호출 제한에 걸리면 재시도하느라 Agent 한 번에 1분 넘게 걸리기도 했다(질문 4: 88초).
- 로그인, 수정, 삭제는 과제 범위 밖이라 구현하지 않았다.
