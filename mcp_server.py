"""MCP 서버 (stdio).

mcp_tools.py의 Tool 7종을 MCP 프로토콜로 노출한다. Tool 로직은 새로 쓰지 않고
mcp_tools.TOOLS(스키마)와 mcp_tools.call_tool(검증/표준 응답/로그)을 그대로 쓴다.

실행: python mcp_server.py   (보통 클라이언트가 자식 프로세스로 실행한다)
검증: python mcp_client_test.py
"""
import asyncio
import json

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

import db
import mcp_tools
import rag


async def list_tools(ctx, params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[
        types.Tool(name=t["name"], description=t["description"], input_schema=t["parameters"])
        for t in mcp_tools.list_tools()
    ])


async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    # 검증, 실행, 로그는 mcp_tools.call_tool이 담당한다. 표준 응답({"ok":...})을 그대로 전달한다.
    resp = await asyncio.to_thread(mcp_tools.call_tool, params.name, params.arguments or {})
    text = json.dumps(resp, ensure_ascii=False)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        is_error=not resp.get("ok", False),
    )


server = Server("ai-board-tools", on_list_tools=list_tools, on_call_tool=call_tool)


async def main():
    db.init_db()
    rag.init_rag_tables()
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
