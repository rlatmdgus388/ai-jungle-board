# 정글 게시판

정글 학습 질문, 스터디 내용, 프로젝트 회고를 공유하는 게시판입니다. 게시글과 댓글은 SQLite에 저장하며 프론트엔드는 HTML·CSS·JavaScript와 Fetch API, 백엔드는 Flask를 사용합니다.

## 실행

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m flask --app app run --debug --port 5071
```

터미널에 `Running on http://127.0.0.1:5071`이 표시되면 브라우저에서 [게시판](http://127.0.0.1:5071)을 엽니다. macOS의 제어 센터가 Flask의 기본 포트인 `5000`을 사용 중일 수 있어 실행 명령에 `5071`을 지정했습니다.

최초 실행 시 게시글 30개와 댓글 30개를 저장합니다. 기본 DB 경로는 `instance/board.sqlite3`이며, 선택 환경 변수 `BOARD_DATABASE`로 파일 경로를 지정할 수 있습니다. 화면의 작성일은 한국 시간 기준으로 표시합니다.

RAG를 사용하려면 [`.env.example`](.env.example)을 `.env`로 복사하고 `OPENAI_API_KEY`를 입력한 뒤 Flask를 실행합니다. `OPENAI_EMBEDDING_MODEL`의 기본값은 `text-embedding-3-small`, `OPENAI_RAG_MODEL`의 기본값은 `gpt-4.1-mini`입니다. RAG 요청 시 질문과 게시판 청크가 OpenAI API로 전송됩니다. API 키는 서버에서 읽고 `.env`는 Git에 올리지 않습니다.

## 웹 화면

| 화면 | 경로 | 사용 방법 |
| --- | --- | --- |
| 목록 | `/` | 제목·작성자·태그·작성일·댓글 수를 확인하고 검색하거나 주제로 필터링합니다. |
| 상세 | `/posts/<id>` | 본문과 댓글을 확인하고 새 댓글을 등록합니다. AI 요약 버튼을 제공합니다. |
| 작성 | `/posts/new` | 작성자·제목·본문을 입력하고 저장합니다. 태그는 쉼표로 구분합니다. AI로 점검 버튼을 제공합니다. |
| AI 도우미 | `/assistant` | 질문 입력과 답변 및 참고 게시글 표시 영역을 제공합니다. |

## 게시판 API

| 메서드 | 경로 | 요청 및 응답 |
| --- | --- | --- |
| GET | `/api/posts` | `{"posts": [...]}` · 글 메타데이터와 댓글 수 |
| GET | `/api/posts/<id>` | 글 메타데이터, 본문, `comments` |
| POST | `/api/posts` | `{"author":"student01","title":"제목","body":"본문","tags":["태그"]}` · 생성된 글과 HTTP 201 |
| POST | `/api/posts/<id>/comments` | `{"author":"student02","body":"댓글"}` · 생성된 댓글과 HTTP 201 |
| POST | `/api/rag/ask` | `{"question":"질문"}` · `{"answer":"답변","sources":[{"id":3,"title":"참고 게시글"}]}` |

게시글과 댓글 작성 요청에는 `Content-Type: application/json`을 사용합니다. 게시글 태그는 생략할 수 있습니다. 입력 오류는 HTTP 400, 존재하지 않는 게시글은 HTTP 404와 함께 `{"error":{"code":"...","message":"..."}}` 형식으로 반환합니다.

## 데이터 구조

- `posts` · 정수 ID, 제목, 본문, 작성자, 태그 배열(JSON), 작성 시각
- `comments` · 정수 ID, 게시글 ID(외래 키), 작성자, 본문, 작성 시각
- `metadata` · 초기 데이터 적용 여부
- `rag_embeddings` · 임베딩 모델과 청크 내용 해시별 벡터 캐시
- `tool_call_logs` · 도구 이름, 호출 경로, 성공 여부, 오류 코드, 호출 시각
- 예시 데이터는 [data/posts.json](data/posts.json)에 있습니다. 작성 시각은 ISO 8601 형식의 UTC로 저장합니다.

## RAG 구현

1. 각 게시글의 제목·태그를 붙여 본문과 댓글을 문서로 구성합니다. 긴 본문과 댓글은 750자 단위로 나누고 이전 청크 끝의 100자를 겹칩니다.
2. OpenAI 임베딩 API로 질문과 게시판 청크를 벡터로 만듭니다. 청크 벡터는 SQLite에 캐시하고, 질문할 때 새로 생긴 글이나 댓글의 청크만 추가로 임베딩합니다.
3. 코사인 유사도가 높은 청크 최대 5개를 고릅니다. 유사도가 0.35 미만인 청크는 제외합니다. 남은 청크가 없으면 답변 모델 호출을 생략하고 근거 부족 응답을 반환합니다.
4. Responses API에 질문과 청크를 전달합니다. 모델이 참고한 게시글 ID를 반환하면 서버가 실제 검색 결과와 대조해 제목을 붙입니다. 유효한 출처가 없으면 근거 부족 응답을 반환합니다. `/assistant`에서 답변과 원문 링크를 확인할 수 있습니다.

