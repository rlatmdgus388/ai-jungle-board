import json
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


class MCPTest(unittest.IsolatedAsyncioTestCase):
    async def test_protocol_tools_errors_and_logs(self):
        directory = self.enterContext(TemporaryDirectory())
        database = str(Path(directory) / "board.sqlite3")
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "mcp_server"],
            cwd=ROOT, env={"BOARD_DATABASE": database},
        )

        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                tools = {item.name: item for item in (await client.list_tools()).tools}
                self.assertEqual(set(tools), {
                    "search_posts", "get_post", "summarize_thread", "suggest_tags",
                    "detect_duplicate", "create_post_draft",
                })
                self.assertEqual(tools["get_post"].inputSchema["required"], ["post_id"])

                async def call(name, arguments, expected_error=None):
                    result = await client.call_tool(name, arguments)
                    payload = result.structuredContent
                    self.assertEqual(json.loads(result.content[0].text), payload)
                    self.assertEqual(result.isError, expected_error is not None)
                    if expected_error:
                        self.assertEqual(payload["error"]["code"], expected_error)
                        return None
                    self.assertTrue(payload["ok"])
                    return payload["data"]

                search = await call("search_posts", {"tag": "운영체제", "keyword": "프로세스"})
                self.assertIn(3, [item["id"] for item in search["posts"]])
                outside = await call("search_posts", {"tag": "운영체제", "date_to": "2020-01-01"})
                self.assertEqual(outside["posts"], [])
                await call("search_posts", {"date_from": "2026-02-30"}, "invalid_arguments")
                post = await call("get_post", {"post_id": 3})
                self.assertEqual(post["id"], 3)
                self.assertTrue(post["comments"])
                await call("get_post", {"post_id": "3"}, "invalid_arguments")
                await call("get_post", {"post_id": 9999}, "post_not_found")
                summary = await call("summarize_thread", {"post_id": 3})
                self.assertIn("댓글 흐름", summary["answer"])
                self.assertEqual(summary["sources"][0]["id"], 3)

                draft = {"title": post["title"], "body": post["body"]}
                duplicates = await call("detect_duplicate", draft)
                self.assertEqual(duplicates["duplicate_level"], "high")
                self.assertEqual(duplicates["matches"][0]["id"], 3)
                tags = await call("suggest_tags", draft)
                self.assertIn("스레드", tags["suggested_tags"])
                outline = await call("create_post_draft", draft)
                self.assertTrue(outline["suggested_title"])
                self.assertEqual(len(outline["outline"]), 3)

        with closing(sqlite3.connect(database)) as connection:
            logs = connection.execute(
                "SELECT origin, status, error_code FROM tool_call_logs ORDER BY id"
            ).fetchall()
        self.assertEqual(len(logs), 10)
        self.assertEqual(logs[2], ("mcp", "error", "invalid_arguments"))
        self.assertEqual(logs[5], ("mcp", "error", "post_not_found"))
