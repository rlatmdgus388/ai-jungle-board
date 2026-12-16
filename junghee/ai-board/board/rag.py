"""RAG: 게시글 → 문서 → chunk → embedding → top-k 검색 → 근거 있는 답변.

    사용자 질문
    -> 질문 embedding
    -> 저장된 chunk embedding과 cosine similarity 비교 (top-k)
    -> 기준값 이상인 게시글만 context로 구성
    -> Claude에게 질문 + context 전달 (출처 [#번호] 인용 규칙)
    -> 출처가 포함된 답변 / 근거가 부족하면 "근거 부족"
"""
from __future__ import annotations

import re

import numpy as np

from .embeddings import cosine_matrix

CHUNK_SIZE = 400      # 글자 수 기준. 게시판 글은 짧아서 대부분 1개 chunk
CHUNK_OVERLAP = 80    # 문장이 경계에서 끊겨도 앞뒤 맥락이 남도록 겹치는 길이
TOP_K = 4

SYSTEM_PROMPT = """너는 크래프톤 정글 학습 게시판의 AI 도우미야.
규칙:
1. 반드시 아래 <context>에 있는 게시글 내용만 근거로 답한다. 너의 일반 지식으로 빈칸을 채우지 않는다.
2. 근거로 쓴 문장 뒤에 [#게시글번호] 형식으로 출처를 붙인다.
3. context로 질문에 답할 수 없으면 "게시판에 관련 근거가 부족합니다"라고 말하고, 어떤 글을 새로 올리면 좋을지 한 줄 제안한다.
4. 한국어로, 핵심부터 간결하게 답한다."""


def build_document(post: dict) -> str:
    """게시글의 제목, 태그, 본문, 댓글을 RAG 문서 하나로 합친다."""
    lines = [f"제목: {post['title']}", f"태그: {', '.join(post.get('tags', []))}", f"본문: {post['body']}"]
    for c in post.get("comments", []):
        lines.append(f"댓글({c['author']}): {c['body']}")
    return "\n".join(lines)


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。])\s+|\n", text)
    return [p.strip() for p in parts if p.strip()]


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """문장 경계로 이어 붙이다가 size를 넘으면 자른다. 다음 chunk는 앞 chunk의 끝 overlap 글자로 시작."""
    if len(text) <= size:
        return [text]
    chunks, cur = [], ""
    for sent in _split_sentences(text):
        while len(sent) > size:  # 한 문장이 너무 길면 강제로 자른다
            head, sent = sent[:size], sent[size - overlap:]
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(head)
        if len(cur) + len(sent) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + " " + sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        chunks.append(cur)
    return chunks


