import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from app import create_app
from board_tools import TOOLS, call_tool


async def main():
    load_dotenv(Path(__file__).with_name(".env"))
    app = create_app()
    server = Server("jungle-board")

    @server.list_tools()
    async def list_tools():
        return [
            types.Tool(name=name, description=description, inputSchema=schema.model_json_schema())
            for name, (description, schema, _) in TOOLS.items()
        ]

    @server.call_tool(validate_input=False)
    async def run_tool(name, arguments):
        with app.app_context():
            result = call_tool(name, arguments)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
            structuredContent=result,
            isError=not result["ok"],
        )

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
