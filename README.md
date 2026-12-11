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

게시글과 댓글 작성 요청에는 `Content-Type: application/json`을 사용합니다. 게시글 태그는 생략할 수 있습니다. 입력 오류는 HTTP 400, 존재하지 않는 게시글은 HTTP 404와 함께 `{"error":{"code":"...","message":"..."}}` 형식으로 반환합니다.

## 데이터 구조

- `posts` · 정수 ID, 제목, 본문, 작성자, 태그 배열(JSON), 작성 시각
- `comments` · 정수 ID, 게시글 ID(외래 키), 작성자, 본문, 작성 시각
- `metadata` · 초기 데이터 적용 여부
- 예시 데이터는 [data/posts.json](data/posts.json)에 있습니다. 작성 시각은 ISO 8601 형식의 UTC로 저장합니다.

## AI 연결 지점

[app.py](app.py)의 아래 경로에 AI 핸들러를 연결하면 [board.js](static/board.js)에서 응답을 표시합니다. 현재 세 경로는 HTTP 501과 `ai_not_implemented`를 반환합니다.

| 메서드와 경로 | UI 요청 본문 | UI에서 읽는 성공 응답 |
| --- | --- | --- |
| `POST /api/rag/ask` | `{question}` | `{answer, sources}` |
| `POST /api/agent/run` | `{request, title, body, tags}` | `{answer, sources, suggested_title, suggested_tags, tools}` |
| `POST /api/posts/<id>/summary` | `{}` | `{answer, sources}` |

`answer`는 출력할 문자열입니다. `sources`는 각 항목에 게시글 `id`와 `title`을 담는 배열입니다. `suggested_tags`와 `tools`는 문자열 배열입니다. 초안 점검에서 중복 가능성과 새 글 또는 댓글 작성 제안은 `answer`에 담을 수 있습니다. 글 저장은 별도 버튼으로 실행됩니다. RAG·MCP·Agent의 실행 결과와 테스트 질문은 AI 연결 후 작성할 항목입니다.