게시글 내용이 그대로 있어도 질문별 검색 결과가 달라질 수 있습니다. 검색 점수와 답변 근거를 각각 확인하는 이유입니다. 현재 검색은 작은 게시판에 맞춘 전체 벡터 비교 방식입니다. 데이터가 커지면 벡터 인덱스로 옮기고 한국어 질문 표본을 늘려 유사도 기준을 조정할 수 있습니다.

## RAG 테스트 질문과 결과

아래는 OpenAI HTTP 응답을 모의한 자동 테스트 결과입니다. 실제 모델 답변 품질과 유사도 기준은 API 키 설정 후 확인해야 합니다.

| 질문 | 확인한 결과 |
| --- | --- |
| 프로세스와 스레드가 공유하는 자원은 무엇인가요? | 코드와 힙 공유 · `#3 프로세스와 스레드는 어떤 자원을 공유하나요?` |
| BFS에서 방문 표시는 언제 하나요? | 큐에 넣을 때 방문 표시 · `#12 BFS에서 방문 표시를 넣는 위치` |
| ETag가 일치하면 서버는 어떤 응답을 주나요? | 일반적으로 304 응답 · `#10 HTTP 캐시의 ETag와 만료 시간` |
| 문서를 나눌 때 청크 크기는 어떻게 비교하나요? | 질문의 답이 한 청크에 들어가는지 확인 · `#1 RAG에서 청크 크기는 어떻게 정하나요?` |
| 달에서 가져온 암석의 성분은 무엇인가요? | 근거 부족 응답과 빈 참고 게시글 목록 |

```bash
python -m unittest discover -s tests -v
```

## MCP 도구

MCP Python SDK의 표준 입출력(`stdio`) 서버로 게시판 기능을 제공합니다. MCP 클라이언트에 명령 `python -m mcp_server`를 등록하고 작업 디렉터리를 프로젝트 폴더로 지정합니다. 필요하면 `BOARD_DATABASE`로 Flask와 같은 SQLite 파일을 지정합니다.

| 도구 | 입력과 결과 |
| --- | --- |
| `search_posts` | `keyword`, `tag`, `date_from`, `date_to` 중 하나 이상으로 검색합니다. 날짜 형식은 `YYYY-MM-DD`이며 한국 시간 기준 양끝 날짜를 포함합니다. |
| `get_post` | `post_id`로 게시글의 본문과 댓글을 조회합니다. |
| `summarize_thread` | `post_id`로 글의 요지와 댓글 흐름을 작성 순서대로 요약합니다. |
| `suggest_tags` | `title` 또는 `body`에 맞는 태그를 추천합니다. `tags`로 이미 입력한 태그를 넘길 수 있습니다. |
| `detect_duplicate` | `title` 또는 `body`와 유사한 게시글을 찾고, 유사도와 중복 가능성을 반환합니다. |
| `create_post_draft` | `title` 또는 `body`를 받아 제목, 본문 개요, 태그를 제안합니다. |

도구마다 입력 스키마를 공개하며, 잘못된 인자나 없는 게시글은 MCP 오류 결과와 메시지로 반환합니다. 도구 실행 결과는 호출 경로와 함께 SQLite에 기록합니다. 아래 테스트는 실제 MCP 클라이언트 프로세스에서 도구 목록, 호출 결과와 오류를 확인합니다.

```bash
python -m unittest discover -s tests -p 'test_mcp.py' -v
```

## 나머지 AI 연결 지점

[app.py](app.py)의 아래 경로에 AI 핸들러를 연결하면 [board.js](static/board.js)에서 응답을 표시합니다. 현재 두 경로는 HTTP 501과 `ai_not_implemented`를 반환합니다.

| 메서드와 경로 | UI 요청 본문 | UI에서 읽는 성공 응답 |
| --- | --- | --- |
| `POST /api/agent/run` | `{request, title, body, tags}` | `{answer, sources, suggested_title, suggested_tags, tools}` |
| `POST /api/posts/<id>/summary` | `{}` | `{answer, sources}` |

`answer`는 출력할 문자열입니다. `sources`는 각 항목에 게시글 `id`와 `title`을 담는 배열입니다. `suggested_tags`와 `tools`는 문자열 배열입니다. 초안 점검에서 중복 가능성과 새 글 또는 댓글 작성 제안은 `answer`에 담을 수 있습니다. 글 저장은 별도 버튼으로 실행됩니다.
