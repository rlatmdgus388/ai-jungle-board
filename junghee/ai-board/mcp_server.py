"""게시판 MCP 서버 (stdio).

ToolRegistry의 tool들을 MCP 규격으로 노출한다. 검증, 오류 응답, 호출 로그는 registry.call()이 처리한다.
실행:   .venv\\Scripts\\python.exe mcp_server.py
Claude Desktop / Claude Code 등 MCP 클라이언트에 등록하거나 scripts/mcp_client_demo.py로 확인한다.
"""
from __future__ import annotations

import json

from mcp_types import CallToolResult, TextContent
from mcp.server.mcpserver import MCPServer  # mcp 2.x (1.x의 FastMCP)

from board import create_services

svc = create_services(source="mcp")
mcp = MCPServer("jungle-board")


def _run(name: str, **args) -> CallToolResult:
    """registry.call() 결과를 MCP 응답으로. 실패하면 is_error=True로 표시해 클라이언트가 오류로 인식한다."""
    args = {k: v for k, v in args.items() if v is not None}
    out = svc.tools.call(name, args, source="mcp")
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(out, ensure_ascii=False))],
                          is_error=not out["ok"])


@mcp.tool()
def search_posts(query: str | None = None, tag: str | None = None, date_from: str | None = None,
                 date_to: str | None = None, limit: int = 5) -> CallToolResult:
    """게시글을 검색한다. query는 의미 기반(embedding) 검색, tag와 날짜 범위(YYYY-MM-DD)로 거를 수 있다."""
    return _run("search_posts", query=query, tag=tag, date_from=date_from, date_to=date_to, limit=limit)


@mcp.tool()
def get_post(post_id: int) -> CallToolResult:
    """게시글 ID로 본문, 태그, 댓글 전체를 조회한다."""
    return _run("get_post", post_id=post_id)


@mcp.tool()
def summarize_thread(post_id: int) -> CallToolResult:
    """게시글과 댓글 흐름을 요약하고 논쟁 신호가 있는 댓글을 표시한다."""
    return _run("summarize_thread", post_id=post_id)


@mcp.tool()
def suggest_tags(title: str, body: str = "", max_tags: int = 3) -> CallToolResult:
    """제목과 본문을 보고 게시판에서 쓰는 태그 중 어울리는 것을 추천한다."""
    return _run("suggest_tags", title=title, body=body, max_tags=max_tags)


@mcp.tool()
def detect_duplicate(title: str, body: str = "") -> CallToolResult:
    """새 글 초안과 비슷한 기존 게시글을 찾아 중복 가능성을 판단한다."""
    return _run("detect_duplicate", title=title, body=body)


@mcp.tool()
def create_post_draft(title: str, body: str = "") -> CallToolResult:
    """질문 초안을 상황/시도한 것/질문 구조의 게시글 초안으로 만들고 태그를 붙인다."""
    return _run("create_post_draft", title=title, body=body)


@mcp.tool()
def topic_report(date_from: str | None = None, date_to: str | None = None) -> CallToolResult:
    """기간 안의 태그별 글 수와 댓글이 많은 글을 집계한다 (기본: 최근 7일)."""
    return _run("topic_report", date_from=date_from, date_to=date_to)


if __name__ == "__main__":
    mcp.run()  # stdio transport