class RagIndex:
    def __init__(self, db, embedder):
        self.db = db
        self.embedder = embedder
        self._cache: tuple[list, np.ndarray] | None = None

    # ------------------------------------------------------------ 색인
    def chunks_for_post(self, post: dict) -> list[str]:
        header = f"[{post['title']}] 태그: {', '.join(post.get('tags', []))}\n"
        body_doc = build_document(post)
        # 모든 chunk 앞에 제목과 태그를 붙여, 본문 일부만 있는 chunk도 무슨 글인지 알 수 있게 한다
        pieces = chunk_text(body_doc)
        return [p if i == 0 else header + p for i, p in enumerate(pieces)]

    def index_post(self, post_id: int) -> int:
        post = self.db.get_post(post_id)
        if not post:
            return 0
        texts = self.chunks_for_post(post)
        vecs = self.embedder.embed(texts, kind="passage")
        rows = [(i, t, v.astype(np.float32).tobytes()) for i, (t, v) in enumerate(zip(texts, vecs))]
        self.db.replace_chunks(post_id, self.embedder.name, rows)
        self._cache = None
        return len(rows)

    def index_all(self) -> int:
        total = 0
        for p in self.db.list_posts():
            total += self.index_post(p["id"])
        return total

    def ensure_index(self) -> None:
        if self.db.chunk_count(self.embedder.name) == 0 and self.db.count_posts() > 0:
            self.index_all()

    def _matrix(self):
        if self._cache is None:
            rows = self.db.all_chunks(self.embedder.name)
            mat = np.stack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 1))
            self._cache = (rows, mat)
        return self._cache

    # ------------------------------------------------------------ 검색
    def search(self, query: str, k: int = TOP_K, min_z: float | None = None,
               exclude_post_id: int | None = None) -> list[dict]:
        """chunk 단위로 cosine 점수를 매기고, 게시글별 최고 점수로 묶어 top-k 게시글을 돌려준다.

        관련 여부(relevant)는 z-score로 판단한다: 이 글의 점수가 전체 글 점수 분포에서 얼마나 튀는가.
        모든 글과 비슷하게 애매한 질문(무관한 질문)은 1위도 튀지 않아서 '근거 부족'이 된다.
        """
        rows, mat = self._matrix()
        if not rows:
            return []
        scores = cosine_matrix(self.embedder.embed([query], kind="query")[0], mat)
        best: dict[int, tuple[float, str]] = {}
        for row, s in zip(rows, scores):
            pid = row["post_id"]
            if pid == exclude_post_id:
                continue
            if pid not in best or s > best[pid][0]:
                best[pid] = (float(s), row["text"])
        values = np.array([v[0] for v in best.values()])
        mean, std = float(values.mean()), float(values.std()) or 1e-6
        threshold = self.embedder.min_z if min_z is None else min_z
        hits = []
        for pid, (score, text) in sorted(best.items(), key=lambda x: -x[1][0])[:k]:
            post = self.db.get_post(pid)
            z = (score - mean) / std if len(values) >= 5 else 99.0
            hits.append({
                "post_id": pid,
                "title": post["title"],
                "tags": post["tags"],
                "score": round(score, 3),
                "z": round(z, 2),
                "relevant": z >= threshold,
                "chunk": text,
            })
        return hits

    # ------------------------------------------------------------ 답변
    def answer(self, question: str, llm, k: int = TOP_K) -> dict:
        hits = self.search(question, k=k)
        relevant = [h for h in hits if h["relevant"]]
        result = {"question": question, "retrieved": hits, "mode": llm.mode,
                  "threshold": f"z ≥ {self.embedder.min_z}"}

        if not relevant:
            result.update(
                insufficient=True,
                answer="게시판에 이 질문과 관련된 근거가 부족합니다. 검색된 글들이 다른 글보다 특별히 더 비슷하지 않아서 "
                       "(z-score 기준 미달) 추측으로 답하지 않았습니다. 새 질문 글로 올려 보는 것을 추천합니다.",
                sources=[],
            )
            return result

        context = "\n\n".join(
            f'<post id="{h["post_id"]}" title="{h["title"]}">\n{self._full_doc(h["post_id"], h["chunk"])}\n</post>'
            for h in relevant
        )
        if llm.mode != "offline":
            prompt = f"<context>\n{context}\n</context>\n\n질문: {question}"
            text = llm.text(system=SYSTEM_PROMPT, prompt=prompt)
        else:
            text = self._offline_answer(question, relevant)

        cited = {int(m) for m in re.findall(r"#(\d+)", text)}
        sources = [{"id": h["post_id"], "title": h["title"], "score": h["score"],
                    "cited": h["post_id"] in cited} for h in relevant]
        insufficient = "근거가 부족" in text
        result.update(insufficient=insufficient, answer=text, sources=sources)
        return result

    def _full_doc(self, post_id: int, chunk: str) -> str:
        """검색은 chunk 단위로, context는 짧은 글이면 글 전체를 넣는다 (게시판 글은 대부분 짧다)."""
        doc = build_document(self.db.get_post(post_id))
        return doc if len(doc) <= CHUNK_SIZE * 3 else chunk

    def _offline_answer(self, question: str, relevant: list[dict]) -> str:
        lines = ["[offline 모드: Claude 없이 검색 결과를 그대로 정리했습니다]"]
        for h in relevant:
            post = self.db.get_post(h["post_id"])
            first = post["comments"][0]["body"] if post["comments"] else post["body"][:120]
            lines.append(f"- {h['title']} [#{h['post_id']}]: {first}")
        return "\n".join(lines)
