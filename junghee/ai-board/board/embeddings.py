"""문장 → 벡터(embedding).

- SentenceTransformerEmbedder: 다국어 로컬 모델 (기본값, 의미 검색)
- HashingEmbedder: 글자 n-gram 해싱 벡터 (모델 없이 동작하는 대체용, 테스트용)

Claude API에는 embedding 기능이 없어서 로컬 모델을 쓴다.
"""
from __future__ import annotations

import hashlib
import sys
import os

import numpy as np

DEFAULT_MODEL = "intfloat/multilingual-e5-small"


class HashingEmbedder:
    """글자 2~3-gram을 해시로 고정 길이 벡터에 더한 뒤 정규화. 의미는 모르지만 겹치는 표현은 찾는다."""

    name = "hashing-ngram-512"
    # 관련 여부는 z-score(다른 글들보다 얼마나 튀는가)로 판단한다. rag.py 참고.
    min_z = 2.5
    duplicate_high_z = 4.0
    duplicate_mid_z = 3.0

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        t = " ".join(text.lower().split())
        for n in (2, 3):
            for i in range(len(t) - n + 1):
                gram = t[i:i + n]
                if gram.strip() == "":
                    continue
                h = int(hashlib.md5(gram.encode("utf-8")).hexdigest()[:8], 16)
                vec[h % self.dim] += 1.0
        norm = np.linalg.norm(vec)
        return vec / norm if norm else vec

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        return np.stack([self._one(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)


class SentenceTransformerEmbedder:
    """의미가 비슷하면 벡터 방향이 비슷해지도록 학습된 다국어 문장 embedding 모델.

    multilingual-e5는 질문 앞에 "query: ", 문서 앞에 "passage: "를 붙여야 검색 성능이 제대로 나온다.
    cosine 값이 0.78~0.92 사이에 몰려 있어서 절대값 대신 z-score로 관련 여부를 판단한다.
    (seed 글 34개로 측정: 관련 질문의 1위 z ≥ 3.1, 무관한 질문의 1위 z ≤ 2.5)
    """

    min_z = 2.8
    duplicate_high_z = 3.8
    duplicate_mid_z = 3.0

    def __init__(self, model_name: str = DEFAULT_MODEL):
        from sentence_transformers import SentenceTransformer  # 무거워서 필요할 때만 import

        self.model = SentenceTransformer(model_name)
        self.name = model_name.split("/")[-1]
        self.prefix = {"query": "query: ", "passage": "passage: "} if "e5" in model_name else {"query": "", "passage": ""}

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        if not texts:
            return np.zeros((0, 384), np.float32)
        texts = [self.prefix[kind] + t for t in texts]
        return self.model.encode(texts, normalize_embeddings=True, convert_to_numpy=True).astype(np.float32)


def make_embedder(kind: str | None = None):
    kind = (kind or os.getenv("EMBEDDER", "sentence")).lower()
    if kind.startswith("hash"):
        return HashingEmbedder()
    try:
        return SentenceTransformerEmbedder(os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL))
    except Exception as e:  # 모델을 받을 수 없으면 대체 방식으로라도 동작
        print(f"[embeddings] sentence-transformers 사용 불가 → HashingEmbedder로 대체: {e}", file=sys.stderr)
        return HashingEmbedder()


def cosine_matrix(query: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """정규화된 벡터끼리는 내적이 곧 cosine similarity."""
    if matrix.size == 0:
        return np.zeros(0, np.float32)
    q = query / (np.linalg.norm(query) or 1.0)
    m = matrix / np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12, None)
    return m @ q
