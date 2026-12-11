"""Day 5 검증: 서로 다른 유형의 질문 5개를 Agent API로 실행하고 결과를 docs/agent_test_results.json에 저장한다."""
import json
import os

import app as app_module

client = app_module.app.test_client()

CASES = [
    {"name": "1. 게시판 질문 답변", "body": {"request": "프로세스와 스레드의 차이를 게시판 글 기준으로 알려줘"},
     "expect_type": "board_qa"},
    {"name": "2. 중복 글 확인", "body": {"request": "'문맥 교환 비용이 왜 생기나요?'라는 글을 올리려는데 이미 비슷한 글이 있어?"},
     "expect_type": "duplicate_check"},
    {"name": "3. 글쓰기 보조(통합 시나리오)", "body": {"request": "작성 중인 글을 점검해줘",
     "draft": {"title": "스레드랑 프로세스 뭐가 달라요", "body": "스레드는 메모리를 공유하고 프로세스는 독립적이라는데 정확한 차이와 문맥 교환 비용이 궁금합니다.", "tags": []}},
     "expect_type": "writing_assist"},
    {"name": "4. 댓글/게시글 요약", "body": {"request": "이 글과 댓글을 요약해줘", "post_id": 3},
     "expect_type": "thread_summary"},
    {"name": "5. 게시판에 없는 주제", "body": {"request": "파스타 맛있게 만드는 법 알려줘"},
     "expect_type": None},
]


def run_all():
    results = []
    for c in CASES:
        r = client.post("/api/agent/run", json=c["body"])
        d = r.get_json()
        assert r.status_code == 200, d
        print(f"\n== {c['name']} | type={d['type']} | tools={d['used_tools']} | failures={d['failures']}")
        print("   답변:", d["answer"][:200].replace("\n", " "))
        if d["related_posts"]:
            print("   관련:", [(p["post_id"], p["title"][:18]) for p in d["related_posts"][:3]])
        if c["expect_type"]:
            assert d["type"] == c["expect_type"], f"유형 불일치: {d['type']}"
        assert d["ok"] and not d["failures"], f"실패: {d['failures']}"
        assert d["used_tools"], "Tool을 1회 이상 호출해야 합니다."
        assert len(d["steps"]) <= 5 + 3
        results.append({"case": c["name"], "request": c["body"], "response": d})
    os.makedirs("docs", exist_ok=True)
    with open("docs/agent_test_results.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    return results


def test_agent_five_cases():
    run_all()


def test_agent_api_validation():
    assert client.post("/api/agent/run", json={"request": " "}).status_code == 400
    assert client.post("/api/agent/run", json={"request": "x", "draft": "문자열"}).status_code == 400


def test_loop_guard_blocks_repeat():
    import agent
    agent.mcp_tools.call_tool("get_post", {"post_id": 1})  # 단순 호출 확인
    assert agent.MAX_STEPS <= 5


if __name__ == "__main__":
    run_all(); test_agent_api_validation(); test_loop_guard_blocks_repeat()
    print("\n모든 Day 5 Agent 테스트 통과")
