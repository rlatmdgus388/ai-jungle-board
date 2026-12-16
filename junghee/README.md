# AI 게시판 도우미 | WEEK16

> 학습 게시판에 **RAG · Tool Use · MCP · Agent**를 붙인 웹 앱입니다.
> 만들면서 가장 많이 고민한 것은 **모델에게 무엇을, 얼마나, 언제 보여 줄지(컨텍스트 윈도우 관리)** 였습니다.

김정희 · 크래프톤 정글 16주차

![글쓰기 화면에서 AI로 점검을 누른 결과: 중복 가능성 높음, 관련 글 #6, 개선 제목과 추천 태그](images/write-ai-check.jpg)

## 목차

| 번호 | 내용 |
| --- | --- |
| 01 | [프로젝트 소개](#01-프로젝트-소개) |
| 02 | [전체 아키텍처](#02-전체-아키텍처) |
| 03 | [RAG: 근거가 있을 때만 답한다](#03-rag-근거가-있을-때만-답한다) |
| 04 | [Tool Use & MCP: 모델은 요청하고 앱이 실행한다](#04-tool-use--mcp-모델은-요청하고-앱이-실행한다) |
| 05 | [Agent: 루프와 안전장치](#05-agent-루프와-안전장치) |
| 06 | [통합 시나리오: 새 글 AI 점검](#06-통합-시나리오-새-글-ai-점검) |
| 07 | [컨텍스트 윈도우: 무엇을, 얼마나, 언제](#07-컨텍스트-윈도우-무엇을-얼마나-언제) |
| 08 | [직접 실험과 코드 개선](#08-직접-실험과-코드-개선) |
| 09 | [배운 점](#09-배운-점) |
| 10 | [기술 스택 및 실행 방법](#10-기술-스택-및-실행-방법) |
| 11 | [웹 화면, API, 데이터 구조](#11-웹-화면-api-데이터-구조) |
| 12 | [테스트 질문 5개](#12-테스트-질문-5개) |
| 13 | [한계점 및 개선 아이디어](#13-한계점-및-개선-아이디어) |

01~09는 발표 순서이고, 10~13은 과제 제출용 자료입니다. 코드는 [`ai-board/`](ai-board/)에 있고, 구현 세부 설명은 [`ai-board/README.md`](ai-board/README.md)에도 있습니다.

---

## 01 프로젝트 소개

### 문제

- 학습 게시판에는 **같은 질문이 반복**해서 올라오고, 답이 달린 글을 찾기 어렵습니다.
- AI에게 그냥 물으면 게시판에 없는 내용도 **일반 지식으로 그럴듯하게** 답합니다. 어디까지가 게시판 근거인지 알 수 없습니다.

### 만든 것

| 기능 | 화면 | 이번 주 개념 |
| --- | --- | --- |
| 게시판 글을 근거로 질문에 답하기 (출처 `[#번호]`) | AI 도우미 › RAG | RAG |
| 새 글 점검: 중복 확인, 제목 개선, 태그 추천 | 글쓰기 › 🤖 AI로 점검 | Agent + Tool Use |
| 댓글 요약, 논쟁 댓글 확인, 주간 리포트 | AI 도우미 › Agent, 게시글 상세 | Agent + Tool Use |
| 외부 AI 클라이언트에서 게시판 도구 쓰기 | (MCP 서버, stdio) | MCP |

### 목표

1. **근거가 있을 때만 답하고, 없으면 "근거가 부족하다"고 말한다.**
2. 같은 도구를 **웹 API, Agent, MCP 어디서 부르든 같은 규칙**(검증, 오류, 로그)으로 처리한다.
3. Agent가 **어떤 도구를 어떤 순서로 썼는지** 화면과 DB에 남긴다.

### 기술 스택 요약

Flask · SQLite · 로컬 embedding(`intfloat/multilingual-e5-small`) · LLM은 Gemini 또는 Claude(키가 없으면 offline 규칙 모드) · 공식 `mcp` Python SDK. 자세한 내용은 [10장](#10-기술-스택-및-실행-방법)에 있습니다.

---

## 02 전체 아키텍처

```mermaid
flowchart LR
    UI["Browser UI<br/>HTML · JS"] -->|HTTP| API["Flask API<br/>app.py"]

    API -->|"A. /api/rag/ask"| RAG["RAG<br/>board/rag.py"]
    RAG --> EMB["Embedding Model<br/>multilingual-e5-small (로컬)"]
    RAG --> CHK{"관련 글이 있나?<br/>z ≥ 2.8"}
    CHK -->|있음| LLM["LLM<br/>Gemini / Claude"]
    CHK -->|없음| NO["근거 부족 응답<br/>LLM 호출 안 함"]

    API -->|"B. /api/agent/run"| AG["Agent 루프<br/>board/agent.py"]
    AG <-->|"tool_use / tool_result"| LLM
    AG -->|"registry.call()"| REG["ToolRegistry<br/>tool 7개 · 검증 · 로그"]

    EXT["External MCP Client<br/>Claude Desktop 등"] -->|"C. stdio"| MCPS["MCP Server<br/>mcp_server.py"]
    MCPS -->|"registry.call()"| REG

    API -->|"/api/tools, AI 요약 버튼"| REG
    REG --> RAG
    REG --> DB[("SQLite")]
    RAG --> DB
    API --> DB
```

| 경로 | 흐름 | 결과 |
| --- | --- | --- |
| A. 질문 답변 | 질문 → embedding 검색 → 관련성 판단 → LLM → 답변 | 출처 `[#번호]`가 붙은 답변, 또는 "근거 부족" |
| B. 글쓰기 점검 | 초안 → Agent → (LLM이 tool 선택 → ToolRegistry 실행) 반복 → 최종 제안 | 중복 가능성, 관련 글, 개선 제목, 추천 태그 |
| C. 외부 클라이언트 | MCP 클라이언트 → MCP Server → ToolRegistry | tool 결과 JSON (`is_error` 표시) |

- **내부 Agent는 MCP를 거치지 않습니다.** 같은 프로세스 안에서 `ToolRegistry`를 직접 부릅니다. MCP 서버는 외부 클라이언트를 위한 입구입니다.
- 세 경로가 **같은 `ToolRegistry`** 를 쓰기 때문에 입력 검증, 오류 형식, 호출 로그가 같습니다.

---

## 03 RAG: 근거가 있을 때만 답한다

### 설정 (코드 기준)

| 항목 | 값 | 위치 |
| --- | --- | --- |
| 게시글 / chunk | 34개 / 38개 (#1은 2개, #20은 3개, #23은 2개로 나뉨) | `data/seed_posts.json` |
| chunk 크기 / overlap | 400자 / 80자, 문장 경계 기준 | `rag.py` `CHUNK_SIZE`, `CHUNK_OVERLAP` |
| embedding | `intfloat/multilingual-e5-small`, `query:` / `passage:` 접두어 | `embeddings.py` |
| 검색 개수 | top-4 (글 단위) | `rag.py` `TOP_K` |
| 관련성 기준 | z-score ≥ 2.8 | `embeddings.py` `min_z` |
| 벡터 저장 | SQLite `chunks.vector` (BLOB), numpy로 전수 비교 | `db.py`, `rag.py` |

### 색인: 글을 넣을 때

```mermaid
flowchart LR
    P["게시글"] --> D["문서 만들기<br/>제목 + 태그 + 본문 + 댓글"]
    D --> C["chunk 나누기<br/>400자 · overlap 80"]
    C --> H["2번째 chunk부터<br/>앞에 '[제목] 태그' 붙이기"]
    H --> E["embedding<br/>'passage: ' 접두어"]
    E --> S[("chunks 테이블")]
```

앱을 처음 켤 때 chunk가 없으면 전체를 색인하고, 글이나 댓글을 새로 쓰면 **그 글만 다시 색인**합니다.

### 질문: 답을 만들 때

```mermaid
flowchart TD
    Q["질문"] --> QE["embedding<br/>'query: ' 접두어"]
    QE --> COS["chunk 38개와 cosine 비교"]
    COS --> BEST["글마다 가장 높은 chunk 점수"]
    BEST --> Z["전체 글 점수 분포에서 z-score 계산"]
    Z --> TOP["상위 4개 글"]
    TOP --> F{"z ≥ 2.8인 글이 있나?"}
    F -->|없음| NO["근거 부족 응답<br/>LLM 호출 안 함"]
    F -->|있음| CTX["관련 글만 context로<br/>짧은 글: 글 전체 · 긴 글: 해당 chunk"]
    CTX --> LLM["LLM: context만 근거로, [#번호] 인용"]
    LLM --> ANS["답변 + 참고 게시글"]
```

- **top-4가 모두 LLM에 가지는 않습니다.** 4개 중 z ≥ 2.8인 글만 context에 들어갑니다.
- **검색은 chunk 단위, context는 글 단위입니다.** 문서 길이가 1,200자(`CHUNK_SIZE × 3`) 이하면 글 전체를, 넘으면 찾은 chunk만 넣습니다. seed 글은 가장 긴 문서가 659자라서 **지금 데이터에서는 항상 글 전체가 들어갑니다.**
- 시스템 프롬프트 규칙: context만 근거로 쓰고, 일반 지식으로 빈칸을 채우지 않고, 문장마다 `[#번호]`를 붙이고, 답할 수 없으면 "근거가 부족합니다"라고 말한다.

![RAG 답변 화면: #1만 z 4.74로 사용되고, #3은 z 1.44로 기준 미달](images/rag-answer.jpg)

### 왜 cosine 대신 z-score인가

e5 모델은 상관없는 질문에도 cosine이 0.8 안팎으로 나옵니다. 그래서 **"1등 글이 다른 글들보다 얼마나 튀는가"** 로 판단했습니다.

| 질문 | 게시판에 답이 있나 | 1등 cosine | 1등 z |
| --- | --- | --- | --- |
| RAG chunk size overlap | 있음 (#1) | 0.904 | **4.41** |
| context switching overhead (영어) | 있음 (#6) | 0.822 | **3.15** |
| 쿠버네티스 파드 오토스케일링은 어떻게 설정하나요? | 없음 | 0.817 | 2.62 |
| 쿠버네티스 오토스케일링 | 없음 | 0.807 | 2.28 |
| 롤 미드 라인전 팁 | 없음 | 0.799 | 1.93 |

*2026-12-16 현재 색인(글 34개, chunk 38개)에서 다시 측정한 값입니다.*

답이 있는 영어 질문(0.822)과 답이 없는 질문(0.817)의 cosine 차이는 0.005밖에 안 됩니다. z로 보면 3.15와 2.62로 2.8을 사이에 두고 나뉩니다.

<details>
<summary>embedding 모델을 고른 과정</summary>

- 처음 쓴 `paraphrase-multilingual-MiniLM`은 "문맥 교환 비용" 질문에서 1위로 다익스트라 글을 돌려줬습니다.
- 후보 3개를 같은 질문 8개로 비교해 `multilingual-e5-small`을 골랐습니다. 비교 원자료는 이 레포에 남아 있지 않고, 결과로 고른 모델과 기준값만 코드에 있습니다.
- e5 계열은 질문에 `query: `, 문서에 `passage: `를 붙여야 제대로 동작합니다.
- 모델을 내려받을 수 없을 때를 위해 글자 n-gram 해싱(`HashingEmbedder`, 기준 z ≥ 2.5)도 있습니다. 테스트에서 씁니다.

</details>

---

## 04 Tool Use & MCP: 모델은 요청하고 앱이 실행한다

### 다섯 가지 질문

**1. LLM은 게시판 데이터를 어떻게 조회하나요?**
모델은 DB에 직접 접근하지 않습니다. 앱이 tool 정의(이름, 설명, JSON schema)를 넘기면, 모델은 "이 tool을 이 입력으로 불러 달라"(`tool_use`)고 출력합니다. 앱이 실행하고 결과를 `tool_result`로 대화에 붙입니다.

**2. 모델과 앱은 무엇을 나눠 맡나요?**

| 모델이 정하는 것 | 앱(코드)이 맡는 것 |
| --- | --- |
| 어떤 tool을 어떤 입력으로 부를지 | 어떤 tool을 보여 줄지 (요청 유형별 허용 목록) |
| 결과를 보고 더 부를지, 멈출지 | 입력 검증, 실제 실행, 오류 응답 |
| 최종 답변 문장 | 반복 제한, 중복 차단, 로그 저장 |

**3. 왜 MCP를 썼나요?**
같은 도구를 **다른 AI 클라이언트**(Claude Desktop, Claude Code 등)에서도 쓰게 하려고요. MCP는 도구 목록(`tools/list`)과 호출(`tools/call`)의 표준 형식이라, 클라이언트마다 연동 코드를 따로 만들 필요가 없습니다.

**4. 직접 호출과 MCP 호출은 어떻게 다른가요?**
내부 Agent는 같은 프로세스에서 `registry.call()`을 바로 부릅니다. 외부 클라이언트는 `mcp_server.py`를 stdio로 띄우고 MCP 메시지로 부릅니다. 두 길 모두 끝에서는 같은 `registry.call()`에 도착합니다.

**5. 여기서는 MCP를 어떻게 구현했나요?**
공식 `mcp` SDK 2.x의 `MCPServer("jungle-board")`에 함수 7개를 `@mcp.tool()`로 등록했습니다. 각 함수는 `registry.call(name, args, source="mcp")`를 부르고, 결과 JSON을 `CallToolResult`(`is_error = not ok`)로 돌려줍니다.

```mermaid
flowchart LR
    AG["Internal Agent"] -->|"source = agent:gemini 등"| REG
    WEB["Web API<br/>/api/tools/(name)"] -->|"source = web:api"| REG
    EXT["External MCP Client"] -->|"tools/list · tools/call<br/>(stdio)"| MCPS["MCP Server"]
    MCPS -->|"source = mcp"| REG["ToolRegistry<br/>이름 확인 → schema 검증 → 실행 → 로그"]
    REG --> T1["search_posts"]
    REG --> T2["get_post"]
    REG --> T3["summarize_thread"]
    REG --> T4["suggest_tags"]
    REG --> T5["detect_duplicate"]
    REG --> T6["create_post_draft"]
    REG --> T7["topic_report"]
```

### tool 7개

| Tool | 역할 | 주요 입력 | 출력 |
| --- | --- | --- | --- |
| `search_posts` | 의미 검색, 태그·날짜 필터 | `query`, `tag`, `date_from`, `date_to` 중 하나 이상, `limit` 1~10 | 글 목록 (점수, z, 관련 여부) |
| `get_post` | 글 하나 전체 조회 | `post_id` ≥ 1 | 본문, 태그, 댓글 전체 |
| `summarize_thread` | 댓글 흐름 요약, 논쟁 신호 표시 | `post_id` | 요약, 논쟁 댓글, `is_heated` |
| `suggest_tags` | 게시판에 있는 태그 중 추천 | `title` 2~200자, `body`, `max_tags` 1~5 | 태그, 후보 점수 |
| `detect_duplicate` | 중복 가능성 판단 | `title`, `body` | 높음(z ≥ 3.8) / 중간(z ≥ 3.0) / 낮음, 후보 글 |
| `create_post_draft` | 상황·시도한 것·질문 구조의 초안 | `title`, `body` | 개선 제목, 초안 본문, 태그 |
| `topic_report` | 기간별 태그 빈도, 댓글 많은 글 | `date_from`, `date_to` (기본 최근 7일) | 글 수, 상위 태그, 댓글 많은 글 |

### MCP 호출 흐름과 실제 기록

1. 클라이언트가 `tools/list`로 도구 7개의 이름, 설명, 입력 형식을 받습니다.
2. `tools/call`로 하나를 부릅니다.
3. MCP 서버가 `None` 인자를 빼고 `registry.call()`에 넘깁니다.
4. registry가 **이름 확인 → schema 검증 → 실행** 순서로 처리하고, 성공이든 실패든 로그를 남깁니다.
5. 결과는 `{"ok": ..., "tool": ..., "result" 또는 "error": ...}` JSON이고, 실패면 `is_error=True`입니다.

`scripts/mcp_client_demo.py`가 실제 MCP 프로토콜로 서버를 띄워 호출한 기록([`results/mcp_client_demo.txt`](ai-board/results/mcp_client_demo.txt))에서 발췌했습니다.

```text
=== tools/call get_post {"post_id": 6}  (is_error=False)
{ "ok": true, "tool": "get_post",
  "result": { "id": 6, "title": "프로세스와 스레드 차이, 문맥 교환 비용은 왜 다른가요?",
              "tags": ["context-switch", "스레드", "운영체제", "프로세스"],
              "comments": [ { "author": "student04", "body": "프로세스 전환은 주소 공간이 바뀌니까 페이지 테이블을 바꾸고 TLB가 비워지는 비용이 추가돼요. …" },
                            { "author": "student15", "body": "캐시도 다시 데워야 해서 체감 비용은 더 커요. …" } ] } }

=== tools/call get_post {"post_id": 9999}  (is_error=True)
{ "ok": false, "tool": "get_post",
  "error": { "code": "NOT_FOUND", "message": "9999번 게시글이 없습니다", "details": [] } }

=== tools/call search_posts {"limit": 50}  (is_error=True)
{ "ok": false, "tool": "search_posts",
  "error": { "code": "INVALID_INPUT", "message": "입력값이 올바르지 않습니다",
             "details": ["'limit'는 10 이하여야 합니다"] } }
```

### 검증, 오류, 로그는 어느 층에서 처리하나

| 무엇 | 어디서 | 내용 |
| --- | --- | --- |
| 입력 검증 | `ToolRegistry.call()` → `validate()` | 필수값, 타입, 범위, 길이, 날짜 형식, 알 수 없는 필드 |
| 오류 응답 | `ToolRegistry.call()` | `UNKNOWN_TOOL`, `INVALID_INPUT`, `NOT_FOUND`, `INTERNAL_ERROR` |
| tool 호출 로그 | `ToolRegistry._log()` | `tool_calls` 테이블 + `logs/tool_calls.jsonl` (경로, 입력, 성공 여부, 소요 시간) |
| Agent 실행 기록 | `Agent.run()` | `agent_runs` 테이블 (요청, 유형, 단계별 trace, 최종 답변) |

- **MCP 기록과 Agent 기록은 `source`로 구분합니다.** MCP로 부르면 `source="mcp"`, Agent가 부르면 `source="agent:gemini"`처럼 남습니다. MCP 호출에는 `agent_runs` 기록이 없습니다.
- **MCP의 `tools/list` 형식은 파이썬 함수 서명에서 자동으로 만들어져서 범위 정보가 없습니다.** 예를 들어 `limit`는 "정수, 기본값 5"로만 보입니다. 그래서 `limit=50`은 MCP 층을 통과하고 **registry 검증에서 막힙니다**(위 기록). Agent에는 registry의 schema(`maximum: 10` 포함)를 그대로 넘깁니다.
- Agent가 스스로 막은 호출(`DUPLICATE_CALL`, `TOOL_NOT_ALLOWED`, `TOOL_LIMIT`)은 registry까지 가지 않으므로 `tool_calls`에는 없고 `agent_runs` trace에만 남습니다.

---

## 05 Agent: 루프와 안전장치

```mermaid
flowchart TD
    R["요청 또는 글 초안"] --> C["① 요청 유형 분류<br/>키워드 규칙 classify()"]
    C --> T["② 유형별 허용 tool만 정의로 전달<br/>+ 시스템 프롬프트(진행 방법)"]
    T --> D{"③ LLM 결정<br/>최대 6단계"}
    D -->|tool_use| G{"코드 검사<br/>중복 · 허용 · 횟수"}
    G -->|통과| X["registry.call()"]
    G -->|차단| E["오류 결과로 대체"]
    X --> O["tool_result 추가<br/>fit_tool_result: 6,000자 이내"]
    E --> O
    O --> D
    D -->|"tool 없이 답하려 함 (첫 1회)"| N["되돌림:<br/>먼저 tool로 확인하라"]
    N --> D
    D -->|최종 답변| F["④ 답변 + 사용한 도구 + 실패한 호출<br/>agent_runs에 trace 저장"]
    D -->|"refusal · max_tokens · 6단계 초과"| F
```

### 요청 유형과 분류

분류는 LLM이 아니라 **키워드 규칙**입니다(결과가 예측 가능하고 테스트하기 쉬움). 위에서부터 먼저 맞는 유형으로 정합니다.

| 유형 | 분류 조건 | 허용 tool |
| --- | --- | --- |
| 새 글 초안 점검 | 초안이 함께 오면 | detect_duplicate, search_posts, get_post, suggest_tags, create_post_draft |
| 주간 리포트 | 이번주, 주간, 많이나온, 트렌드, 리포트 | topic_report, search_posts |
| 운영자 보조 | 논쟁, 싸움, 심한댓글, 과열, 신고, 분위기 | topic_report, search_posts, summarize_thread, get_post |
| 댓글 요약 | "댓글" + 요약·정리·흐름 | search_posts, get_post, summarize_thread |
| 중복 글 확인 | 올려도, 중복, 비슷한글, 새글로, 이미있 | detect_duplicate, search_posts, get_post |
| 글쓰기 보조 | 제목, 태그, 초안, 다듬 | suggest_tags, create_post_draft, search_posts |
| 게시판 질문 답변 | 그 외 전부 | search_posts, get_post |

### 프롬프트가 제시하는 순서 vs 모델이 고르는 것 vs 코드가 강제하는 것

- **프롬프트가 제시:** 초안 점검 유형의 진행 방법은 "1) detect_duplicate로 유사 글 찾기 → 2) 가장 비슷한 글을 get_post로 읽기 → 3) suggest_tags"이고, 최종 답변은 `중복 가능성 / 관련 게시글 / 제안 / 개선된 제목 / 추천 태그` 순서로 쓰라고 지시합니다.
- **모델이 고름:** 실제로 어떤 tool을 몇 번, 한 단계에 몇 개씩 부를지, 언제 멈출지. 그래서 실행마다 달라질 수 있습니다([06장](#06-통합-시나리오-새-글-ai-점검)).
- **코드가 강제:** 허용 목록 밖의 tool, 같은 입력 반복, tool당 4번째 호출, 7번째 단계는 모델이 원해도 실행되지 않습니다.

### LLM 모드와 offline 모드

| | LLM 모드 (Gemini / Claude) | offline 모드 (키 없음) |
| --- | --- | --- |
| tool 선택 | 모델이 `tool_use`로 선택 | 규칙 계획자가 유형별 고정 순서로 선택 |
| 초안 점검 순서 | 모델마다 다름 (예: 3개만 호출) | detect_duplicate → get_post → suggest_tags → create_post_draft |
| 최종 답변 | 모델이 작성 | tool 결과를 템플릿으로 정리 |
| 쓰임 | 실제 사용 | 키 없이 화면과 루프 흐름 확인 |

Gemini는 `GeminiLLM` 어댑터가 function_call 응답을 Claude의 `tool_use` 형식으로 바꿔 주므로, Agent 코드는 공급자를 몰라도 됩니다.

### 안전장치

| 장치 | 막는 문제 | 동작 |
| --- | --- | --- |
| 최대 6단계 (`MAX_STEPS`) | 끝없이 도는 루프 | 5단계째에 "다음이 마지막"이라고 알리고, 넘으면 `stopped_by=max_steps` |
| `DUPLICATE_CALL` | 같은 tool을 같은 입력으로 반복 | 실행하지 않고 "이전 결과를 쓰라"는 오류 반환 |
| `TOOL_LIMIT` | 한 tool만 계속 부름 | tool당 최대 3회 |
| `TOOL_NOT_ALLOWED` | 요청과 상관없는 tool 사용 | 유형별 허용 목록 밖이면 차단 |
| 근거 확인 되돌림 | tool 없이 답을 지어냄 | tool을 한 번도 안 쓰고 끝내려 하면 한 번 되돌림 |
| 실패 반영 | 실패를 숨기고 답함 | `is_error` 결과를 모델에 주고, 답변 끝에 "실패한 도구 호출"을 붙임 |
| `fit_tool_result` | 긴 결과가 잘려 정보가 말없이 사라짐 | 6,000자 안으로 줄이되 줄인 사실을 표시 ([08장](#08-직접-실험과-코드-개선)) |
| `refusal`, `max_tokens` 처리 | 모델이 답을 끝내지 못함 | 그 사실을 답변에 표시하고 종료 |

---

## 06 통합 시나리오: 새 글 AI 점검

**입력** (글쓰기 화면 → 🤖 AI로 점검)

> 제목: 프로세스와 스레드 차이를 공부했는데 문맥 교환 비용이 아직 헷갈립니다.
> 본문: 이 질문을 게시판에 올려도 될까요?

아래는 2026-12-16 발표 자료용으로 다시 실행한 run #10입니다. 기본 모델 `gemini-3.5-flash`가 503(수요 과다)을 돌려줘서 `GEMINI_MODEL=gemini-2.5-flash`로 바꿔 실행했습니다.

```mermaid
sequenceDiagram
    participant U as 사용자 (글쓰기 화면)
    participant A as Agent 루프
    participant M as LLM (Gemini)
    participant R as ToolRegistry

    U->>A: 초안 + AI로 점검
    Note over A: 유형 분류: 새 글 초안 점검<br/>허용 tool 5개만 전달
    A->>M: 시스템 프롬프트 + tool 정의 + 초안
    M-->>A: step 1: detect_duplicate
    A->>R: detect_duplicate(title, body)
    R-->>A: 중복 가능성 높음, 1위 #6
    A->>M: tool_result
    M-->>A: step 2: get_post(6), suggest_tags
    A->>R: get_post(6)
    R-->>A: #6 본문 + 댓글 2개
    A->>R: suggest_tags(title, body)
    R-->>A: 스레드, 프로세스, context-switch, 운영체제
    A->>M: tool_result 2개
    M-->>A: step 3: 최종 답변 (end_turn)
    A-->>U: 답변 + 사용한 도구 + 참고 게시글 + 실행 과정
    Note over A: agent_runs에 run #10 저장
```

![Agent 실행 과정: step 1 detect_duplicate, step 2 get_post와 suggest_tags, step 3 최종 답변](images/agent-trace.jpg)

### 두 번의 실행 비교

| 항목 | 2026-12-14 기록 (`gemini-3.5-flash`) | 2026-12-16 run #10 (`gemini-2.5-flash`) |
| --- | --- | --- |
| tool 호출 | detect_duplicate → get_post(6) → suggest_tags (단계마다 1개) | detect_duplicate → [get_post(6) + suggest_tags] (step 2에서 2개 동시) |
| 중복 가능성 / 관련 글 | 높음 / #6 | 높음 / #6 |
| 제안 | 새 글 대신 #6에 댓글로 질문 | 새 글 대신 #6에 댓글로 질문 |
| 개선된 제목 | [운영체제] 프로세스와 스레드의 문맥 교환(Context Switch) 비용 차이 발생 원인 | 프로세스와 스레드 문맥 교환 비용 차이 질문 (기존 글 보완) |
| 추천 태그 | 스레드, 프로세스, context-switch, 운영체제 | 스레드, 프로세스, context-switch, 운영체제 |

- 두 실행 모두 `create_post_draft`는 부르지 않았습니다. 허용 목록에는 있지만, 프롬프트가 제시한 순서에 없고 제목은 모델이 직접 쓸 수 있기 때문으로 보입니다.
- **순서와 묶는 방식은 모델이 정했습니다.** 코드가 보장한 것은 허용된 5개 안에서만 호출, 같은 입력 반복 없음, 단계 기록입니다.
- **AI 점검은 글을 저장하지 않습니다.** "추천 제목·태그 적용" 버튼은 입력칸만 채우고, 저장은 사용자가 "저장"을 눌러야 `POST /api/posts`로 됩니다. 저장되는 것은 실행 기록(`agent_runs`)뿐입니다.

<details>
<summary>2026-12-14 기록의 최종 답변 전문</summary>

출처: [`ai-board/results/test_questions_gemini.md`](ai-board/results/test_questions_gemini.md)

```text
## 중복 가능성
높음

## 관련 게시글 (번호와 제목, 왜 관련 있는지)
- [#6] 프로세스와 스레드 차이, 문맥 교환 비용은 왜 다른가요?
  - 관련 이유: 질문자분과 동일하게 프로세스와 스레드 간 문맥 교환(Context Switching) 비용 차이 및
    원인(주소 공간 변경으로 인한 TLB 비우기, 캐시 비용 등)에 대해 묻고 있으며,
    이에 대한 상세한 답변과 댓글이 이미 작성되어 있습니다.

## 제안 (새 글 작성 또는 기존 글 댓글)
새 글을 올리기보다는 기존 글 [#6]에 댓글로 묻는 것을 추천합니다.
(… 다른 관점이 있어 새 글을 올린다면 상황 / 시도한 것 / 구체적으로 헷갈리는 지점을 명시 …)

## 개선된 제목
[운영체제] 프로세스와 스레드의 문맥 교환(Context Switch) 비용 차이 발생 원인

## 추천 태그
스레드, 프로세스, context-switch, 운영체제
---
사용한 도구: detect_duplicate, get_post, suggest_tags
```

</details>

---

## 07 컨텍스트 윈도우: 무엇을, 얼마나, 언제

### 핵심 질문

> **모델은 받은 것만 보고, 빠진 게 있는지는 모릅니다.**
> 그렇다면 모델에게 무엇을, 얼마나, 언제 보여 줘야 할까?

LLM은 기억이 없어서 호출할 때마다 받은 내용(컨텍스트)을 처음부터 다시 읽습니다. Agent는 단계마다 **시스템 프롬프트 + tool 정의 + 지금까지의 대화와 모든 tool 결과**를 다시 보냅니다. 그래서 단계가 늘수록 컨텍스트가 쌓입니다.

> 예시(측정값 아님): 처음 입력이 1,500토큰이고 단계마다 결과가 2,000토큰씩 붙으면, 6단계 동안 보내는 입력은 1,500 + 3,500 + … + 11,500 = 39,000토큰입니다.

### 이번 주 개념은 모두 "무엇을 보여 줄지" 정하는 방법

| 개념 | 컨텍스트에 무엇을 넣나 | 이 게시판에서 |
| --- | --- | --- |
| RAG | 질문과 관련된 글만 | top-4 중 z ≥ 2.8인 글만 넣고, 없으면 LLM을 아예 부르지 않음 |
| Tool Use | 필요할 때 필요한 데이터만 | 모델이 `get_post(6)`을 부른 순간에만 #6 전문이 들어감 |
| MCP | 도구 정의를 표준 형식으로 | 외부 클라이언트가 `tools/list`로 받은 정의가 그쪽 모델의 컨텍스트에 들어감 |
| Agent | 단계마다 결과가 쌓임 | 유형별 허용 tool만 정의에 넣고, 최대 6단계, 결과 하나는 6,000자 이내 |

### 컨텍스트가 실패하는 세 가지 방식

| 실패 | 뜻 |
| --- | --- |
| 가운데를 놓친다 (lost in the middle) | 길수록 중간에 있는 정보를 덜 쓴다 |
| 섞이면 헷갈린다 (오염) | 상관없는 정보가 답에 끼어든다 |
| 빠지면 지어낸다 (빈칸 메우기) | 없는 정보를 그럴듯한 값으로 채운다 |

### Lost in the Middle

![정답 문서 위치에 따른 정답률 U자 곡선](images/lost-in-the-middle.svg)

문서 20개 중 하나에만 정답을 넣고 **그 위치만 바꿔 가며** 질문했을 때의 정답률입니다.

- 정답이 맨 앞이면 **75.8%**, 맨 끝이면 **63.2%**
- 한가운데(10번째)면 **53.8%**로, **문서를 하나도 안 줬을 때(56.1%)보다 낮습니다.**

조건과 출처:

- Liu et al., *Lost in the Middle: How Language Models Use Long Contexts*, TACL. [arXiv 2307.03172](https://arxiv.org/abs/2307.03172)
- 위 수치는 GPT-3.5-Turbo, 문서 20개, multi-document QA 조건입니다(부록 G.2 표 6).
- 창이 긴 모델(16K, 100K)도 같은 모양의 곡선이었습니다. 문서를 20개에서 50개로 늘려도 정답률은 약 1~1.5%p만 올랐습니다.
- **2023년 모델 기준입니다.** 최신 모델에서 곡선이 얼마나 평평해졌는지는 이 논문으로 말할 수 없습니다. 그래서 내 데이터로 직접 확인했습니다(08장).

---

## 08 직접 실험과 코드 개선

### 8-1 실험: 무엇을 보여 주느냐에 따라 정답이 달라진다

예전에 만든 게임 코칭 AI의 데이터로 실험했습니다. 리그 오브 레전드(5대5 팀 게임)에서 내가 죽은 장면을 AI가 돌아보는 서비스인데, AI가 지난 경기 내용을 섞어 말하는 문제가 있었습니다.

| 조건 | 값 |
| --- | --- |
| 데이터 | 내 경기 5판의 킬 사건 297줄 (Riot API). 챔피언, 시간, 킬/데스만 남기고 소환사 이름과 ID는 저장하지 않음 |
| 질문 | 숫자를 세는 질문 3개 (예: 상대 정글이 끼어서 죽은 횟수) |
| 반복 | 질문마다 3번, 총 9번 |
| 모델 | `gemini-2.5-flash` |
| 정답 | 코드로 먼저 셈: 18번, 14분 전 4번, 상대 미드 단독 킬 14번 |

![메모 모양별 정답 수: 통째로 0/9, 요약 3/9, 코드 집계 9/9](images/habit-tracking.svg)

| 보여 준 것 | 정답 | 입력 토큰 | 관찰 |
| --- | --- | --- | --- |
| ① 5판 사건 297줄 통째로 | **0 / 9** | 11,719 | 답이 모두 첫 판의 숫자와 같음. 근거로 든 장면 13개 중 10개는 내 죽음이 아님 |
| ② 내가 죽은 장면만 요약 | **3 / 9** | 1,191 | "14분 전" 질문만 3번 모두 맞힘. 인용 17개는 모두 실제 장면이었지만, 정글 기습 1건을 단독 킬로 잘못 해석 |
| ③ 코드가 세고 AI는 설명만 | **9 / 9** | 1,271 | 셀 수 있는 것은 코드에 맡김 |

| 관찰한 사실 | 해석 (가설) |
| --- | --- |
| ①의 답 숫자가 첫 판의 숫자와 같았다 | 긴 입력에서 앞부분만 붙잡고 답했다 |
| ②와 ③은 입력 토큰이 비슷한데 정답 수가 3 대 9다 | 차이는 양이 아니라 **누가 세느냐**에서 났다 |

- ①→② 비교는 **무엇을 보여 줄지**(선택)의 실험이고, ②→③ 비교는 **계산을 누가 할지**(코드 위임)의 실험입니다. 조건이 다르므로 ③의 9/9를 "적게 보여 줘서"라고 설명하면 안 됩니다.
- 논문은 정답 하나를 **찾는** 과제였고, 이 실험은 흩어진 정보를 **세는** 과제입니다. 세기는 전부를 봐야 해서 하나만 놓쳐도 틀립니다.

코드: [`ai-board/experiments/habit_tracking.py`](ai-board/experiments/habit_tracking.py) · 결과: [`ai-board/results/habit_tracking_gemini-2.5-flash.md`](ai-board/results/habit_tracking_gemini-2.5-flash.md)

### 8-2 게시판 코드 개선: 줄인 건 줄였다고 알려 준다

Agent는 tool 결과를 대화에 붙일 때 6,000자로 잘랐습니다.

```diff
  content = [{"type": "tool_result", "tool_use_id": c.id,
-             "content": json.dumps(r, ensure_ascii=False)[:6000], "is_error": is_err}
+             "content": fit_tool_result(r), "is_error": is_err}
             for c, r, is_err in results]
```

- **이 제한은 한 번도 작동한 적이 없습니다.** seed 데이터에서 가장 긴 `get_post` 결과도 980자입니다.
- 그래도 글이 길어지면 문제가 됩니다. 문자열 앞부분만 자르면 **JSON이 중간에 깨지고, 뒤쪽 댓글이 말없이 사라집니다.** 모델은 그게 전부인 줄 알고 답합니다(빈칸 메우기).

`fit_tool_result()`는 이렇게 줄입니다.

1. 가장 긴 문자열부터 줄이고 `…(이하 N자 생략)`을 남깁니다.
2. 그래도 길면 가장 긴 목록의 뒤쪽 항목을 빼고 `…(N개 항목 생략)`을 남깁니다.
3. 맨 앞에 `_truncated` 필드로 무엇을 얼마나 뺐는지 적습니다.
4. 결과는 항상 올바른 JSON입니다.

테스트 입력(본문 9,000자 + 댓글 1개)을 실제로 넣은 결과입니다. 출력은 5,901자이고, 여기서는 본문 가운데만 줄여 보였습니다.

```json
{"_truncated": {"note": "결과가 길어 일부를 줄였음. 생략 표시가 있는 부분은 실제로 더 있음. 필요하면 범위를 좁혀 다시 조회할 것.",
                "omitted": ["긴 텍스트 3340자"]},
 "ok": true,
 "post": {"id": 20, "title": "긴 회고",
          "body": "가가가 … 가가가…(이하 3340자 생략)",
          "comments": [{"author": "a", "body": "마지막 댓글"}]}}
```

예전 방식이었다면 이 입력은 본문 중간에서 잘려 JSON이 깨지고, "마지막 댓글"은 사라졌을 것입니다.

테스트: [`ai-board/tests/test_tool_result_fit.py`](ai-board/tests/test_tool_result_fit.py)

| 테스트 | 확인하는 것 |
| --- | --- |
| `test_short_result_is_unchanged` | 짧은 결과는 그대로 둔다 |
| `test_long_body_is_shortened_but_json_stays_valid` | 긴 본문을 줄여도 JSON이 올바르고 생략 표시가 있다 |
| `test_long_list_drops_tail_items_with_marker` | 긴 목록은 뒤쪽을 빼고 표시를 남긴다 |
| `test_old_slicing_would_have_broken_json` | 예전 방식(`[:6000]`)이었다면 JSON이 깨졌다 |

<details>
<summary>8-3 같은 문제의 다른 사례: 미리 체크된 입력 칸 (게임 코칭 AI)</summary>

"라인 푸시 중 기습당해 죽음"을 고르면 AI가 매번 **사용자가 말한 적 없는 행동**(시야를 잡으러 갔다)을 지적했습니다.

| | AI가 꼽은 위험 요소 | 시야 관련 지적 |
| --- | --- | --- |
| 수정 전 | 5개 | 2번 중 2번: *"시야를 잡으러 움직이다가 위험해졌을 수 있습니다."* |
| 수정 후 | 3개 | 2번 중 0번 |

원인은 AI가 아니라 입력 폼이었습니다. "시야 밝히러 감"이 기본값으로 들어가 있었고, 그 칸은 화면에 보이지도 않았습니다. AI는 받은 값을 사실로 믿고 없는 이야기를 만들었습니다.

```diff
  // 폼 초기값
- beforeDeathAction: "early_jungle_tracking_ward",  // 시야 밝히러 감 (화면에 안 보임)
- visionState: "no_river_vision",                   // 시야 없음
+ beforeDeathAction: "unknown",                     // 모름
+ visionState: "unknown",
```

```diff
  // 상황을 고를 때: 앞에서 고른 값이 남지 않게 먼저 초기화
- setInput((prev) => ({ ...prev, ...defaults, deathCause }));
+ setInput((prev) => applyScenarioSelection(prev, initialInput, defaults, deathCause));
```

![수정 후 입력 화면: 강가 시야 상태가 '잘 모르겠다'로 시작](images/form-after-fix.jpg)

게임 코칭 AI는 별도의 개인 레포라서 코드는 이 레포에 넣지 않고 바뀐 부분만 옮겼습니다. 기존 테스트 544개와 새 테스트 3개, 타입 검사를 통과했습니다.

</details>

---

## 09 배운 점

세 가지 규칙으로 정리했고, 모두 이 게시판 코드에 들어 있습니다.

| 규칙 | 게시판에서 |
| --- | --- |
| **1. 다 넣지 말고 고른 것만 넣는다** | RAG는 z ≥ 2.8인 글만 context에 넣고, 없으면 LLM을 부르지 않는다. Agent는 요청 유형별로 허용 tool만 보여 준다 |
| **2. 셀 수 있는 건 코드가 세고, AI는 설명한다** | `topic_report`는 태그 수와 댓글 수를 코드로 집계하고, `detect_duplicate`의 높음/중간/낮음도 코드 기준(z)으로 정한다. 모델은 그 결과를 문장으로 설명한다 |
| **3. 없는 건 "없다", 줄인 건 "줄였다"고 적는다** | 근거가 없으면 "근거 부족"이라고 답한다. 긴 결과는 `_truncated`로 표시한다. 실패한 tool은 답변 끝에 밝힌다 |

구현하면서 따로 배운 것:

- **RAG의 핵심은 "언제 모른다고 할지"였습니다.** 검색은 항상 뭔가를 1등으로 돌려주므로, 근거가 정말 있는지 판단하는 기준이 답의 품질을 정했습니다.
- **tool use와 MCP는 층이 다릅니다.** tool use는 모델과 앱 사이의 약속이고, MCP는 앱과 외부 클라이언트 사이의 약속입니다. 로직을 registry 하나에 두니 Agent, MCP, 웹 API에서 같은 tool을 그대로 쓸 수 있었습니다.
- **Agent 코드의 대부분은 안전장치입니다.** 루프 자체는 짧고, 나머지는 모델이 이상하게 굴 때를 대비한 코드였습니다.

> AI 서비스를 설계하면서 모델에게 무엇을, 얼마나, 언제 보여 줄지 결정하는 과정의 중요성을 배웠다.

---

<!-- 여기부터 과제 제출용 -->

## 10 기술 스택 및 실행 방법

| 영역 | 선택 | 이유 |
| --- | --- | --- |
| Frontend | HTML + CSS + JavaScript (fetch) | 프레임워크 없이 화면 4개 |
| Backend | Flask | 익숙한 스택, 라우트가 단순 |
| DB / 벡터 저장 | SQLite, embedding은 BLOB로 저장하고 numpy로 전수 비교 | chunk 38개라 전용 벡터 DB가 필요 없음 |
| Embedding | `intfloat/multilingual-e5-small` (sentence-transformers, 로컬) | Claude API에는 embedding이 없어서 로컬 다국어 모델 사용 |
| LLM | Gemini(`gemini-3.5-flash`, `google-genai`) 또는 Claude(`claude-opus-5-5`, `anthropic`) | 키가 있는 쪽을 자동 선택, 둘 다 없으면 offline |
| MCP | 공식 `mcp` Python SDK 2.x (`MCPServer`, stdio) | 표준 클라이언트와 바로 연결 |
| 테스트 | pytest | 가짜 LLM으로 Agent 안전장치까지 검사 |

### 실행 (Windows PowerShell 기준)

```powershell
cd junghee\ai-board
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env        # GEMINI_API_KEY 또는 ANTHROPIC_API_KEY 입력 (없으면 offline 모드)
.\.venv\Scripts\python.exe app.py
```

http://127.0.0.1:5016 을 엽니다. 처음 실행하면 DB(`data/board.db`)에 seed 글 34개를 넣고 embedding 색인을 만듭니다. embedding 모델은 처음 한 번 약 470MB를 내려받습니다.

### 환경 변수

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `GEMINI_API_KEY` | (없음) | Gemini 키 |
| `ANTHROPIC_API_KEY` | (없음) | Claude 키 |
| `LLM_PROVIDER` | 자동 | `gemini`, `claude`, `offline` 중 선택. 지정이 없으면 Gemini 키가 있을 때 Gemini 우선 |
| `GEMINI_MODEL` | `gemini-3.5-flash` | 503이 나면 `gemini-2.5-flash` 등으로 바꿔 실행 가능 |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude 호출은 effort `medium`, 거절 시 서버 측 fallback 사용 |
| `LLM_MODE` | (없음) | `offline`이면 키가 있어도 LLM을 쓰지 않음 |
| `EMBEDDER` | `sentence` | `hash`면 모델 없이 n-gram 해싱 (테스트용) |
| `DB_PATH` / `PORT` | `data/board.db` / `5016` | |

API 키는 `.env`에만 넣고, `.env`는 git에 올라가지 않습니다.

### MCP 서버, 테스트, 실험 재현

```powershell
.\.venv\Scripts\python.exe mcp_server.py                  # MCP 서버 (stdio)
.\.venv\Scripts\python.exe scripts\mcp_client_demo.py     # 실제 MCP로 tools/list, tools/call 6건 실행
.\.venv\Scripts\python.exe scripts\run_test_questions.py  # 테스트 질문 5개 + 통합 시나리오
.\.venv\Scripts\python.exe -m pytest -q                   # 자동 테스트
```

Claude Desktop이나 Claude Code에는 `command: <venv의 python>`, `args: [mcp_server.py]`로 등록할 수 있습니다.

```powershell
.\.venv\Scripts\python.exe experiments\fetch_my_matches.py "게임이름#태그" 5    # .env에 RIOT_API_KEY 필요
.\.venv\Scripts\python.exe experiments\habit_tracking.py 3 gemini-2.5-flash     # .env에 GEMINI_API_KEY 필요
```

경기 데이터는 `experiments/data/`에 저장되고 git에서 제외됩니다.

---

## 11 웹 화면, API, 데이터 구조

### 웹 화면

| 화면 | 경로 | 기능 |
| --- | --- | --- |
| 게시글 목록 | `/` | 제목, 작성자, 태그, 작성일, 댓글 수. 키워드와 태그로 필터 |
| 게시글 상세 | `/posts/<id>` | 본문, 댓글, 댓글 작성, AI 요약 버튼(`summarize_thread`) |
| 게시글 작성 | `/write` | 제목, 본문, 태그 입력 후 저장. 🤖 AI로 점검 → Agent 결과, "추천 제목·태그 적용" |
| AI 도우미 | `/assistant` | RAG 탭: 답변, 참고 게시글, 검색된 chunk와 z. Agent 탭: 답변, 사용한 tool, 단계별 실행 과정 |

상단에 현재 LLM 모델, embedding 모델, 글과 chunk 수가 표시됩니다.

![게시글 목록 화면](images/board-list.jpg)

### API

| Method | Path | 역할 |
| --- | --- | --- |
| GET | `/api/status` | 현재 LLM, embedding, 글·chunk 수, 관련성 기준 |
| GET | `/api/posts?keyword=&tag=` | 게시글 목록 |
| GET | `/api/posts/<id>` | 게시글 상세 (댓글 포함) |
| POST | `/api/posts` | 게시글 작성 → 바로 RAG 색인 |
| POST | `/api/posts/<id>/comments` | 댓글 작성 → 해당 글 다시 색인 |
| POST | `/api/posts/<id>/summary` | AI 요약 (`summarize_thread`) |
| POST | `/api/rag/ask` | `{"question"}` → 게시판 근거로 답변 |
| POST | `/api/agent/run` | `{"request", "draft"?, "type"?}` → Agent 실행 |
| GET | `/api/agent/runs/<id>` | Agent 실행 기록 (단계별 trace) |
| GET | `/api/tools` | tool 정의 목록 |
| POST | `/api/tools/<name>` | tool 직접 호출 |
| GET | `/api/logs/tools?limit=` | tool 호출 로그 |

잘못된 입력에는 `400 {"ok": false, "error": {"code": "INVALID_INPUT", "message", "details": [...]}}`을 돌려줍니다.

### 데이터 구조

```mermaid
erDiagram
    posts ||--o{ comments : "댓글"
    posts ||--o{ post_tags : "태그 연결"
    tags ||--o{ post_tags : "태그 연결"
    posts ||--o{ chunks : "RAG 조각"

    posts {
        INTEGER id PK
        TEXT title
        TEXT body
        TEXT author
        TEXT created_at
    }
    comments {
        INTEGER id PK
        INTEGER post_id FK
        TEXT author
        TEXT body
        TEXT created_at
    }
    tags {
        INTEGER id PK
        TEXT name
    }
    post_tags {
        INTEGER post_id FK
        INTEGER tag_id FK
    }
    chunks {
        INTEGER id PK
        INTEGER post_id FK
        INTEGER chunk_index
        TEXT text
        TEXT embedder
        BLOB vector
    }
    tool_calls {
        INTEGER id PK
        TEXT created_at
        TEXT source
        TEXT tool
        TEXT input
        INTEGER ok
        TEXT output
        REAL duration_ms
    }
    agent_runs {
        INTEGER id PK
        TEXT created_at
        TEXT request
        TEXT request_type
        TEXT mode
        TEXT final_answer
        TEXT used_tools
        TEXT trace
    }
```

`tool_calls`와 `agent_runs`는 다른 테이블과 외래 키로 연결되지 않는 로그 테이블입니다. 스키마는 [`ai-board/board/db.py`](ai-board/board/db.py)에 있습니다.

seed 데이터([`ai-board/data/seed_posts.json`](ai-board/data/seed_posts.json))는 2026-11-23~12-14 사이의 글 34개이고 모든 글에 댓글이 있습니다. 중복 탐지용 #6(프로세스와 스레드), 논쟁 댓글 #23, chunk가 여러 개로 나뉘는 #1, #20, #23을 일부러 넣었습니다.

---

## 12 테스트 질문 5개

결과 원문: Gemini [`results/test_questions_gemini.md`](ai-board/results/test_questions_gemini.md) (2026-12-14, `gemini-3.5-flash`), offline 규칙 [`results/test_questions_offline.md`](ai-board/results/test_questions_offline.md)

| # | 질문과 목적 | 결과 | 사용한 tool · 출처 |
| --- | --- | --- | --- |
| 1 | [RAG] RAG에서 chunk size와 overlap은 어떻게 정하나요?<br/>답이 있는 질문에 출처를 붙여 답하는가 | #1만 관련(z 4.74). 문단 경계 분할, overlap 10~20%를 `[#1]`과 함께 답변 (4.2초) | RAG · #1 |
| 2 | [RAG] 쿠버네티스 파드 오토스케일링은 어떻게 설정하나요?<br/>답이 없는 질문에 모른다고 하는가 | 1등 z 2.62 < 2.8 → **근거 부족**, LLM 호출 안 함 (0.0초) | RAG · 없음 |
| 3 | [Agent] 프로세스와 스레드 차이를 설명한 글을 찾아줘<br/>검색 후 상세 조회로 이어지는가 | 게시판 질문 답변 유형. #6의 페이지 테이블, TLB 설명 정리 (10.4초) | search_posts → get_post · #6 |
| 4 | [Agent] 논쟁이 심한 댓글이 있는지 봐줘<br/>운영자 보조 흐름 | 운영자 보조 유형. 댓글 많은 글을 찾아 #23의 논쟁 댓글 3개와 사과로 끝난 흐름 보고 (88.2초) | topic_report → summarize_thread · #23 |
| 5 | [Agent] 이번 주 많이 나온 주제를 알려줘<br/>집계 결과를 설명하는가 | 주간 리포트 유형. RAG·embedding, AI 공부법 토론, Agent 디버깅으로 묶어 설명 (19.2초) | topic_report · #1, #23, #5 |

질문별 한계:

1. 관련 글이 #1 하나라서 답이 #1 내용 범위를 넘지 않습니다.
2. 의도대로 일반 지식을 주지 않지만, z 2.62는 기준 2.8에 가까워 글이 늘면 판정이 바뀔 수 있습니다.
3. 검색 1위가 맞았기 때문에 성공했습니다. 1위가 틀리면 상세 조회도 틀린 글을 읽습니다.
4. 88초 중 대부분은 무료 등급의 호출 제한 재시도입니다. 논쟁 신호는 "핑계", "심하" 같은 키워드 기반입니다.
5. `topic_report`의 기본 기간이 실행일 기준 최근 7일이라 날짜에 따라 결과가 달라집니다.

### 자동 테스트

2026-12-16에 다시 실행한 결과: `pytest -q` → **38 passed** (22초).
위 테스트 질문 기록을 만들 당시 README에는 34 passed로 적혀 있었고, 이후 `fit_tool_result` 테스트를 추가해 38개가 됐습니다.

API, RAG(chunk, 의미 검색, 근거 부족, 중복), tool(검증, 오류, 로그), Agent(가짜 LLM으로 tool_result 왕복, 중복 차단, 최대 단계, 실패 반영, 허용 안 된 tool), MCP(stdio), Gemini 어댑터 형식 변환, tool 결과 줄이기를 다룹니다.

---

## 13 한계점 및 개선 아이디어

| 한계 | 개선 아이디어 |
| --- | --- |
| 요청 유형 분류가 키워드 규칙이라, 키워드가 없으면 "질문 답변"으로 간다 | 분류를 LLM에 맡기거나, 분류 없이 모든 tool을 주고 모델이 고르게 하는 방식과 비교 |
| z-score 기준 2.8은 글 34개로 정했다. 글이 늘거나 한 주제에 몰리면 분포가 바뀐다 | 키워드 검색(BM25)과 섞는 hybrid search, 근거 여부를 판정하는 reranker 단계 |
| 긴 글은 chunk만 넣는 분기와 6,000자 제한이 seed 데이터에서는 한 번도 작동하지 않았다 | 긴 글이 섞인 데이터로 두 분기를 실제로 검증 |
| MCP `tools/list`에 범위 정보(`limit` 최대 10 등)가 빠진다 | MCP 함수 서명에 범위를 담거나 registry schema를 그대로 노출 |
| 기본 Gemini 모델이 503을 내면 재시도 후 실패한다 (이번 캡처 때 발생) | 다른 모델로 자동 전환하는 fallback |
| 34개 글 전체가 약 1.5만 토큰이라, RAG 없이 통째로 넣는 쪽이 더 정확할 수도 있다 | prompt caching과 함께 통째로 넣는 방식과 비교 실험 |
| offline 모드는 흐름 확인용이라 요약·제목 문장 품질이 낮다 | |
| 로그인, 수정, 삭제는 과제 범위 밖이라 구현하지 않았다 | |
