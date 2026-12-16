from board.rag import build_document, chunk_text


def test_chunk_overlap_keeps_context():
    text = " ".join(f"문장{i}은 테스트입니다." for i in range(60))
    chunks = chunk_text(text, size=120, overlap=30)
    assert len(chunks) > 1
    assert all(len(c) <= 160 for c in chunks)
    # 앞 chunk의 끝부분이 다음 chunk 앞에 다시 나온다 (overlap)
    assert chunks[0][-10:] in chunks[1]


def test_document_contains_title_tags_body_comments():
    doc = build_document({"title": "T", "body": "B", "tags": ["x", "y"], "comments": [{"author": "a", "body": "C"}]})
    assert "제목: T" in doc and "태그: x, y" in doc and "본문: B" in doc and "댓글(a): C" in doc


def test_long_post_is_split_into_chunks(e5_services):
    rows = [r for r in e5_services.db.all_chunks(e5_services.rag.embedder.name) if r["post_id"] == 20]
    assert len(rows) >= 2  # Pintos 회고 글은 길어서 여러 chunk
    assert all(r["text"].startswith(("제목:", "[Pintos")) for r in rows)


def test_semantic_search_finds_meaning_not_just_words(e5_services):
    # 한국어 글을 영어 질문으로도 찾는다
    hits = e5_services.rag.search("context switching overhead", k=3)
    assert hits[0]["post_id"] == 6 and hits[0]["relevant"]
    hits = e5_services.rag.search("요금 폭탄 막는 법", k=3)
    assert hits[0]["post_id"] == 29 and hits[0]["relevant"]


def test_irrelevant_question_is_insufficient(e5_services):
    r = e5_services.rag.answer("쿠버네티스 파드 오토스케일링 설정", e5_services.llm)
    assert r["insufficient"] and r["sources"] == []


def test_answer_has_sources(e5_services):
    r = e5_services.rag.answer("RAG에서 chunk size와 overlap은 어떻게 정하나요?", e5_services.llm)
    assert not r["insufficient"]
    assert r["sources"][0]["id"] == 1
    assert "[#1]" in r["answer"]


def test_duplicate_detection_for_integration_scenario(e5_services):
    out = e5_services.tools.call("detect_duplicate", {
        "title": "프로세스와 스레드 차이를 공부했는데 문맥 교환 비용이 아직 헷갈립니다",
        "body": "이 질문을 게시판에 올려도 될까요?"})
    assert out["ok"]
    assert out["result"]["duplicate_level"] == "높음"
    assert out["result"]["candidates"][0]["id"] == 6
