import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app
from board_agent import AgentRun, MAX_TOOL_STEPS
from db import get_db
from rag import RAGResponseError

DRAFT = "프로세스와 스레드 차이를 공부했는데 문맥 교환 비용이 아직 헷갈립니다. 이 질문을 게시판에 올려도 될까요?"


class AgentTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app({
            "TESTING": True, "DATABASE": str(Path(directory) / "board.sqlite3"), "OPENAI_API_KEY": "",
        })
        self.client = self.app.test_client()

    def run_request(self, request, **fields):
        response = self.client.post("/api/agent/run", json={"request": request, **fields})
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_natural_language_intents(self):
        question = self.run_request("프로세스와 스레드 차이를 설명한 글을 찾아줘")
        self.assertEqual(question["intent"], "board_question")
        self.assertEqual(question["tools"], ["search_posts", "get_post"])
        self.assertIn(3, [source["id"] for source in question["sources"]])

        duplicate = self.run_request(DRAFT)
        self.assertEqual(duplicate["intent"], "duplicate_check")
        self.assertEqual(duplicate["duplicate_level"], "possible")
        self.assertIn("댓글", duplicate["recommendation"])
        self.assertEqual([source["id"] for source in duplicate["sources"]], [4, 3])

        writing = self.run_request('“문맥 교환 비용이 궁금합니다.” 제목과 태그를 추천해줘')
        self.assertEqual(writing["intent"], "writing_help")
        self.assertEqual(writing["suggested_title"], "문맥 교환 비용")
        self.assertTrue(writing["suggested_tags"])
        self.assertEqual(writing["tools"], ["create_post_draft"])

        summary = self.run_request("#3 게시글 댓글 흐름을 정리해줘")
        self.assertEqual(summary["intent"], "thread_summary")
        self.assertIn("댓글 흐름", summary["answer"])
        self.assertEqual(summary["sources"][0]["id"], 3)
        response = self.client.post("/api/posts/3/summary", json={})
        self.assertEqual(response.get_json()["answer"], summary["answer"])

    def test_draft_check_suggests_and_user_saves(self):
        draft = {"title": "", "body": DRAFT, "tags": []}
        result = self.run_request("초안의 중복 가능성을 확인하고 제목과 태그를 추천해 주세요.", **draft)
        self.assertEqual(result["intent"], "draft_check")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["duplicate_level"], "possible")
        self.assertEqual(result["tools"], ["detect_duplicate", "get_post", "create_post_draft"])
        self.assertIn("문맥 교환 비용", result["suggested_title"])
        self.assertIn("스레드", result["suggested_tags"])
        self.assertEqual([source["id"] for source in result["sources"]], [4, 3])
        self.assertEqual(len(self.client.get("/api/posts").get_json()["posts"]), 30)

        saved = self.client.post("/api/posts", json={
            **draft, "title": result["suggested_title"], "tags": result["suggested_tags"], "author": "테스터",
        })
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(self.client.get("/api/posts/31").get_json()["body"], DRAFT)

        with self.app.app_context():
            db = get_db()
            row = db.execute("SELECT status, steps, issues FROM agent_runs WHERE id = ?", (result["run_id"],)).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertEqual([step["tool"] for step in json.loads(row["steps"])],
                             ["detect_duplicate", "get_post", "get_post", "create_post_draft"])
            logs = db.execute("SELECT status FROM tool_call_logs WHERE run_id = ?", (result["run_id"],)).fetchall()
            self.assertEqual([log["status"] for log in logs], ["ok"] * 4)

    def test_tool_failure_is_reported_and_logged(self):
        result = self.run_request("99999번 글의 댓글을 요약해줘")
        self.assertEqual(result["status"], "failed")
        self.assertIn("게시글을 찾을 수 없습니다", result["answer"])
        self.assertEqual(result["tools"], ["summarize_thread"])
        self.assertEqual(self.client.post("/api/agent/run", json={"request": ""}).status_code, 400)
        with self.app.app_context():
            log = get_db().execute("SELECT error_code FROM tool_call_logs WHERE run_id = ?", (result["run_id"],)).fetchone()
            self.assertEqual(log["error_code"], "post_not_found")

    def test_openai_rag_and_tool_fallback(self):
        self.app.config["OPENAI_API_KEY"] = "mock-key"
        source = {"id": 3, "title": "프로세스와 스레드는 어떤 자원을 공유하나요?"}
        with patch("board_agent.answer_question", return_value={"answer": "공유 자원 설명", "sources": [source]}):
            result = self.run_request("프로세스와 스레드가 공유하는 자원은 무엇인가요?")
        self.assertEqual(result["tools"], ["rag_ask"])
        self.assertEqual(result["sources"], [source])

        with patch("board_agent.answer_question", side_effect=RAGResponseError):
            result = self.run_request("프로세스와 스레드 차이를 설명한 글을 찾아줘")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["tools"], ["rag_ask", "search_posts", "get_post"])
        self.assertIn("OpenAI에서 RAG 답변을 생성하지 못했습니다", result["answer"])
        self.assertTrue(result["sources"])

    def test_limits_and_repeat_guard(self):
        with self.app.app_context():
            run = AgentRun("board_question")
            self.assertEqual(run.call("get_post", post_id=1)["id"], 1)
            self.assertIsNone(run.call("get_post", post_id=1))
            for post_id in range(2, MAX_TOOL_STEPS + 1):
                self.assertIsNotNone(run.call("get_post", post_id=post_id))
            self.assertIsNone(run.call("get_post", post_id=MAX_TOOL_STEPS + 1))
            result = run.finish({"answer": "조회했습니다."})
            self.assertEqual(len(run.steps), MAX_TOOL_STEPS)
            self.assertEqual([issue["code"] for issue in run.issues], ["repeated_call", "step_limit"])
            self.assertIn("최대 도구 호출 횟수", result["answer"])
