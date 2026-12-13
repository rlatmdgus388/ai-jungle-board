import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from openai import OpenAI

from app import create_app
from rag import CHUNK_OVERLAP, CHUNK_SIZE, INSUFFICIENT_ANSWER

QUESTIONS = (
    ("프로세스와 스레드가 공유하는 자원은 무엇인가요?", "프로세스", 3, "같은 프로세스의 스레드는 코드와 힙을 공유합니다."),
    ("BFS에서 방문 표시는 언제 하나요?", "BFS", 12, "큐에 넣을 때 방문 표시를 합니다."),
    ("ETag가 일치하면 서버는 어떤 응답을 주나요?", "ETag", 10, "캐시 재검증에서 ETag가 일치하면 일반적으로 304를 반환합니다."),
    ("문서를 나눌 때 청크 크기는 어떻게 비교하나요?", "청크", 1, "실제 질문의 답이 한 청크에 들어가는지 확인합니다."),
)


class RAGTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(directory) / "board.sqlite3"),
            "OPENAI_API_KEY": "mock-key",
        })
        self.client = self.app.test_client()
        self.embedded_batches = []
        self.contexts = []
        self.reply = None
        self.error_status = None
        self.enterContext(patch("rag.OpenAI", side_effect=self.fake_openai))

    def fake_openai(self, **kwargs):
        kwargs["max_retries"] = 0
        return OpenAI(
            base_url="https://rag.test/v1",
            http_client=httpx.Client(transport=httpx.MockTransport(self.handle_api)),
            **kwargs,
        )

    def handle_api(self, request):
        body = json.loads(request.content)
        if self.error_status:
            return httpx.Response(self.error_status, json={"error": {"message": "internal provider info"}})
        if request.url.path == "/v1/embeddings":
            inputs = body["input"]
            self.embedded_batches.append(inputs)
            words = [row[1] for row in QUESTIONS] + ["브라보731", "달에서 가져온 암석"]
            return httpx.Response(200, json={
                "object": "list",
                "data": [
                    {"index": i, "object": "embedding", "embedding": [float(word in text) for word in words] + [0.1]}
                    for i, text in reversed(list(enumerate(inputs)))
                ],
                "model": body["model"],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            })

        self.assertEqual(request.url.path, "/v1/responses")
        self.assertFalse(body["store"])
        self.assertTrue(body["text"]["format"]["strict"])
        payload = json.loads(body["input"])
        self.contexts.append(payload["context"])
        self.assertLessEqual(len(payload["context"]), 5)
        answer = next((row[3] for row in QUESTIONS if row[0] == payload["question"]), "테스트 근거로 답합니다.")
        result = self.reply or {"answer": answer, "source_ids": [payload["context"][0]["post_id"]]}
        return httpx.Response(200, json={
            "id": "resp_test",
            "object": "response",
            "status": "completed",
            "output": [{
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(result), "annotations": []}],
            }],
        })

    def ask(self, question):
        response = self.client.post("/api/rag/ask", json={"question": question})
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_five_assignment_questions(self):
        for question, _, post_id, answer in QUESTIONS:
            with self.subTest(question=question):
                post = self.client.get(f"/api/posts/{post_id}").get_json()
                self.assertEqual(self.ask(question), {
                    "answer": answer,
                    "sources": [{"id": post_id, "title": post["title"]}],
                })
        with self.subTest(question="달에서 가져온 암석의 성분은 무엇인가요?"):
            self.assertEqual(self.ask("달에서 가져온 암석의 성분은 무엇인가요?"), {
                "answer": INSUFFICIENT_ANSWER, "sources": [],
            })
        self.assertEqual(len(self.contexts), 4)
        self.assertTrue(any("코드와 힙을 공유" in chunk["content"] for chunk in self.contexts[0]))

    def test_cached_embeddings_and_new_content(self):
        question = QUESTIONS[0][0]
        self.ask(question)
        self.embedded_batches.clear()
        self.ask(question)
        self.assertEqual(self.embedded_batches, [[question]])

        text = "가" * (CHUNK_SIZE - CHUNK_OVERLAP) + "나" * CHUNK_OVERLAP + " 브라보731"
        post = self.client.post("/api/posts", json={
            "title": "임시 테스트 글", "body": text, "author": "테스터", "tags": ["신규"],
        }).get_json()
        self.assertEqual(self.ask("브라보731을 다룬 글은?")["sources"][0]["id"], post["id"])
        chunks = self.embedded_batches[-1]
        self.assertEqual(len(chunks), 2)
        self.assertTrue(chunks[0].endswith("나" * CHUNK_OVERLAP))
        self.assertIn("본문: " + "나" * CHUNK_OVERLAP, chunks[1])
        self.assertIn("태그: 신규", chunks[1])

        self.client.post(f"/api/posts/{post['id']}/comments", json={
            "author": "테스터", "body": "브라보731에 대한 최신 댓글",
        })
        self.ask("브라보731을 다룬 글은?")
        self.assertEqual(len(self.embedded_batches[-1]), 1)
        self.assertIn("댓글: 브라보731에 대한 최신 댓글", self.embedded_batches[-1][0])

    def test_model_cannot_cite_an_unretrieved_post(self):
        for ids in ([], [99999]):
            self.reply = {"answer": "검증되지 않은 답변", "source_ids": ids}
            self.assertEqual(self.ask(QUESTIONS[0][0]), {"answer": INSUFFICIENT_ANSWER, "sources": []})

    def test_input_configuration_and_provider_error(self):
        self.assertEqual(self.client.post("/api/rag/ask", json={"question": " "}).status_code, 400)
        self.error_status = 401
        result = self.client.post("/api/rag/ask", json={"question": QUESTIONS[0][0]})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.get_json()["error"]["code"], "rag_auth_failed")
        self.assertNotIn("internal provider info", result.get_data(as_text=True))
        self.app.config["OPENAI_API_KEY"] = ""
        result = self.client.post("/api/rag/ask", json={"question": QUESTIONS[0][0]})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.get_json()["error"]["code"], "rag_not_configured")
