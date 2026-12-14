"""MCP 서버 검증용 테스트 클라이언트.

mcp_server.py를 자식 프로세스(stdio)로 실행하고, MCP 프로토콜로 Tool 목록 조회와 호출을 검증한다.
실행: python mcp_client_test.py   (detect_duplicate가 임베딩 API를 1회 호출한다)
"""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = os.path.dirname(os.path.abspath(__file__))
EXPECTED = {"search_posts", "get_post", "summarize_thread", "suggest_tags",
            "detect_duplicate", "create_post_draft", "ask_board"}


def parse(result):
    """CallToolResult의 첫 text content를 표준 응답 dict로 푼다."""
    return json.loads(result.content[0].text)


async def run():
    params = StdioServerParameters(command=sys.executable, args=[os.path.join(HERE, "mcp_server.py")], cwd=HERE)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"[initialize] server={init.server_info.name}")

            listed = await session.list_tools()
            names = {t.name for t in listed.tools}
            print(f"[list_tools] {len(names)}개: {sorted(names)}")
            assert names == EXPECTED, f"Tool 목록 불일치: {names ^ EXPECTED}"
            assert all(t.description and t.input_schema["type"] == "object" for t in listed.tools)

            r = await session.call_tool("get_post", {"post_id": 3})
            body = parse(r)
            print("[get_post]", json.dumps(body, ensure_ascii=False)[:160])
            assert not r.is_error and body["ok"] and body["result"]["comments"]

            r = await session.call_tool("search_posts", {"keyword": "스레드", "limit": 3})
            body = parse(r)
            print("[search_posts] count =", body["result"]["count"])
            assert not r.is_error and body["ok"] and body["result"]["count"] >= 1

            r = await session.call_tool("detect_duplicate", {"title": "프로세스와 스레드의 차이가 뭔가요?"})
            body = parse(r)
            print("[detect_duplicate]", json.dumps(body, ensure_ascii=False)[:200])
            assert not r.is_error and body["ok"]

            # 잘못된 입력: 표준 오류 {"ok": False, "error": ...} 가 is_error와 함께 돌아와야 한다
            for label, name, args in [
                ("누락된 인자", "get_post", {}),
                ("잘못된 타입", "get_post", {"post_id": "abc"}),
                ("없는 ID", "get_post", {"post_id": 99999}),
                ("없는 Tool", "no_such_tool", {}),
            ]:
                r = await session.call_tool(name, args)
                body = parse(r)
                print(f"[오류: {label}]", body)
                assert r.is_error and body["ok"] is False and body["error"]

    print("\n모든 MCP 클라이언트 검증 통과")


if __name__ == "__main__":
    asyncio.run(run())
